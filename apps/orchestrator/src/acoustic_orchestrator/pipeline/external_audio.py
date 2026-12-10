"""Hearing loss applied to a directory of audio that no render produced (``degrade-directory``).

Jobs follow the same manifest contract as render degradation, so the same backend, runner,
sidecar validation and resume logic apply. What differs is where the jobs come from (files
discovered under ``input_dir``), their identity (the relative path), the mirrored output
layout, and the per-processor format checks done before anything is submitted.
"""

import hashlib
import os
from collections import Counter
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import TypedDict

import soundfile as sf

from acoustic_orchestrator.config.models import ExternalAudioDegradationConfig
from acoustic_orchestrator.config.validator import load_hearing_profile_catalog
from acoustic_orchestrator.pipeline.clarity_handoff import (
    CLARITY_SCHEMA_VERSION,
    build_backend_invocation_metadata,
    build_processing_signature,
    build_processor_config,
)
from acoustic_orchestrator.pipeline.clarity_runner import submit_clarity_manifest
from acoustic_orchestrator.pipeline.level_calibration import (
    CALIBRATION_UNDEFINED_SILENT_INPUT,
    RenderCalibrationRecord,
    compute_render_calibration,
    effective_outer_middle_ear,
    load_level_calibration_index,
    upsert_level_calibration_records,
)
from acoustic_orchestrator.pipeline.output_index import (
    EXTERNAL_AUDIO_SOURCE,
    ClarityJobManifestRecord,
    ClarityRecord,
    ClarityStatus,
    _upsert_many_jsonl,
    build_clarity_record,
    inspect_clarity_record,
    load_clarity_index,
    should_resume_clarity_job,
    write_clarity_job_manifest,
)
from acoustic_orchestrator.pipeline.output_paths import resolve_external_job_paths
from acoustic_orchestrator.pipeline.progress import ProgressReporter


EXTERNAL_AUDIO_OUTPUT_TYPE = "external_audio"
EXTERNAL_AUDIO_RUN_ID = "external_audio"
VARIANT_ID_COLLISION = "variant_id_collision"
INPUT_UNREADABLE = "input_unreadable"
# Same rules as each backend: MSBG rejects any container but WAV (msbg.process_wav);
# WHIS reads anything soundfile can, but only WAV containers are planned here.
ACCEPTED_FORMATS: dict[str, tuple[frozenset[str], frozenset[int]]] = {
    "msbg": (frozenset({"WAV"}), frozenset({44100})),
    "whis": (frozenset({"WAV", "WAVEX"}), frozenset({44100, 48000})),
}
HASH_CHUNK_BYTES = 1 << 20


@dataclass(frozen=True)
class ExternalAudioFile:
    path: Path
    relative_path: str
    variant_id: str
    scene_id: str


@dataclass(frozen=True)
class AudioHeader:
    format: str
    channels: int
    sample_rate: int


class ExternalAudioLayout(TypedDict):
    output_root: Path
    degraded_root: Path
    metadata_dir: Path
    manifest_path: Path
    index_path: Path
    calibration_index_path: Path


class ExternalAudioSummary(TypedDict):
    total_jobs: int
    planned_jobs: int
    resumed_jobs: int
    skipped_jobs: int
    blocked_jobs: int
    completed_jobs: int
    failed_jobs: int
    partial_jobs: int
    submitted: bool
    auto_submit: bool
    manifest_path: str
    index_path: str
    output_root: str
    backend_command: list[str] | None
    message: str


# --- Discovery and identity -------------------------------------------------------------------

