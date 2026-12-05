import json
import math
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict, cast
from uuid import uuid4
import wave

from acoustic_orchestrator.pipeline.render_backends import DEFAULT_SAMPLE_RATE_HZ
from acoustic_orchestrator.pipeline.matlab_runner import RenderVariantPaths
from acoustic_orchestrator.pipeline.render_validation import RenderValidation, RenderValidity, validate_render
from acoustic_orchestrator.pipeline.render_validation import equivalent_render_inputs
from acoustic_orchestrator.pipeline.render_attempt import read_json_object
from acoustic_orchestrator.pipeline.render_history import RenderHistory, history_root, load_render_history, resume_evidence


# input_source of jobs planned from a directory of audio that no render produced.
EXTERNAL_AUDIO_SOURCE = "external_audio"

_INDEX_LOCKS_GUARD = threading.Lock()
_INDEX_LOCKS: dict[Path, threading.Lock] = {}
_INDEX_REPLACE_ATTEMPTS = 10
_INDEX_REPLACE_RETRY_DELAY_S = 0.01

VariantStatus = Literal["planned", "completed", "partial", "failed"]
ClarityStatus = Literal["planned", "submitted", "completed", "partial", "failed", "blocked", "skipped"]
ClarityBatchStatus = Literal["planned", "submitted", "completed", "partial", "failed", "blocked"]
ClarityStatusSummaryKey = Literal[
    "planned_jobs",
    "submitted_jobs",
    "completed_jobs",
    "partial_jobs",
    "failed_jobs",
    "blocked_jobs",
    "skipped_jobs",
]


class ObservedOutputsRecord(TypedDict):
    runtime_manifest: bool
    rendered_wav: bool
    render_metadata: bool


class ValidationRecord(TypedDict):
    ok: bool
    issues: list[str]


class MetadataSnapshot(TypedDict, total=False):
    scene_id: str
    output_type: str
    hrtf_id: str
    circular_array: dict
    coordinate_frame: str
    rendered_wav_path: str
    render_metadata_path: str


class VariantRecord(TypedDict):
    variant_id: str
    scene_id: str
    output_type: str
    status: VariantStatus
    resumed: bool
    attempted: bool
    metadata_required: bool
    runtime_manifest_path: str
    rendered_wav_path: str
    render_metadata_path: str | None
    receiver_ir_path: str | None
    observed_outputs: ObservedOutputsRecord
    metadata_snapshot: MetadataSnapshot | None
    validation: ValidationRecord
    render_validity: NotRequired[RenderValidity]
    attempt_id: NotRequired[str]
    attempt_outcome_path: NotRequired[str]
    completion_path: NotRequired[str]
    process_status: NotRequired[str]
    exit_code: NotRequired[int | None]
    decision: NotRequired[str]
    recovery_reason: NotRequired[str | None]
    updated_at: str


class ClarityBackendInvocationRecord(TypedDict):
    mode: str
    entrypoint: str
    use_uv: bool
    backend_project_path: str | None


class ClarityJobManifestRecord(TypedDict):
    schema_version: str
    run_id: str
    job_id: str
    variant_id: str
    scene_id: str
    output_type: str
    hearing_profile_id: str
    hearing_profiles_path: str
    backend_invocation: ClarityBackendInvocationRecord
    input_wav_path: str
    # None for external audio jobs, which have no render sidecar.
    input_render_metadata_path: str | None
    output_dir: str
    expected_output_wav_path: str
    expected_output_metadata_path: str
    processor: str
    calibration: dict[str, Any] | None
    outer_middle_ear: str
    processor_config: dict[str, Any]
    processing_signature: dict[str, Any]
    # Only external audio jobs carry these; render jobs keep their previous contract.
    input_source: NotRequired[str]
    input_sha256: NotRequired[str]


class ClarityObservedOutputsRecord(TypedDict):
    expected_output_wav: bool
    expected_output_metadata: bool


class ClarityIndexSummary(TypedDict):
    total_jobs: int
    planned_jobs: int
    submitted_jobs: int
    completed_jobs: int
    partial_jobs: int
    failed_jobs: int
    blocked_jobs: int
    skipped_jobs: int
    resumed_jobs: int
    invalid_jobs: int
    batch_status: ClarityBatchStatus


class ClarityRecord(TypedDict):
    run_id: str
    job_id: str
    variant_id: str
    scene_id: str
    output_type: str
    hearing_profile_id: str
    processor: str | None
    status: ClarityStatus
    resumed: bool
    attempted: bool
    runnable: bool
    manifest_path: str
    input_wav_path: str
    input_render_metadata_path: str | None
    hearing_profiles_path: str
    backend_invocation: ClarityBackendInvocationRecord
    output_dir: str
    expected_output_wav_path: str
    expected_output_metadata_path: str
    backend_command: list[str] | None
    observed_outputs: ClarityObservedOutputsRecord
    validation: ValidationRecord
    updated_at: str
    input_source: NotRequired[str]
    input_sha256: NotRequired[str]


