from pathlib import Path

import pytest
import yaml

from acoustic_orchestrator.config.external_audio import load_external_audio_config

PROFILES = """profiles:
  - hearing_profile_id: mild_loss
    ears:
      left:
        loss_db_by_band: {250: 10, 500: 12, 1000: 15, 2000: 18, 4000: 21, 8000: 24}
        compression_health: 0.5
      right:
        loss_db_by_band: {250: 12, 500: 14, 1000: 17, 2000: 20, 4000: 23, 8000: 26}
        compression_health: 0.5
"""

CALIBRATION = "  calibration: {mode: presentation_level, presentation_level_db_spl: 65}\n"


def write_external_config(
    tmp_path: Path,
    *,
    source_extra: str = "",
    hearing_extra: str = CALIBRATION,
    output_dir: str = "out",
) -> Path:
    (tmp_path / "corpus").mkdir(exist_ok=True)
    (tmp_path / "profiles.yaml").write_text(PROFILES, encoding="utf-8")
    config_path = tmp_path / "external.yml"
    config_path.write_text(
        "external_audio:\n"
        "  input_dir: corpus\n"
        f"  output_dir: {output_dir}\n"
        f"{source_extra}"
        "hearing_degradation:\n"
        "  hearing_profiles_path: profiles.yaml\n"
        f"{hearing_extra}",
        encoding="utf-8",
    )
    return config_path


def _error(tmp_path: Path, **kwargs) -> str:
    with pytest.raises(ValueError) as exc_info:
        load_external_audio_config(write_external_config(tmp_path, **kwargs))
    return str(exc_info.value)


def test_valid_config_resolves_relative_paths_and_defaults(tmp_path: Path) -> None:
    config = load_external_audio_config(write_external_config(tmp_path))

    source = config.external_audio
    assert source.input_dir == (tmp_path / "corpus").resolve()
    assert source.output_dir == (tmp_path / "out").resolve()
    assert source.recursive is True
    assert source.pattern == "*.wav"
    assert source.random_seed is None
    assert config.hearing_degradation.hearing_profiles_path == (tmp_path / "profiles.yaml").resolve()
    assert config.hearing_degradation.processors == ["msbg"]


def test_whis_paths_are_resolved_against_the_config_directory(tmp_path: Path) -> None:
    hearing = CALIBRATION + "  processors: [msbg, whis]\n  outer_middle_ear: itu\n  whis: {install_root: whis}\n"
    config = load_external_audio_config(write_external_config(tmp_path, hearing_extra=hearing))

    assert config.hearing_degradation.whis is not None
    assert config.hearing_degradation.whis.install_root == (tmp_path / "whis").resolve()


@pytest.mark.parametrize("field", ["input_targets: [binaural_hrtf]", "enabled: true", "output_dir: x"])
def test_render_only_fields_are_rejected(tmp_path: Path, field: str) -> None:
    message = _error(tmp_path, hearing_extra=CALIBRATION + f"  {field}\n")

    assert f"hearing_degradation.{field.split(':')[0]} no aplica" in message


def test_missing_input_dir_is_rejected_without_writing(tmp_path: Path) -> None:
    config_path = write_external_config(tmp_path)
    (tmp_path / "corpus").rmdir()

    with pytest.raises(ValueError, match="external_audio.input_dir"):
        load_external_audio_config(config_path)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("output_dir", ["corpus", "corpus/degradado", "CORPUS/degradado"])
def test_output_dir_inside_input_dir_is_rejected(tmp_path: Path, output_dir: str) -> None:
    assert "external_audio.output_dir" in _error(tmp_path, output_dir=output_dir)


@pytest.mark.parametrize("pattern", ["'**/*.wav'", "'sub/*.wav'", "'sub\\*.wav'", "''"])
def test_pattern_with_path_is_rejected(tmp_path: Path, pattern: str) -> None:
    assert "external_audio.pattern" in _error(tmp_path, source_extra=f"  pattern: {pattern}\n")