def discover_external_audio(input_dir: Path, *, pattern: str, recursive: bool) -> list[ExternalAudioFile]:
    """Regular files whose name matches ``pattern`` (case-insensitive), sorted by relative POSIX path.

    With ``recursive`` every subfolder is visited at any depth. Symbolic links to directories
    are never followed, so the walk cannot loop or leave ``input_dir``.
    """
    input_dir = input_dir.resolve()
    matcher = pattern.casefold()
    found: list[Path] = []
    if recursive:
        for dirpath, dirnames, filenames in os.walk(input_dir, followlinks=False):
            # followlinks=False still descends into Windows junctions; prune them explicitly.
            dirnames[:] = [name for name in dirnames if not _is_directory_link(Path(dirpath) / name)]
            found.extend(
                Path(dirpath) / name for name in filenames
                if fnmatchcase(name.casefold(), matcher) and (Path(dirpath) / name).is_file()
            )
    else:
        with os.scandir(input_dir) as entries:
            found.extend(
                Path(entry.path) for entry in entries
                if entry.is_file() and fnmatchcase(entry.name.casefold(), matcher)
            )
    files = [_identify(input_dir, path) for path in found]
    return sorted(files, key=lambda item: item.relative_path)


def _is_directory_link(path: Path) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _identify(input_dir: Path, path: Path) -> ExternalAudioFile:
    relative = PurePosixPath(path.relative_to(input_dir).as_posix())
    return ExternalAudioFile(
        path=path,
        relative_path=relative.as_posix(),
        variant_id=relative.with_suffix("").as_posix(),
        scene_id=relative.parent.as_posix(),
    )


def find_variant_id_collisions(files: list[ExternalAudioFile]) -> dict[str, str]:
    """Skip reason per relative path whose ``variant_id`` is shared, ignoring case (same output on Windows).

    The reason names every file of the group: colliding files may share one job id, so a
    single index record has to say which inputs it stands for.
    """
    groups: dict[str, list[str]] = {}
    for item in files:
        groups.setdefault(item.variant_id.casefold(), []).append(item.relative_path)
    return {
        path: f"{VARIANT_ID_COLLISION}:{','.join(sorted(paths))}"
        for paths in groups.values() if len(paths) > 1 for path in paths
    }


def resolve_external_layout(output_dir: Path) -> ExternalAudioLayout:
    output_root = output_dir.resolve()
    metadata_dir = output_root / "metadata"
    return {
        "output_root": output_root,
        "degraded_root": output_root / "degraded",
        "metadata_dir": metadata_dir,
        "manifest_path": metadata_dir / "external_jobs.jsonl",
        "index_path": metadata_dir / "external_index.jsonl",
        "calibration_index_path": metadata_dir / "level_calibration.jsonl",
    }


# --- Per-file inspection ----------------------------------------------------------------------

def read_audio_header(path: Path) -> AudioHeader | None:
    try:
        info = sf.info(path)
    except (OSError, RuntimeError):
        return None
    return AudioHeader(format=str(info.format), channels=int(info.channels), sample_rate=int(info.samplerate))


def processor_format_issue(processor: str, header: AudioHeader) -> str | None:
    formats, sample_rates = ACCEPTED_FORMATS[processor]
    if header.format not in formats:
        return f"format_unsupported:{header.format}"
    if header.channels != 2:
        return f"channels_unsupported:{header.channels}"
    if header.sample_rate not in sample_rates:
        return f"sample_rate_unsupported:{header.sample_rate}"
    return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class _FileState:
    """Everything decided once per file and shared by its jobs."""

    issue_by_processor: dict[str, str | None]
    sha256: str | None = None
    calibration: RenderCalibrationRecord | None = None


def _inspect_file(
    config: ExternalAudioDegradationConfig, item: ExternalAudioFile, *, collision: str | None,
) -> _FileState:
    processors = config.hearing_degradation.processors
    if collision is not None:
        return _FileState({processor: collision for processor in processors})
    header = read_audio_header(item.path)
    if header is None:
        return _FileState({processor: INPUT_UNREADABLE for processor in processors})
    state = _FileState({processor: processor_format_issue(processor, header) for processor in processors})
    if all(issue is not None for issue in state.issue_by_processor.values()):
        return state  # no processor can use it: skip the full read and the hash
    try:
        state.calibration = compute_render_calibration(
            config.hearing_degradation,
            random_seed=config.external_audio.random_seed or 0,
            variant_id=item.variant_id,
            input_wav_path=item.path,
        )
        state.sha256 = sha256_file(item.path)
    except (OSError, RuntimeError, ValueError):
        return _FileState({processor: INPUT_UNREADABLE for processor in processors})
    if state.calibration["status"] != "ok":
        state.issue_by_processor = {
            processor: issue or CALIBRATION_UNDEFINED_SILENT_INPUT for processor, issue in state.issue_by_processor.items()
        }
    return state