def load_variant_index(index_path: Path) -> dict[str, VariantRecord]:
    if not index_path.is_file():
        return {}

    records: dict[str, VariantRecord] = {}
    for raw_line in index_path.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        parsed_record = cast(dict[str, Any], json.loads(raw_line))
        normalized_record = _normalize_variant_record(parsed_record)
        records[normalized_record["variant_id"]] = normalized_record
    return records


def build_planned_variant_record(
    variant_paths: RenderVariantPaths,
    *,
    metadata_required: bool,
) -> VariantRecord:
    record: VariantRecord = {
        "variant_id": variant_paths["variant_id"],
        "scene_id": variant_paths["scene_id"],
        "output_type": variant_paths["output_type"],
        "status": "planned",
        "resumed": False,
        "attempted": False,
        "metadata_required": metadata_required,
        "runtime_manifest_path": variant_paths["runtime_manifest_path"],
        "rendered_wav_path": variant_paths["rendered_wav_path"],
        "render_metadata_path": variant_paths["render_metadata_path"],
        "receiver_ir_path": variant_paths["receiver_ir_path"],
        "observed_outputs": {
            "runtime_manifest": False,
            "rendered_wav": False,
            "render_metadata": False,
        },
        "metadata_snapshot": None,
        "validation": {"ok": True, "issues": []},
        "updated_at": _now_isoformat(),
    }
    return record


def inspect_variant(
    variant_paths: RenderVariantPaths,
    *,
    metadata_required: bool,
    attempted: bool,
    resumed: bool = False,
    render_validation: RenderValidation | None = None,
    resume_history: RenderHistory | None = None,
) -> VariantRecord:
    observed_outputs = _observe_outputs(variant_paths)
    metadata_snapshot, validation_issues = _read_render_metadata(variant_paths["render_metadata_path"])
    if render_validation is None:
        render_validation = validate_render(variant_paths, metadata_required=metadata_required)
    validation_issues.extend(render_validation.as_record()["issues"])

    required_outputs = [
        observed_outputs["runtime_manifest"],
        observed_outputs["rendered_wav"],
    ]
    if metadata_required:
        required_outputs.append(observed_outputs["render_metadata"])

    if not attempted and not resumed:
        status: VariantStatus = "planned"
    elif all(required_outputs) and render_validation.validity == "valid":
        status = "completed"
    elif observed_outputs["rendered_wav"] or observed_outputs["render_metadata"]:
        status = "partial"
    else:
        status = "failed"

    validation_issues.extend(
        _validate_variant(
            variant_paths,
            metadata_required=metadata_required,
            observed_outputs=observed_outputs,
            metadata_snapshot=metadata_snapshot,
        )
    )
    if validation_issues and status == "completed":
        status = "partial"

    record: VariantRecord = {
        "variant_id": variant_paths["variant_id"],
        "scene_id": variant_paths["scene_id"],
        "output_type": variant_paths["output_type"],
        "status": status,
        "resumed": resumed,
        "attempted": attempted,
        "metadata_required": metadata_required,
        "runtime_manifest_path": variant_paths["runtime_manifest_path"],
        "rendered_wav_path": variant_paths["rendered_wav_path"],
        "render_metadata_path": variant_paths["render_metadata_path"],
        "receiver_ir_path": variant_paths["receiver_ir_path"],
        "observed_outputs": observed_outputs,
        "metadata_snapshot": metadata_snapshot,
        "render_validity": render_validation.validity,
        "validation": {
            "ok": not validation_issues,
            "issues": list(dict.fromkeys(validation_issues)),
        },
        "updated_at": _now_isoformat(),
    }
    if resumed:
        history = resume_history if resume_history is not None else load_render_history(history_root(variant_paths))
        allowed, prior = resume_evidence(history, variant_paths, None)
        if allowed and prior is not None:
            for field_name in ("attempt_id", "completion_path", "process_status", "exit_code", "decision", "recovery_reason"):
                cast(dict[str, Any], record)[field_name] = prior.get(field_name)
            record["attempt_outcome_path"] = prior["_outcome_path"].as_posix()
        elif not allowed:
            record["validation"]["ok"] = False
            record["validation"]["issues"].append("resume_history_not_accepted")
            record["render_validity"] = "not_verifiable"
            record["status"] = "partial" if observed_outputs["rendered_wav"] or observed_outputs["render_metadata"] else "failed"
    return record


def should_resume_variant(
    existing_records: dict[str, VariantRecord],
    variant_paths: RenderVariantPaths,
    *,
    metadata_required: bool,
    history: RenderHistory | None = None,
    expected_manifest: dict[str, Any] | None = None,
) -> bool:
    existing_record = existing_records.get(variant_paths["variant_id"])
    if existing_record is not None:
        if existing_record["status"] != "completed":
            return False
        if not existing_record["validation"]["ok"]:
            return False

    if history is None:
        history = load_render_history(history_root(variant_paths, existing_record))
    allowed, _ = resume_evidence(history, variant_paths, existing_record, expected_manifest)
    if not allowed:
        return False
    if expected_manifest is not None:
        try:
            current = read_json_object(Path(variant_paths["runtime_manifest_path"]))
            if not equivalent_render_inputs(expected_manifest, current):
                return False
        except (OSError, ValueError):
            return False

    validation = validate_render(variant_paths, metadata_required=metadata_required, profile="reuse")
    return validation.validity == "valid"