def test_missing_calibration_is_rejected(tmp_path: Path) -> None:
    message = _error(tmp_path, hearing_extra="  processors: [msbg]\n")

    assert "hearing_degradation.calibration es obligatorio" in message
    assert "mode: presentation_level" in message
    assert "mode: fixed_scale" in message


def test_fixed_scale_is_accepted(tmp_path: Path) -> None:
    config = load_external_audio_config(
        write_external_config(tmp_path, hearing_extra="  calibration: {mode: fixed_scale, digital_rms1_spl_db: 96.5}\n")
    )

    calibration = config.hearing_degradation.calibration
    assert calibration is not None
    assert calibration.mode == "fixed_scale"
    assert calibration.digital_rms1_spl_db == 96.5


def test_fixed_scale_requires_digital_rms1_spl_db(tmp_path: Path) -> None:
    message = _error(tmp_path, hearing_extra="  calibration: {mode: fixed_scale}\n")

    assert "hearing_degradation.calibration.digital_rms1_spl_db" in message


def test_fixed_scale_rejects_presentation_level_fields(tmp_path: Path) -> None:
    hearing = "  calibration: {mode: fixed_scale, digital_rms1_spl_db: 96.5, presentation_level_db_spl: 65}\n"

    assert "hearing_degradation.calibration.presentation_level_db_spl no aplica" in _error(
        tmp_path, hearing_extra=hearing
    )


def test_level_range_requires_random_seed(tmp_path: Path) -> None:
    hearing = "  calibration: {mode: presentation_level, presentation_level_range_db_spl: [55, 75]}\n"

    assert "external_audio.random_seed" in _error(tmp_path, hearing_extra=hearing)
    config = load_external_audio_config(
        write_external_config(tmp_path, hearing_extra=hearing, source_extra="  random_seed: 7\n")
    )
    assert config.external_audio.random_seed == 7


def test_whis_requires_outer_middle_ear(tmp_path: Path) -> None:
    hearing = CALIBRATION + "  processors: [msbg, whis]\n  whis: {install_root: whis}\n"

    assert "hearing_degradation.outer_middle_ear es obligatorio" in _error(tmp_path, hearing_extra=hearing)


def test_invalid_profile_catalog_is_rejected(tmp_path: Path) -> None:
    config_path = write_external_config(tmp_path)
    (tmp_path / "profiles.yaml").write_text("profiles: []\n", encoding="utf-8")

    with pytest.raises(ValueError, match="hearing_degradation.hearing_profiles_path"):
        load_external_audio_config(config_path)


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "example_config_external_audio.yml"


def test_example_config_loads_and_validates_with_fixture_paths(tmp_path: Path) -> None:
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    (tmp_path / "corpus").mkdir()
    raw["external_audio"].update(input_dir=(tmp_path / "corpus").as_posix(), output_dir=(tmp_path / "out").as_posix())
    hearing = raw["hearing_degradation"]
    hearing["hearing_profiles_path"] = (EXAMPLE.parent / hearing["hearing_profiles_path"]).resolve().as_posix()
    hearing["runner"]["backend_project_path"] = (EXAMPLE.parent / hearing["runner"]["backend_project_path"]).resolve().as_posix()
    config_path = tmp_path / "example.yml"
    config_path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    config = load_external_audio_config(config_path)

    assert config.hearing_degradation.processors == ["msbg", "whis"]
    assert config.external_audio.recursive is True
    assert config.external_audio.pattern == "*.wav"


def test_readme_documents_the_example_config_verbatim() -> None:
    readme = (EXAMPLE.parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("## degrade-directory: external audio", 1)[1].split("\n## ", 1)[0]
    documented = section.split("```yaml\n", 1)[1].split("```", 1)[0]

    assert documented == EXAMPLE.read_text(encoding="utf-8")
    assert "(#degrade-directory-external-audio)" in readme