# --- Jobs -------------------------------------------------------------------------------------

def build_external_job_record(
    config: ExternalAudioDegradationConfig,
    layout: ExternalAudioLayout,
    item: ExternalAudioFile,
    *,
    hearing_profile_id: str,
    processor: str,
    calibration: RenderCalibrationRecord | None,
    input_sha256: str | None,
) -> ClarityJobManifestRecord:
    hearing = config.hearing_degradation
    paths = resolve_external_job_paths(
        degraded_root=layout["degraded_root"], processor=processor,
        hearing_profile_id=hearing_profile_id, variant_id=item.variant_id,
    )
    job: ClarityJobManifestRecord = {
        "schema_version": CLARITY_SCHEMA_VERSION,
        "run_id": EXTERNAL_AUDIO_RUN_ID,
        "job_id": paths["job_id"],
        "variant_id": item.variant_id,
        "scene_id": item.scene_id,
        "output_type": EXTERNAL_AUDIO_OUTPUT_TYPE,
        "hearing_profile_id": hearing_profile_id,
        "hearing_profiles_path": hearing.hearing_profiles_path.resolve().as_posix(),
        "backend_invocation": build_backend_invocation_metadata(hearing.runner),
        "input_wav_path": item.path.resolve().as_posix(),
        "input_render_metadata_path": None,
        "output_dir": paths["output_dir"],
        "expected_output_wav_path": paths["expected_output_wav_path"],
        "expected_output_metadata_path": paths["expected_output_metadata_path"],
        "processor": processor,
        "calibration": dict(calibration) if calibration is not None else None,
        "outer_middle_ear": effective_outer_middle_ear(hearing),
        "processor_config": build_processor_config(hearing, processor),
        "processing_signature": build_processing_signature(
            hearing, processor, random_seed=config.external_audio.random_seed,
        ),
        "input_source": EXTERNAL_AUDIO_SOURCE,
    }
    if input_sha256 is not None:
        job["input_sha256"] = input_sha256
    return job