def upsert_variant(index_path: Path, records: dict[str, VariantRecord], record: VariantRecord) -> None:
    _upsert_jsonl(index_path=index_path, records=records, key=record["variant_id"], record=record)


def upsert_variants(index_path: Path, records: dict[str, VariantRecord], new_records: list[VariantRecord]) -> None:
    """Upsert many variants with a single index rewrite (avoids O(n^2) publishing)."""
    if new_records:
        _upsert_many_jsonl(index_path, records, {record["variant_id"]: record for record in new_records})


def summarize_variant_index(records: dict[str, VariantRecord]) -> dict[str, int]:
    summary = {
        "total_variants": len(records),
        "planned_variants": 0,
        "completed_variants": 0,
        "partial_variants": 0,
        "failed_variants": 0,
        "resumed_variants": 0,
        "inconsistent_variants": 0,
    }

    for record in records.values():
        summary[f"{record['status']}_variants"] += 1
        if record["resumed"]:
            summary["resumed_variants"] += 1
        if not record["validation"]["ok"]:
            summary["inconsistent_variants"] += 1

    return summary


def write_clarity_job_manifest(manifest_path: Path, jobs: list[ClarityJobManifestRecord]) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(job, sort_keys=True) for job in jobs]
    manifest_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def load_clarity_index(index_path: Path) -> dict[str, ClarityRecord]:
    if not index_path.is_file():
        return {}

    records: dict[str, ClarityRecord] = {}
    for raw_line in index_path.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        parsed_record = cast(dict[str, Any], json.loads(raw_line))
        normalized_record = _normalize_clarity_record(parsed_record)
        records[normalized_record["job_id"]] = normalized_record
    return records


def build_clarity_record(
    job: ClarityJobManifestRecord,
    *,
    manifest_path: Path,
    status: ClarityStatus,
    attempted: bool,
    resumed: bool,
    runnable: bool,
    backend_command: list[str] | None = None,
    validation_issues: list[str] | None = None,
) -> ClarityRecord:
    observed_outputs = _observe_clarity_outputs(job)
    record: ClarityRecord = {
        "run_id": job["run_id"],
        "job_id": job["job_id"],
        "variant_id": job["variant_id"],
        "scene_id": job["scene_id"],
        "output_type": job["output_type"],
        "hearing_profile_id": job["hearing_profile_id"],
        "processor": job["processor"],
        "status": status,
        "resumed": resumed,
        "attempted": attempted,
        "runnable": runnable,
        "manifest_path": manifest_path.resolve().as_posix(),
        "input_wav_path": job["input_wav_path"],
        "input_render_metadata_path": job["input_render_metadata_path"],
        "hearing_profiles_path": job["hearing_profiles_path"],
        "backend_invocation": job["backend_invocation"],
        "output_dir": job["output_dir"],
        "expected_output_wav_path": job["expected_output_wav_path"],
        "expected_output_metadata_path": job["expected_output_metadata_path"],
        "backend_command": backend_command,
        "observed_outputs": observed_outputs,
        "validation": {"ok": not (validation_issues or []), "issues": list(validation_issues or [])},
        "updated_at": _now_isoformat(),
    }
    if "input_source" in job:
        record["input_source"] = job["input_source"]
    if "input_sha256" in job:
        record["input_sha256"] = job["input_sha256"]
    return record


def inspect_clarity_record(
    job: ClarityJobManifestRecord,
    *,
    manifest_path: Path,
    attempted: bool,
    resumed: bool = False,
    backend_command: list[str] | None = None,
) -> ClarityRecord:
    observed_outputs = _observe_clarity_outputs(job)
    result_metadata, metadata_read_issues = _read_clarity_result_metadata(job["expected_output_metadata_path"])
    validation_issues = list(metadata_read_issues)
    validation_issues.extend(_validate_clarity_result(job, observed_outputs, result_metadata))
    status = _derive_clarity_status(
        attempted=attempted,
        resumed=resumed,
        observed_outputs=observed_outputs,
        result_metadata=result_metadata,
        validation_issues=validation_issues,
    )

    return build_clarity_record(
        job,
        manifest_path=manifest_path,
        status=status,
        attempted=attempted,
        resumed=resumed,
        runnable=True,
        backend_command=backend_command,
        validation_issues=validation_issues,
    )


def should_resume_clarity_job(
    existing_records: dict[str, ClarityRecord],
    job: ClarityJobManifestRecord,
    *,
    manifest_path: Path,
) -> bool:
    existing_record = existing_records.get(job["job_id"])
    if existing_record is not None and not existing_record["validation"]["ok"]:
        return False

    current_record = inspect_clarity_record(
        job,
        manifest_path=manifest_path,
        attempted=False,
        resumed=True,
    )
    return current_record["status"] in {"completed", "skipped"} and current_record["validation"]["ok"]


