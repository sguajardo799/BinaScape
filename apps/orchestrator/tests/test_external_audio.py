import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from test_external_audio_config import CALIBRATION, write_external_config
from typer.testing import CliRunner

from acoustic_orchestrator.cli import app
from acoustic_orchestrator.config.external_audio import load_external_audio_config
from acoustic_orchestrator.pipeline.external_audio import (
    ExternalAudioFile,
    discover_external_audio,
    find_variant_id_collisions,
    prepare_external_audio,
    resolve_external_layout,
)
from acoustic_orchestrator.pipeline.output_index import load_clarity_index
from acoustic_orchestrator.pipeline.output_paths import resolve_external_job_paths

WHIS = CALIBRATION + "  processors: [msbg, whis]\n  outer_middle_ear: itu\n  whis: {install_root: whis}\n"
RUNNER = "  runner: {entrypoint: fake-backend, use_uv: false}\n"


def _wav(path: Path, *, fs: int = 44100, channels: int = 2, fmt: str = "WAV", silent: bool = False,
         seconds: float = 0.05, gain: float = 0.1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(fs * seconds)
    audio = np.zeros((n, channels)) if silent else gain * np.random.default_rng(len(path.name)).standard_normal((n, channels))
    sf.write(path, audio, fs, format=fmt, subtype="PCM_16")
    return path


def _config(tmp_path: Path, *, hearing: str = CALIBRATION + RUNNER, source: str = ""):
    return load_external_audio_config(write_external_config(tmp_path, hearing_extra=hearing, source_extra=source))


def _manifest(tmp_path: Path) -> list[dict]:
    text = (tmp_path / "out" / "metadata" / "external_jobs.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _issues(tmp_path: Path) -> dict[str, list[str]]:
    index = load_clarity_index(tmp_path / "out" / "metadata" / "external_index.jsonl")
    return {job_id: record["validation"]["issues"] for job_id, record in index.items() if record["status"] == "skipped"}


# --- 5.1 discovery, identity and mirrored layout -----------------------------------------------

def _tree(root: Path) -> None:
    for relative in ("a.wav", "s1/b.wav", "s1/s2/s3/c.wav"):
        _wav(root / relative)
    (root / "s1" / "notes.txt").write_text("x", encoding="utf-8")


def test_recursive_discovery_finds_every_depth_in_relative_path_order(tmp_path: Path) -> None:
    _tree(tmp_path)

    files = discover_external_audio(tmp_path, pattern="*.wav", recursive=True)

    assert [item.relative_path for item in files] == ["a.wav", "s1/b.wav", "s1/s2/s3/c.wav"]
    assert [(item.variant_id, item.scene_id) for item in files] == [
        ("a", "."), ("s1/b", "s1"), ("s1/s2/s3/c", "s1/s2/s3"),
    ]


def test_non_recursive_discovery_only_reads_the_first_level(tmp_path: Path) -> None:
    _tree(tmp_path)

    assert [item.relative_path for item in discover_external_audio(tmp_path, pattern="*.wav", recursive=False)] == ["a.wav"]


def test_pattern_ignores_case(tmp_path: Path) -> None:
    _wav(tmp_path / "LOUD.WAV")

    assert [item.relative_path for item in discover_external_audio(tmp_path, pattern="*.wav", recursive=True)] == ["LOUD.WAV"]


def test_symlinked_directory_is_not_walked(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _wav(outside / "x.wav")
    corpus = tmp_path / "corpus"
    _wav(corpus / "a.wav")
    try:
        os.symlink(outside, corpus / "link", target_is_directory=True)
    except OSError:
        pytest.skip("el sistema no permite crear enlaces simbólicos")

    assert [item.relative_path for item in discover_external_audio(corpus, pattern="*.wav", recursive=True)] == ["a.wav"]


@pytest.mark.skipif(os.name != "nt", reason="las junctions son propias de Windows")
def test_windows_junction_is_not_walked(tmp_path: Path) -> None:
    import _winapi

    outside = tmp_path / "outside"
    _wav(outside / "x.wav")
    corpus = tmp_path / "corpus"
    _wav(corpus / "a.wav")
    _winapi.CreateJunction(str(outside), str(corpus / "link"))

    assert [item.relative_path for item in discover_external_audio(corpus, pattern="*.wav", recursive=True)] == ["a.wav"]


def test_case_only_variant_ids_collide() -> None:
    files = [ExternalAudioFile(Path(name), name, name.rsplit(".", 1)[0], "a") for name in ("a/x.wav", "a/X.WAV", "a/y.wav")]

    assert find_variant_id_collisions(files) == {
        "a/x.wav": "variant_id_collision:a/X.WAV,a/x.wav",
        "a/X.WAV": "variant_id_collision:a/X.WAV,a/x.wav",
    }


def test_colliding_files_are_skipped(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    _wav(corpus / "a" / "x.wav")
    _wav(corpus / "a" / "x.flac", fmt="FLAC")
    _wav(corpus / "a" / "y.wav")
    config = _config(tmp_path, source="  pattern: '*'\n")

    summary = prepare_external_audio(config)

    # Both files map to variant a/x and share its job id: one skipped record names them both.
    assert [job["variant_id"] for job in _manifest(tmp_path)] == ["a/y"]
    assert _issues(tmp_path) == {"clarity__a/x__mild_loss__msbg": ["variant_id_collision:a/x.flac,a/x.wav"]}
    assert summary["planned_jobs"] == 1 and summary["skipped_jobs"] == 1


def test_mirrored_output_path_keeps_every_subfolder(tmp_path: Path) -> None:
    paths = resolve_external_job_paths(
        degraded_root=tmp_path / "degraded", processor="whis", hearing_profile_id="mild_loss",
        variant_id="s1/s2/s3/c",
    )

    wav = Path(paths["expected_output_wav_path"])
    assert wav == (tmp_path / "degraded" / "whis" / "mild_loss" / "s1" / "s2" / "s3" / "c.wav").resolve()
    assert Path(paths["expected_output_metadata_path"]) == wav.with_suffix(".json")
    assert paths["job_id"] == "clarity__s1/s2/s3/c__mild_loss__whis"


def test_empty_directory_plans_nothing(tmp_path: Path) -> None:
    summary = prepare_external_audio(_config(tmp_path))

    assert summary["total_jobs"] == 0
    assert _manifest(tmp_path) == []
    assert "patrón" in summary["message"]


# --- 5.2 per-file inspection and per-processor skips -------------------------------------------

def test_format_rules_skip_per_processor(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    _wav(corpus / "ok.wav")
    _wav(corpus / "mono" / "m.wav", channels=1)
    _wav(corpus / "hd.wav", fs=48000)
    _wav(corpus / "ext.wav", fmt="WAVEX")
    _wav(corpus / "flac.wav", fmt="FLAC")
    (corpus / "broken.wav").write_bytes(b"not audio")
    _wav(corpus / "quiet.wav", silent=True)

    summary = prepare_external_audio(_config(tmp_path, hearing=WHIS + RUNNER))

    skipped = _issues(tmp_path)
    assert skipped == {
        "clarity__mono/m__mild_loss__msbg": ["channels_unsupported:1"],
        "clarity__mono/m__mild_loss__whis": ["channels_unsupported:1"],
        "clarity__hd__mild_loss__msbg": ["sample_rate_unsupported:48000"],
        "clarity__ext__mild_loss__msbg": ["format_unsupported:WAVEX"],
        "clarity__flac__mild_loss__msbg": ["format_unsupported:FLAC"],
        "clarity__flac__mild_loss__whis": ["format_unsupported:FLAC"],
        "clarity__broken__mild_loss__msbg": ["input_unreadable"],
        "clarity__broken__mild_loss__whis": ["input_unreadable"],
        "clarity__quiet__mild_loss__msbg": ["calibration_undefined_silent_input"],
        "clarity__quiet__mild_loss__whis": ["calibration_undefined_silent_input"],
    }
    planned = sorted(job["job_id"] for job in _manifest(tmp_path))
    assert planned == [
        "clarity__ext__mild_loss__whis", "clarity__hd__mild_loss__whis",
        "clarity__ok__mild_loss__msbg", "clarity__ok__mild_loss__whis",
    ]
    assert summary["planned_jobs"] == 4 and summary["skipped_jobs"] == 10


def test_all_jobs_of_a_file_share_one_calibration(tmp_path: Path) -> None:
    _wav(tmp_path / "corpus" / "ok.wav")
    profiles = (tmp_path / "profiles.yaml")
    config_path = write_external_config(tmp_path, hearing_extra=WHIS + RUNNER)
    text = profiles.read_text(encoding="utf-8")
    profiles.write_text(text + text.split("profiles:\n", 1)[1].replace("mild_loss", "other_loss"), encoding="utf-8")

    prepare_external_audio(load_external_audio_config(config_path))

    jobs = _manifest(tmp_path)
    assert len(jobs) == 4
    assert len({json.dumps(job["calibration"], sort_keys=True) for job in jobs}) == 1
    assert jobs[0]["calibration"]["mode"] == "presentation_level"
    assert jobs[0]["calibration"]["presentation_level_db_spl"] == 65.0


def test_presentation_level_range_is_reproducible(tmp_path: Path) -> None:
    _wav(tmp_path / "corpus" / "ok.wav")
    hearing = "  calibration: {mode: presentation_level, presentation_level_range_db_spl: [55, 80]}\n" + RUNNER
    config = _config(tmp_path, hearing=hearing, source="  random_seed: 3\n")

    prepare_external_audio(config)
    first = _manifest(tmp_path)[0]["calibration"]
    prepare_external_audio(config)  # nothing ran, so the job is planned again with the same P and K
    second = _manifest(tmp_path)[0]["calibration"]

    assert 55 <= first["presentation_level_db_spl"] <= 80
    assert first == second
    assert first["random_seed"] == 3


FIXED_SCALE = "  calibration: {mode: fixed_scale, digital_rms1_spl_db: 96.5}\n"


def test_fixed_scale_keeps_level_differences_between_files(tmp_path: Path) -> None:
    _wav(tmp_path / "corpus" / "loud.wav", gain=0.1)
    _wav(tmp_path / "corpus" / "soft.wav", gain=0.01)  # same noise seed (same name length), 20 dB lower

    prepare_external_audio(_config(tmp_path, hearing=FIXED_SCALE + RUNNER))

    calibrations = {job["variant_id"]: job["calibration"] for job in _manifest(tmp_path)}
    assert {cal["effective_scale_db_spl"] for cal in calibrations.values()} == {96.5}
    for channel in ("left", "right"):
        difference = (calibrations["loud"]["channels"][channel]["leq_db_spl"]
                      - calibrations["soft"]["channels"][channel]["leq_db_spl"])
        assert difference == pytest.approx(20.0, abs=0.05)


def test_fixed_scale_plans_silent_file(tmp_path: Path) -> None:
    _wav(tmp_path / "corpus" / "quiet.wav", silent=True)

    summary = prepare_external_audio(_config(tmp_path, hearing=FIXED_SCALE + RUNNER))

    (job,) = _manifest(tmp_path)
    assert job["variant_id"] == "quiet"
    assert job["calibration"]["status"] == "ok"
    assert job["calibration"]["effective_scale_db_spl"] == 96.5
    assert summary["planned_jobs"] == 1 and summary["skipped_jobs"] == 0
    assert _issues(tmp_path) == {}


def test_presentation_level_still_skips_silent_file(tmp_path: Path) -> None:
    _wav(tmp_path / "corpus" / "quiet.wav", silent=True)

    summary = prepare_external_audio(_config(tmp_path))

    assert _issues(tmp_path) == {"clarity__quiet__mild_loss__msbg": ["calibration_undefined_silent_input"]}
    assert summary["planned_jobs"] == 0


def test_fixed_scale_processing_signature(tmp_path: Path) -> None:
    _wav(tmp_path / "corpus" / "a.wav")

    prepare_external_audio(_config(tmp_path, hearing=FIXED_SCALE + RUNNER))

    (job,) = _manifest(tmp_path)
    assert job["processing_signature"]["calibration"] == {
        "mode": "fixed_scale", "configured": {"digital_rms1_spl_db": 96.5}, "is_default": False,
    }


# --- 5.3 job contract ---------------------------------------------------------------------------

def test_external_job_line_contract(tmp_path: Path) -> None:
    source = _wav(tmp_path / "corpus" / "s1" / "utt.wav")

    prepare_external_audio(_config(tmp_path))

    (job,) = _manifest(tmp_path)
    assert job["input_source"] == "external_audio"
    assert job["output_type"] == "external_audio"
    assert job["input_render_metadata_path"] is None
    assert job["input_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert job["variant_id"] == "s1/utt" and job["scene_id"] == "s1"
    assert job["input_wav_path"] == source.resolve().as_posix()
    assert job["calibration"]["effective_scale_db_spl"] is not None
    assert job["processing_signature"] == {
        "processor": "msbg",
        "calibration": {"mode": "presentation_level", "configured": {"presentation_level_db_spl": 65.0}, "is_default": False},
        "random_seed": None,
        "outer_middle_ear": "free_field",
        "msbg": {"level_handling": "true_level"},
    }
    layout = resolve_external_layout(tmp_path / "out")
    assert job["expected_output_wav_path"] == (layout["degraded_root"] / "msbg" / "mild_loss" / "s1" / "utt.wav").as_posix()
    assert (layout["metadata_dir"] / "level_calibration.jsonl").is_file()
    assert (layout["metadata_dir"] / "external_index.jsonl").is_file()


# --- 5.4 submission, resume and blocked WHIS -----------------------------------------------------

def _fake_backend(calls: list[list[dict]]):
    """Stand-in for ``subprocess.run`` of the backend: writes a valid completed sidecar per job."""

    def run(command: list[str], check: bool):
        jobs = [json.loads(line) for line in Path(command[command.index("run-manifest") + 1]).read_text(
            encoding="utf-8").splitlines() if line.strip()]
        calls.append(jobs)
        for job in jobs:
            wav = Path(job["expected_output_wav_path"])
            wav.parent.mkdir(parents=True, exist_ok=True)
            wav.write_bytes(b"wav")
            Path(job["expected_output_metadata_path"]).write_text(json.dumps({
                "schema_version": "1.0",
                **{key: job[key] for key in ("job_id", "variant_id", "scene_id", "output_type", "hearing_profile_id",
                                             "input_wav_path", "input_render_metadata_path", "input_source",
                                             "input_sha256", "processing_signature", "calibration")},
                "status": "completed",
                "output_wav_path": job["expected_output_wav_path"],
                "processor": {"name": job["processor"]},
                "degradation_applied": {"left": {}, "right": {}},
            }), encoding="utf-8")
        return type("Completed", (), {"returncode": 0})()

    return run


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> list[list[dict]]:
    calls: list[list[dict]] = []
    monkeypatch.setattr("acoustic_orchestrator.pipeline.clarity_runner.subprocess.run", _fake_backend(calls))
    monkeypatch.setattr("acoustic_orchestrator.pipeline.clarity_runner.shutil.which", lambda name: f"/bin/{name}")
    return calls


def test_submit_then_rerun_reuses_everything(tmp_path: Path, backend: list[list[dict]]) -> None:
    _wav(tmp_path / "corpus" / "a.wav")
    _wav(tmp_path / "corpus" / "s1" / "s2" / "b.wav")
    config = _config(tmp_path)

    first = prepare_external_audio(config, submit=True)
    second = prepare_external_audio(config, submit=True)

    assert first["completed_jobs"] == 2 and first["submitted"]
    assert len(backend) == 1
    assert second["resumed_jobs"] == 2 and second["planned_jobs"] == 0 and not second["submitted"]
    assert (tmp_path / "out" / "degraded" / "msbg" / "mild_loss" / "s1" / "s2" / "b.wav").is_file()


def test_modified_file_is_planned_again(tmp_path: Path, backend: list[list[dict]]) -> None:
    _wav(tmp_path / "corpus" / "a.wav")
    changed = _wav(tmp_path / "corpus" / "b.wav")
    config = _config(tmp_path)
    prepare_external_audio(config, submit=True)

    _wav(changed, gain=0.2, seconds=0.06)
    summary = prepare_external_audio(config, submit=True)

    assert [job["variant_id"] for job in backend[1]] == ["b"]
    assert summary["resumed_jobs"] == 1 and summary["completed_jobs"] == 1


def test_force_rerun_disables_reuse(tmp_path: Path, backend: list[list[dict]]) -> None:
    _wav(tmp_path / "corpus" / "a.wav")
    prepare_external_audio(_config(tmp_path), submit=True)

    rerun = RUNNER.replace("use_uv: false", "use_uv: false, force_rerun: true")
    summary = prepare_external_audio(_config(tmp_path, hearing=CALIBRATION + rerun), submit=True)

    assert len(backend) == 2 and summary["completed_jobs"] == 1 and summary["resumed_jobs"] == 0


def test_switching_to_fixed_scale_reuses_nothing(tmp_path: Path, backend: list[list[dict]]) -> None:
    _wav(tmp_path / "corpus" / "a.wav")
    _wav(tmp_path / "corpus" / "b.wav")
    prepare_external_audio(_config(tmp_path), submit=True)

    summary = prepare_external_audio(_config(tmp_path, hearing=FIXED_SCALE + RUNNER), submit=True)

    assert len(backend) == 2 and sorted(job["variant_id"] for job in backend[1]) == ["a", "b"]
    assert summary["resumed_jobs"] == 0 and summary["completed_jobs"] == 2


def test_new_profile_only_submits_its_jobs(tmp_path: Path, backend: list[list[dict]]) -> None:
    _wav(tmp_path / "corpus" / "a.wav")
    config = _config(tmp_path)
    prepare_external_audio(config, submit=True)

    profiles = tmp_path / "profiles.yaml"
    text = profiles.read_text(encoding="utf-8")
    profiles.write_text(text + text.split("profiles:\n", 1)[1].replace("mild_loss", "other_loss"), encoding="utf-8")
    summary = prepare_external_audio(config, submit=True)

    assert [job["hearing_profile_id"] for job in backend[1]] == ["other_loss"]
    assert summary["resumed_jobs"] == 1 and summary["completed_jobs"] == 1


def test_missing_whis_environment_blocks_whis_and_runs_msbg(tmp_path: Path, backend: list[list[dict]]) -> None:
    _wav(tmp_path / "corpus" / "a.wav")
    (tmp_path / "whis" / "WHIS" / "WHISv302").mkdir(parents=True)  # GCFBv234 missing

    summary = prepare_external_audio(_config(tmp_path, hearing=WHIS + RUNNER), submit=True)

    assert [job["processor"] for job in backend[0]] == ["msbg"]
    assert summary["completed_jobs"] == 1 and summary["blocked_jobs"] == 1
    index = load_clarity_index(tmp_path / "out" / "metadata" / "external_index.jsonl")
    blocked = index["clarity__a__mild_loss__whis"]
    assert blocked["status"] == "blocked"
    assert "GCFBv234" in blocked["validation"]["issues"][0]


# --- 5.5 command line ---------------------------------------------------------------------------

def test_cli_rejects_invalid_config_with_nonzero_exit(tmp_path: Path) -> None:
    config_path = write_external_config(tmp_path, hearing_extra="  processors: [msbg]\n")

    result = CliRunner().invoke(app, ["degrade-directory", str(config_path), "--no-progress"])

    assert result.exit_code == 2
    assert "hearing_degradation.calibration es obligatorio" in result.output
    assert not (tmp_path / "out").exists()


def test_cli_plans_and_prints_summary(tmp_path: Path) -> None:
    _wav(tmp_path / "corpus" / "s1" / "a.wav")
    _wav(tmp_path / "corpus" / "mono.wav", channels=1)
    config_path = write_external_config(tmp_path, hearing_extra=CALIBRATION + RUNNER)

    result = CliRunner().invoke(app, ["degrade-directory", str(config_path), "--no-progress"])

    assert result.exit_code == 0, result.output
    assert "Audio externo: total=2 planificados=1 reutilizados=0 omitidos=1 bloqueados=0" in result.output
    assert "external_jobs.jsonl" in result.output
    assert [job["variant_id"] for job in _manifest(tmp_path)] == ["s1/a"]