def prepare_external_audio(
    config: ExternalAudioDegradationConfig,
    *,
    submit: bool | None = None,
    progress: ProgressReporter | None = None,
) -> ExternalAudioSummary:
    """Plan, and optionally submit, one job per discovered file, hearing profile and processor."""
    progress = progress or ProgressReporter()
    source = config.external_audio
    hearing = config.hearing_degradation
    layout = resolve_external_layout(source.output_dir)
    submit_enabled = hearing.runner.auto_submit if submit is None else submit
    resume_enabled = not hearing.runner.force_rerun
    manifest_path = layout["manifest_path"]

    files = discover_external_audio(source.input_dir, pattern=source.pattern, recursive=source.recursive)
    collisions = find_variant_id_collisions(files)
    profile_ids = [
        profile["hearing_profile_id"]
        for profile in load_hearing_profile_catalog(hearing.hearing_profiles_path, processors=tuple(hearing.processors))
    ]
    records = dict(load_clarity_index(layout["index_path"]))
    calibration_records = load_level_calibration_index(layout["calibration_index_path"])

    progress.begin("Audio externo: inspeccion", total=len(files), unit="archivos")
    updates: dict[str, ClarityRecord] = {}
    new_calibrations: list[RenderCalibrationRecord] = []
    planned_jobs: list[ClarityJobManifestRecord] = []
    current_ids: list[str] = []
    for item in files:
        progress.start(item.relative_path)
        state = _inspect_file(config, item, collision=collisions.get(item.relative_path))
        if state.calibration is not None:
            new_calibrations.append(state.calibration)
        for hearing_profile_id in profile_ids:
            for processor in hearing.processors:
                issue = state.issue_by_processor[processor]
                job = build_external_job_record(
                    config, layout, item, hearing_profile_id=hearing_profile_id, processor=processor,
                    calibration=state.calibration if issue is None else None,
                    input_sha256=state.sha256,
                )
                current_ids.append(job["job_id"])
                if issue is not None:
                    record = _record(job, manifest_path, "skipped", runnable=False, issues=[issue])
                elif resume_enabled and should_resume_clarity_job(records, job, manifest_path=manifest_path):
                    record = inspect_clarity_record(job, manifest_path=manifest_path, attempted=False, resumed=True)
                else:
                    planned_jobs.append(job)
                    record = _record(job, manifest_path, "planned", runnable=True)
                updates[job["job_id"]] = record
        outcome = "omitido" if all(state.issue_by_processor.values()) else "inspeccionado"
        progress.resolve(item.relative_path, outcome)

    _upsert_many_jsonl(layout["index_path"], records, updates)
    upsert_level_calibration_records(layout["calibration_index_path"], calibration_records, new_calibrations)
    write_clarity_job_manifest(manifest_path, planned_jobs)
    progress.finish(f"{len(planned_jobs)} jobs planificados")

    backend_command: list[str] | None = None
    submitted = False
    if not planned_jobs:
        message = "No hay jobs de audio externo pendientes" if files else "No hay archivos que cumplan el patrón"
    elif not submit_enabled:
        message = "Jobs de audio externo preparados; ejecucion pendiente"
    else:
        progress.begin("Audio externo: backend")
        submission = submit_clarity_manifest(hearing.runner, manifest_path, progress=progress)
        backend_command = submission.get("command")
        message = submission["message"]
        withheld = submission.get("blocked_jobs") or {}
        after: dict[str, ClarityRecord] = {}
        for job in planned_jobs:
            reason = withheld.get(job["job_id"])
            if reason is None and submission["status"] == "blocked":
                reason = submission["message"]
            if reason is not None:
                after[job["job_id"]] = _record(job, manifest_path, "blocked", runnable=False, issues=[reason])
            else:
                after[job["job_id"]] = inspect_clarity_record(
                    job, manifest_path=manifest_path, attempted=True, backend_command=backend_command,
                )
        _upsert_many_jsonl(layout["index_path"], records, after)
        submitted = submission["status"] == "submitted"
        progress.finish(message)

    return _summarize(
        {job_id: records[job_id] for job_id in dict.fromkeys(current_ids)}, layout,
        submitted=submitted, auto_submit=submit_enabled, backend_command=backend_command, message=message,
    )


def _record(
    job: ClarityJobManifestRecord, manifest_path: Path, status: ClarityStatus, *, runnable: bool,
    issues: list[str] | None = None,
) -> ClarityRecord:
    return build_clarity_record(
        job, manifest_path=manifest_path, status=status, attempted=False, resumed=False, runnable=runnable,
        validation_issues=issues,
    )


def _summarize(
    records: dict[str, ClarityRecord],
    layout: ExternalAudioLayout,
    *,
    submitted: bool,
    auto_submit: bool,
    backend_command: list[str] | None,
    message: str,
) -> ExternalAudioSummary:
    resumed = sum(1 for record in records.values() if record["resumed"])
    statuses = Counter(record["status"] for record in records.values() if not record["resumed"])
    return {
        "total_jobs": len(records),
        "planned_jobs": statuses["planned"],
        "resumed_jobs": resumed,
        "skipped_jobs": statuses["skipped"],
        "blocked_jobs": statuses["blocked"],
        "completed_jobs": statuses["completed"],
        "failed_jobs": statuses["failed"],
        "partial_jobs": statuses["partial"],
        "submitted": submitted,
        "auto_submit": auto_submit,
        "manifest_path": layout["manifest_path"].as_posix(),
        "index_path": layout["index_path"].as_posix(),
        "output_root": layout["output_root"].as_posix(),
        "backend_command": backend_command,
        "message": message,
    }