def upsert_clarity_record(index_path: Path, records: dict[str, ClarityRecord], record: ClarityRecord) -> None:
    _upsert_jsonl(index_path=index_path, records=records, key=record["job_id"], record=record)


def summarize_clarity_index(records: dict[str, ClarityRecord]) -> ClarityIndexSummary:
    summary: ClarityIndexSummary = {
        "total_jobs": len(records),
        "planned_jobs": 0,
        "submitted_jobs": 0,
        "completed_jobs": 0,
        "partial_jobs": 0,
        "failed_jobs": 0,
        "blocked_jobs": 0,
        "skipped_jobs": 0,
        "resumed_jobs": 0,
        "invalid_jobs": 0,
        "batch_status": "blocked",
    }

    for record in records.values():
        status_key = _clarity_status_summary_key(record["status"])
        summary[status_key] += 1
        if record["resumed"]:
            summary["resumed_jobs"] += 1
        if not record["validation"]["ok"]:
            summary["invalid_jobs"] += 1

    summary["batch_status"] = _summarize_clarity_batch_status(records)

    return summary


def _clarity_status_summary_key(status: ClarityStatus) -> ClarityStatusSummaryKey:
    status_to_summary_key: dict[ClarityStatus, ClarityStatusSummaryKey] = {
        "planned": "planned_jobs",
        "submitted": "submitted_jobs",
        "completed": "completed_jobs",
        "partial": "partial_jobs",
        "failed": "failed_jobs",
        "blocked": "blocked_jobs",
        "skipped": "skipped_jobs",
    }
    return status_to_summary_key[status]


def _normalize_variant_record(record: dict[str, Any]) -> VariantRecord:
    render_metadata_path = cast(str | None, record.get("render_metadata_path"))
    observed_outputs = cast(ObservedOutputsRecord | None, record.get("observed_outputs")) or {
        "runtime_manifest": _path_exists(record.get("runtime_manifest_path")),
        "rendered_wav": _path_exists(record.get("rendered_wav_path")),
        "render_metadata": _path_exists(render_metadata_path),
    }
    metadata_snapshot = cast(MetadataSnapshot | None, record.get("metadata_snapshot"))
    validation = cast(ValidationRecord | None, record.get("validation")) or {"ok": True, "issues": []}

    normalized: VariantRecord = {
        "variant_id": cast(str, record["variant_id"]),
        "scene_id": cast(str, record["scene_id"]),
        "output_type": cast(str, record["output_type"]),
        "status": cast(VariantStatus, record.get("status", "completed")),
        "resumed": bool(record.get("resumed", False)),
        "attempted": bool(record.get("attempted", False)),
        "metadata_required": bool(record.get("metadata_required", False)),
        "runtime_manifest_path": cast(str, record["runtime_manifest_path"]),
        "rendered_wav_path": cast(str, record["rendered_wav_path"]),
        "render_metadata_path": render_metadata_path,
        "receiver_ir_path": cast(str | None, record["receiver_ir_path"]),
        "observed_outputs": observed_outputs,
        "metadata_snapshot": metadata_snapshot,
        "validation": {
            "ok": bool(validation.get("ok", True)),
            "issues": [str(issue) for issue in validation.get("issues", [])],
        },
        "updated_at": cast(str, record.get("updated_at", _now_isoformat())),
    }
    if "render_validity" in record:
        normalized["render_validity"] = cast(RenderValidity, record["render_validity"])
    for field_name in ("attempt_id", "attempt_outcome_path", "completion_path", "process_status", "exit_code",
                       "decision", "recovery_reason"):
        if field_name in record:
            cast(dict[str, Any], normalized)[field_name] = record[field_name]
    return normalized


