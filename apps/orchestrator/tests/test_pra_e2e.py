"""[pra][Linux] Example configuration and MATLAB-free end-to-end ``render-static`` (tasks 9.1, 9.2)."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from pra_support import require_pyroomacoustics, write_material_files, write_tone_wav

REPOSITORY = Path(__file__).resolve().parents[3]
EXAMPLE = REPOSITORY / "configs" / "experiments" / "circular_array_pyroomacoustics.yml"


def example_copy(root: Path) -> Path:
    """The example YAML unchanged, in a workspace mirroring the repository layout with fixture assets."""
    config = root / "configs" / "experiments" / EXAMPLE.name
    config.parent.mkdir(parents=True)
    shutil.copy(EXAMPLE, config)
    (root / "configs" / "hearing").mkdir(parents=True)
    shutil.copy(REPOSITORY / "configs" / "hearing" / "example_profile.yaml", root / "configs" / "hearing")
    speech = root / "assets" / "events" / "train" / "speech"
    write_tone_wav(speech / "speech_00.wav", seconds=0.4, sample_rate_hz=16000, frequency_hz=350.0)
    write_tone_wav(speech / "speech_01.wav", seconds=0.3, sample_rate_hz=44100, frequency_hz=520.0, channels=2)
    write_material_files(root / "assets" / "materials")
    return config


def test_example_configuration_validates(tmp_path: Path) -> None:
    require_pyroomacoustics()
    from acoustic_orchestrator.config.loader import load_config
    from acoustic_orchestrator.config.validator import validate_config

    config = load_config(example_copy(tmp_path))
    validate_config(config)
    assert config.render.backend == "pyroomacoustics" and config.raven is None
    assert config.receiver_outputs.circular_array.num_microphones == 3
    assert config.receiver_outputs.circular_array.radius_m == 0.05
    assert config.background_noise.enabled and config.background_noise.strategies[0].type == "colored"
    assert [shape.type for shape in config.room_sampling.geometry.shape_mix] == ["shoebox"]
    assert "raven:" not in EXAMPLE.read_text(encoding="utf-8")


def test_example_is_tracked_not_ignored() -> None:
    if shutil.which("git") is None or not (REPOSITORY / ".git").exists():
        pytest.skip("git checkout required")
    ignored = subprocess.run(["git", "check-ignore", "-q", EXAMPLE.as_posix()], cwd=REPOSITORY)
    assert ignored.returncode == 1


def _cli() -> list[str]:
    # The package ``__main__`` runs the CLI on every platform; ``acoustic_orchestrator.cli`` has no
    # main guard, and the console-script launcher is an ``.exe`` that Smart App Control may block.
    return [sys.executable, "-m", "acoustic_orchestrator"]


def test_render_static_end_to_end_without_matlab(tmp_path: Path) -> None:
    require_pyroomacoustics()
    from acoustic_orchestrator.config.loader import load_config
    from acoustic_orchestrator.pipeline.output_index import load_variant_index
    from acoustic_orchestrator.pipeline.output_paths import resolve_artifact_layout
    from acoustic_orchestrator.pipeline.render_attempt import inspect_completion, read_json_object

    config_path = example_copy(tmp_path)
    path_dirs = [Path(sys.executable).parent.as_posix(), "/usr/bin", "/bin"]
    environment = {**os.environ, "PATH": os.pathsep.join(path_dirs)}
    environment.pop("VIRTUAL_ENV", None)
    assert shutil.which("matlab", path=environment["PATH"]) is None
    command = [*_cli(), "render-static", config_path.as_posix(), "--no-progress"]
    first = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=1800)
    assert first.returncode == 0, first.stdout + first.stderr

    layout = resolve_artifact_layout(load_config(config_path).outputs, "circular_array_pyroomacoustics")
    [record] = load_variant_index(layout["render_index_path"]).values()
    assert record["status"] == "completed" and record["validation"]["ok"] is True
    outcome = read_json_object(Path(record["attempt_outcome_path"]).with_name("outcome.json"))
    assert inspect_completion(outcome) == {"status": "valid", "issues": []}
    import soundfile

    info = soundfile.info(record["rendered_wav_path"])
    assert (info.channels, info.samplerate, info.subtype, info.frames) == (3, 44100, "PCM_16", 88200)
    sidecar = read_json_object(Path(record["render_metadata_path"]))
    assert sidecar["summary"]["render_backend"] == "Pyroomacoustics"
    assert sidecar["backend"]["name"] == "pyroomacoustics" and sidecar["backend"]["simulation"]["method"] == "ism"
    assert sidecar["summary"]["room"]["reverberation"]["status"] == "estimated"
    assert sidecar["summary"]["background_noise"]["applied"] is True
    attempts = sorted(p.parent.name for p in layout["render_attempts_dir"].glob("*/outcome.json"))

    second = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=600)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "invocaciones=0" in second.stdout
    assert sorted(p.parent.name for p in layout["render_attempts_dir"].glob("*/outcome.json")) == attempts
    (tmp_path / "e2e_run_root.txt").write_text(layout["run_root"].as_posix(), encoding="utf-8")


def test_render_static_applies_per_event_gain_ranges(tmp_path: Path) -> None:
    """openspec per-event-gain-db: per-type gains reach the Pyroomacoustics sidecar unchanged."""
    require_pyroomacoustics()
    import json

    from acoustic_orchestrator.config.loader import load_config
    from acoustic_orchestrator.pipeline.output_index import load_variant_index
    from acoustic_orchestrator.pipeline.output_paths import resolve_artifact_layout
    from acoustic_orchestrator.pipeline.render_attempt import read_json_object

    config_path = example_copy(tmp_path)
    text = config_path.read_text(encoding="utf-8")
    speech_block = (
        "    - event_type: speech\n      role: base\n      min_count: 2\n      max_count: 2\n"
        "      probability: 1.0\n      audio_dir: ../../assets/events/train/speech/\n"
        "      spatial_policy: {type: random_valid}\n"
    )
    assert text.count(speech_block) == 1 and text.count("  gain_db: {min: -6.0, max: 0.0}\n") == 1
    text = text.replace("  gain_db: {min: -6.0, max: 0.0}\n", "  gain_db: {min: -1.5, max: -1.5}\n")
    text = text.replace(speech_block, speech_block.replace("min_count: 2\n      max_count: 2", "min_count: 1\n      max_count: 1")
                        + "    - event_type: kettle\n      role: base\n      min_count: 1\n      max_count: 1\n"
                          "      probability: 1.0\n      audio_dir: ../../assets/events/train/kettle/\n"
                          "      gain_db: {min: -7.0, max: -7.0}\n      spatial_policy: {type: random_valid}\n")
    config_path.write_text(text, encoding="utf-8")
    write_tone_wav(tmp_path / "assets" / "events" / "train" / "kettle" / "kettle_00.wav", seconds=0.4,
                   sample_rate_hz=44100, frequency_hz=900.0)

    path_dirs = [Path(sys.executable).parent.as_posix(), "/usr/bin", "/bin"]
    environment = {**os.environ, "PATH": os.pathsep.join(path_dirs)}
    environment.pop("VIRTUAL_ENV", None)
    command = [*_cli(), "render-static", config_path.as_posix(), "--no-progress"]
    result = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=1800)
    assert result.returncode == 0, result.stdout + result.stderr

    layout = resolve_artifact_layout(load_config(config_path).outputs, "circular_array_pyroomacoustics")
    [record] = load_variant_index(layout["render_index_path"]).values()
    assert record["status"] == "completed" and record["validation"]["ok"] is True
    [scene_path] = layout["scene_manifest_dir"].glob("*.json")
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    assert {s["event_type"]: s["gain_db"] for s in scene["sources"]} == {"speech": -1.5, "kettle": -7.0}
    sidecar = read_json_object(Path(record["render_metadata_path"]))
    assert {s["source_id"]: s["gain_db"] for s in sidecar["summary"]["sources"]} == {
        s["source_id"]: s["gain_db"] for s in scene["sources"]}