def _normalize_clarity_record(record: dict[str, Any]) -> ClarityRecord:
    observed_outputs = cast(ClarityObservedOutputsRecord | None, record.get("observed_outputs")) or {
        "expected_output_wav": _path_exists(record.get("expected_output_wav_path")),
        "expected_output_metadata": _path_exists(record.get("expected_output_metadata_path")),
    }
    validation = cast(ValidationRecord | None, record.get("validation")) or {"ok": True, "issues": []}
    backend_command = record.get("backend_command")

    normalized: ClarityRecord = {
        "run_id": cast(str, record.get("run_id", "")),
        "job_id": cast(str, record["job_id"]),
        "variant_id": cast(str, record["variant_id"]),
        "scene_id": cast(str, record["scene_id"]),
        "output_type": cast(str, record["output_type"]),
        "hearing_profile_id": cast(str, record.get("hearing_profile_id", "default")),
        # Records written before per-processor layouts carry no processor (legacy, never resumed).
        "processor": _pick_string(record.get("processor")),
        "status": cast(ClarityStatus, record.get("status", "planned")),
        "resumed": bool(record.get("resumed", False)),
        "attempted": bool(record.get("attempted", False)),
        "runnable": bool(record.get("runnable", True)),
        "manifest_path": cast(str, record["manifest_path"]),
        "input_wav_path": cast(str, record["input_wav_path"]),
        "input_render_metadata_path": _load_render_metadata_path(record),
        "hearing_profiles_path": cast(str, record["hearing_profiles_path"]),
        "backend_invocation": {
            "mode": str(_as_dict(record.get("backend_invocation")).get("mode", "direct")),
            "entrypoint": str(_as_dict(record.get("backend_invocation")).get("entrypoint", "")),
            "use_uv": bool(_as_dict(record.get("backend_invocation")).get("use_uv", False)),
            "backend_project_path": _pick_string(_as_dict(record.get("backend_invocation")).get("backend_project_path")),
        },
        "output_dir": cast(str, record["output_dir"]),
        "expected_output_wav_path": cast(str, record["expected_output_wav_path"]),
        "expected_output_metadata_path": cast(str, record["expected_output_metadata_path"]),
        "backend_command": [str(part) for part in backend_command] if isinstance(backend_command, list) else None,
        "observed_outputs": observed_outputs,
        "validation": {
            "ok": bool(validation.get("ok", True)),
            "issues": [str(issue) for issue in validation.get("issues", [])],
        },
        "updated_at": cast(str, record.get("updated_at", _now_isoformat())),
    }
    input_source = _pick_string(record.get("input_source"))
    if input_source is not None:
        normalized["input_source"] = input_source
    input_sha256 = _pick_string(record.get("input_sha256"))
    if input_sha256 is not None:
        normalized["input_sha256"] = input_sha256
    return normalized


def _observe_outputs(variant_paths: RenderVariantPaths) -> ObservedOutputsRecord:
    metadata_path = variant_paths["render_metadata_path"]
    return {
        "runtime_manifest": Path(variant_paths["runtime_manifest_path"]).is_file(),
        "rendered_wav": Path(variant_paths["rendered_wav_path"]).is_file(),
        "render_metadata": Path(metadata_path).is_file() if metadata_path else False,
    }


def _observe_clarity_outputs(job: ClarityJobManifestRecord) -> ClarityObservedOutputsRecord:
    return {
        "expected_output_wav": Path(job["expected_output_wav_path"]).is_file(),
        "expected_output_metadata": Path(job["expected_output_metadata_path"]).is_file(),
    }


def _read_render_metadata(render_metadata_path: str | None) -> tuple[MetadataSnapshot | None, list[str]]:
    if not render_metadata_path:
        return None, []

    metadata_path = Path(render_metadata_path)
    if not metadata_path.is_file():
        return None, []

    try:
        payload = cast(dict[str, Any], json.loads(metadata_path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        return None, [f"render_metadata_parse_error: {exc}"]

    if not isinstance(payload, dict):
        return None, ["render_metadata_payload_not_object"]

    summary = _as_dict(payload.get("summary"))
    render = _as_dict(payload.get("render"))

    metadata_snapshot: MetadataSnapshot = {}
    receiver = _as_dict(payload.get("receiver"))
    if isinstance(receiver.get("circular_array"), dict):
        metadata_snapshot["circular_array"] = receiver["circular_array"]
    if isinstance(receiver.get("coordinate_frame"), str):
        metadata_snapshot["coordinate_frame"] = receiver["coordinate_frame"]
    scene_id = _pick_string(payload.get("scene_id"), summary.get("scene_id"))
    output_type = _pick_string(payload.get("output_type"), summary.get("output_type"))
    hrtf_id = _pick_string(payload.get("hrtf_id"), summary.get("hrtf_id"))
    rendered_wav_path = _pick_string(
        render.get("output_wav_path"),
        payload.get("output_wav_path"),
        summary.get("output_wav_path"),
    )
    normalized_render_metadata_path = _pick_string(
        render.get("output_metadata_path"),
        payload.get("output_metadata_path"),
        summary.get("output_metadata_path"),
    )

    if scene_id is not None:
        metadata_snapshot["scene_id"] = scene_id
    if output_type is not None:
        metadata_snapshot["output_type"] = output_type
    if hrtf_id is not None:
        metadata_snapshot["hrtf_id"] = hrtf_id
    if rendered_wav_path is not None:
        metadata_snapshot["rendered_wav_path"] = rendered_wav_path
    if normalized_render_metadata_path is not None:
        metadata_snapshot["render_metadata_path"] = normalized_render_metadata_path

    return (metadata_snapshot or None), []


def _read_clarity_result_metadata(metadata_path_value: str) -> tuple[dict[str, Any] | None, list[str]]:
    metadata_path = Path(metadata_path_value)
    if not metadata_path.is_file():
        return None, []

    try:
        payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"clarity_result_parse_error: {exc}"]

    if not isinstance(payload, dict):
        return None, ["clarity_result_payload_not_object"]

    return cast(dict[str, Any], payload), []


def _validate_variant(
    variant_paths: RenderVariantPaths,
    *,
    metadata_required: bool,
    observed_outputs: ObservedOutputsRecord,
    metadata_snapshot: MetadataSnapshot | None,
) -> list[str]:
    issues: list[str] = []
    if variant_paths["output_type"] == "circular_array":
        issues.extend(_validate_array_outputs(variant_paths, observed_outputs, metadata_snapshot))
    if metadata_required and not observed_outputs["render_metadata"]:
        issues.append("render_metadata_missing")

    if observed_outputs["render_metadata"] and metadata_snapshot is None:
        issues.append("render_metadata_missing_stable_fields")
        return issues

    if metadata_snapshot is None:
        return issues

    observed_scene_id = metadata_snapshot.get("scene_id")
    if observed_scene_id is not None and observed_scene_id != variant_paths["scene_id"]:
        issues.append(f"scene_id mismatch: expected {variant_paths['scene_id']} got {observed_scene_id}")

    observed_output_type = metadata_snapshot.get("output_type")
    if observed_output_type is not None and observed_output_type != variant_paths["output_type"]:
        issues.append(f"output_type mismatch: expected {variant_paths['output_type']} got {observed_output_type}")

    observed_hrtf_id = metadata_snapshot.get("hrtf_id")
    if observed_hrtf_id is not None and observed_hrtf_id != variant_paths["output_type"]:
        issues.append(f"hrtf_id mismatch: expected {variant_paths['output_type']} got {observed_hrtf_id}")

    observed_wav_path = metadata_snapshot.get("rendered_wav_path")
    if observed_wav_path is not None and _normalize_path(observed_wav_path) != _normalize_path(variant_paths["rendered_wav_path"]):
        issues.append(
            "rendered_wav_path mismatch: expected "
            f"{_normalize_path(variant_paths['rendered_wav_path'])} got {_normalize_path(observed_wav_path)}"
        )

    observed_metadata_path = metadata_snapshot.get("render_metadata_path")
    expected_metadata_path = variant_paths["render_metadata_path"]
    if (
        observed_metadata_path is not None
        and expected_metadata_path
        and _normalize_path(observed_metadata_path) != _normalize_path(expected_metadata_path)
    ):
        issues.append(
            "render_metadata_path mismatch: expected "
            f"{_normalize_path(expected_metadata_path)} got {_normalize_path(observed_metadata_path)}"
        )

    return issues


def _matches_array_value(expected: Any, observed: Any) -> bool:
    if isinstance(expected, dict):
        return isinstance(observed, dict) and all(
            key in observed and _matches_array_value(value, observed[key]) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(observed, list) and len(expected) == len(observed) and all(
            _matches_array_value(a, b) for a, b in zip(expected, observed, strict=True)
        )
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return isinstance(observed, (int, float)) and not isinstance(observed, bool) and (
            math.isfinite(observed) and math.isclose(expected, observed, rel_tol=1e-9, abs_tol=1e-6)
        )
    return expected == observed


def _validate_array_outputs(
    paths: RenderVariantPaths, observed: ObservedOutputsRecord, metadata: MetadataSnapshot | None
) -> list[str]:
    issues: list[str] = []
    expected = paths.get("circular_array")
    if expected is None:
        return ["array_planned_geometry_missing"]
    if observed["rendered_wav"]:
        try:
            with wave.open(paths["rendered_wav_path"], "rb") as audio:
                if audio.getnchannels() != expected["num_microphones"]:
                    issues.append("array_wav_channel_count_mismatch")
                if audio.getframerate() != paths.get("sample_rate_hz", DEFAULT_SAMPLE_RATE_HZ):
                    issues.append("array_wav_sample_rate_mismatch")
        except (OSError, EOFError, wave.Error) as exc:
            issues.append(f"array_wav_unreadable: {exc}")
    if observed["runtime_manifest"]:
        try:
            runtime = json.loads(Path(paths["runtime_manifest_path"]).read_text(encoding="utf-8"))
            receiver = _as_dict(_as_dict(runtime).get("receiver"))
            if not _matches_array_value(expected, receiver.get("circular_array")):
                issues.append("array_runtime_geometry_mismatch")
            if receiver.get("hrtfs") or _as_dict(runtime.get("render")).get("active_output_type") != "circular_array":
                issues.append("array_runtime_selection_mismatch")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            issues.append(f"array_runtime_unreadable: {exc}")
    if observed["render_metadata"]:
        if metadata is None or not _matches_array_value(expected, metadata.get("circular_array")):
            issues.append("array_metadata_geometry_mismatch")
        if metadata is None or metadata.get("coordinate_frame") != "public_xyz_y_up":
            issues.append("array_metadata_coordinate_frame_mismatch")
        if metadata is None or metadata.get("output_type") != "circular_array":
            issues.append("array_metadata_output_type_missing")
    elif not observed["runtime_manifest"]:
        issues.append("array_provenance_missing")
    return issues


def _validate_clarity_result(
    job: ClarityJobManifestRecord,
    observed_outputs: ClarityObservedOutputsRecord,
    result_metadata: dict[str, Any] | None,
) -> list[str]:
    issues: list[str] = []
    external = is_external_audio_job(job)
    if not job["hearing_profile_id"].strip():
        issues.append("hearing_profile_id_missing")
    if not external and not (job["input_render_metadata_path"] or "").strip():
        issues.append("input_render_metadata_path_missing")
    if not observed_outputs["expected_output_metadata"]:
        issues.append(f"expected_output_metadata_missing: {job['expected_output_metadata_path']}")
        return issues

    if result_metadata is None:
        issues.append("clarity_result_missing_stable_fields")
        return issues

    issues.extend(_validate_required_string(result_metadata, "schema_version", prefix="clarity_result"))
    issues.extend(_validate_matching_field(result_metadata, "job_id", job["job_id"]))
    issues.extend(_validate_matching_field(result_metadata, "variant_id", job["variant_id"]))
    issues.extend(_validate_matching_field(result_metadata, "scene_id", job["scene_id"]))
    issues.extend(_validate_matching_field(result_metadata, "output_type", job["output_type"]))
    issues.extend(_validate_matching_field(result_metadata, "hearing_profile_id", job["hearing_profile_id"]))
    issues.extend(_validate_matching_field(result_metadata, "input_wav_path", job["input_wav_path"]))
    if external:
        # External audio has no render sidecar; its identity is the source and content hash instead.
        issues.extend(_validate_matching_field(result_metadata, "input_source", EXTERNAL_AUDIO_SOURCE))
        issues.extend(_validate_matching_field(result_metadata, "input_sha256", job.get("input_sha256", "")))
    else:
        issues.extend(
            _validate_matching_field(
                result_metadata,
                "input_render_metadata_path",
                job["input_render_metadata_path"] or "",
            )
        )

    result_status = _pick_string(result_metadata.get("status"))
    if result_status is None:
        issues.append("clarity_result_status_missing")
        return issues

    if result_status == "completed":
        if not observed_outputs["expected_output_wav"]:
            issues.append(f"expected_output_wav_missing: {job['expected_output_wav_path']}")
        issues.extend(_validate_matching_field(result_metadata, "output_wav_path", job["expected_output_wav_path"]))
        issues.extend(_validate_processing_identity(job, result_metadata))
        degradation_applied = _as_dict(result_metadata.get("degradation_applied"))
        if not degradation_applied:
            issues.append("clarity_result_degradation_applied_missing")
        else:
            if not isinstance(degradation_applied.get("left"), dict):
                issues.append("clarity_result_degradation_left_missing")
            if not isinstance(degradation_applied.get("right"), dict):
                issues.append("clarity_result_degradation_right_missing")
    elif result_status == "failed":
        output_wav_path = result_metadata.get("output_wav_path")
        if output_wav_path not in {None, ""}:
            issues.append("clarity_result_failed_output_wav_path_must_be_null")
        error_payload = _as_dict(result_metadata.get("error"))
        issues.extend(_validate_required_string(error_payload, "type", prefix="clarity_result_error"))
        issues.extend(_validate_required_string(error_payload, "message", prefix="clarity_result_error"))
    elif result_status != "partial":
        issues.append(f"clarity_result_status_unexpected: {result_status}")

    return issues


def _derive_clarity_status(
    *,
    attempted: bool,
    resumed: bool,
    observed_outputs: ClarityObservedOutputsRecord,
    result_metadata: dict[str, Any] | None,
    validation_issues: list[str],
) -> ClarityStatus:
    if not attempted and not resumed:
        return "planned"

    if result_metadata is None:
        if observed_outputs["expected_output_wav"] or observed_outputs["expected_output_metadata"]:
            return "partial"
        return "failed"

    result_status = _pick_string(result_metadata.get("status"))
    if result_status == "completed":
        if observed_outputs["expected_output_wav"] and observed_outputs["expected_output_metadata"] and not validation_issues:
            return "skipped" if resumed and not attempted else "completed"
        return "partial"

    if result_status == "failed":
        if observed_outputs["expected_output_wav"]:
            return "partial"
        if not validation_issues:
            return "failed"
        return "partial"

    if result_status == "partial":
        return "partial"

    if observed_outputs["expected_output_wav"] or observed_outputs["expected_output_metadata"]:
        return "partial"
    return "failed"


def _summarize_clarity_batch_status(records: dict[str, ClarityRecord]) -> ClarityBatchStatus:
    if not records:
        return "blocked"

    runnable_records = [record for record in records.values() if record["runnable"]]
    if not runnable_records:
        return "blocked"

    runnable_statuses = {record["status"] for record in runnable_records}
    all_statuses = {record["status"] for record in records.values()}
    terminal_mixed_statuses = {"failed", "partial", "blocked"}

    if any(status == "submitted" for status in runnable_statuses):
        return "submitted"

    if any(status == "planned" for status in runnable_statuses):
        return "planned"

    if runnable_statuses.issubset({"completed", "skipped"}):
        return "completed"

    if runnable_statuses == {"failed"}:
        return "failed"

    if any(status in {"completed", "skipped"} for status in runnable_statuses) and any(
        status in terminal_mixed_statuses for status in all_statuses
    ):
        return "partial"

    if any(status == "partial" for status in runnable_statuses):
        return "partial"

    if any(status == "failed" for status in runnable_statuses):
        return "failed"

    return "partial"


def _validate_processing_identity(job: ClarityJobManifestRecord, result_metadata: dict[str, Any]) -> list[str]:
    """A completed sidecar must come from the job's processor, signature and render scale K."""
    issues: list[str] = []
    observed_processor = _pick_string(_as_dict(result_metadata.get("processor")).get("name"))
    if observed_processor != job["processor"]:
        issues.append(f"clarity_result_processor_mismatch: expected {job['processor']} got {observed_processor}")
    observed_signature = result_metadata.get("processing_signature")
    if not isinstance(observed_signature, dict):
        issues.append("clarity_result_processing_signature_missing")
    elif json.dumps(observed_signature, sort_keys=True) != json.dumps(job["processing_signature"], sort_keys=True):
        issues.append("clarity_result_processing_signature_mismatch")
    expected_scale = _as_dict(job["calibration"]).get("effective_scale_db_spl")
    observed_calibration = result_metadata.get("calibration")
    if not isinstance(observed_calibration, dict):
        issues.append("clarity_result_calibration_missing")
    elif observed_calibration.get("effective_scale_db_spl") != expected_scale:
        issues.append(
            "clarity_result_calibration_mismatch: expected effective_scale_db_spl "
            f"{expected_scale} got {observed_calibration.get('effective_scale_db_spl')}"
        )
    return issues


def _validate_required_string(payload: dict[str, Any], field_name: str, *, prefix: str) -> list[str]:
    value = _pick_string(payload.get(field_name))
    if value is None:
        return [f"{prefix}_{field_name}_missing"]
    return []


def is_external_audio_job(job: ClarityJobManifestRecord) -> bool:
    return job.get("input_source") == EXTERNAL_AUDIO_SOURCE


def _load_render_metadata_path(record: dict[str, Any]) -> str | None:
    # External audio records store null; legacy render records may lack the field.
    if record.get("input_source") == EXTERNAL_AUDIO_SOURCE:
        return _pick_string(record.get("input_render_metadata_path"))
    return cast(str, record.get("input_render_metadata_path") or "")


def _validate_matching_field(payload: dict[str, Any], field_name: str, expected_value: str) -> list[str]:
    observed_value = _pick_string(payload.get(field_name))
    if observed_value is None:
        return [f"clarity_result_{field_name}_missing"]
    if _normalize_path_if_possible(observed_value) != _normalize_path_if_possible(expected_value):
        return [f"clarity_result_{field_name}_mismatch: expected {expected_value} got {observed_value}"]
    return []


def _normalize_path_if_possible(value: str) -> str:
    if value.startswith(".") or "/" in value or "\\" in value:
        return _normalize_path(value)
    return value


def _pick_string(*values: object) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value
    return None


def _as_dict(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _normalize_path(path_value: str) -> str:
    return Path(path_value).resolve().as_posix()


def _path_exists(path_value: object) -> bool:
    return isinstance(path_value, str) and Path(path_value).is_file()


def _now_isoformat() -> str:
    return datetime.now(UTC).isoformat()


@contextmanager
def _index_write_lock(index_path: Path) -> Iterator[None]:
    resolved_path = index_path.resolve()
    with _INDEX_LOCKS_GUARD:
        lock = _INDEX_LOCKS.setdefault(resolved_path, threading.Lock())
    with lock:
        yield


def _index_temp_path(index_path: Path) -> Path:
    return index_path.with_name(
        f".{index_path.name}.{os.getpid()}.{threading.get_ident()}.{uuid4().hex}.tmp"
    )


def _replace_index(temp_path: Path, index_path: Path) -> None:
    for attempt in range(_INDEX_REPLACE_ATTEMPTS):
        try:
            temp_path.replace(index_path)
            return
        except PermissionError:
            if attempt == _INDEX_REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_INDEX_REPLACE_RETRY_DELAY_S)


def _upsert_jsonl(index_path: Path, records: dict[str, Any], key: str, record: Any) -> None:
    _upsert_many_jsonl(index_path, records, {key: record})


def _upsert_many_jsonl(index_path: Path, records: dict[str, Any], updates: dict[str, Any]) -> None:
    """Merge ``updates`` into ``records`` and rewrite the index once."""
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with _index_write_lock(index_path):
        records.update(updates)
        temp_path = _index_temp_path(index_path)
        lines = [json.dumps(records[current_key], sort_keys=True) for current_key in sorted(records)]
        try:
            temp_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            _replace_index(temp_path, index_path)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
