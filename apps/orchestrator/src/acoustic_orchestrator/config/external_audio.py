"""Configuration of ``degrade-directory``: hearing loss applied to audio that no render produced.

The file has two sections: ``external_audio`` (where the audio is and where the outputs go)
and ``hearing_degradation`` (the processing block shared with render degradation, without
the render-only fields ``enabled``, ``input_targets`` and ``output_dir``).
"""

from pathlib import Path

import yaml
from pydantic import ValidationError

from .models import ExternalAudioDegradationConfig
from .validator import _validate_clarity_runner, _validate_hearing_processors, load_hearing_profile_catalog


def load_external_audio_config(config_path: str | Path) -> ExternalAudioDegradationConfig:
    """Load and validate the configuration, resolving relative paths against its directory."""
    config_path = Path(config_path).resolve()
    with config_path.open("r", encoding="utf-8") as file:
        raw_config = yaml.safe_load(file)
    try:
        config = ExternalAudioDegradationConfig.model_validate(raw_config)
    except ValidationError as exc:
        raise ValueError(_format_validation_error(exc)) from exc
    _resolve_relative_paths(config, config_path.parent)
    validate_external_audio_config(config)
    return config


def validate_external_audio_config(config: ExternalAudioDegradationConfig) -> None:
    errors: list[str] = []
    source = config.external_audio
    hearing = config.hearing_degradation

    if not source.input_dir.is_dir():
        errors.append(f"external_audio.input_dir debe ser un directorio existente: {source.input_dir.as_posix()}")
    if _is_same_or_inside(source.output_dir, source.input_dir):
        errors.append(
            "external_audio.output_dir no puede ser external_audio.input_dir ni estar dentro de él: "
            "las salidas se descubrirían como entradas"
        )
    if source.pattern.strip() == "" or "/" in source.pattern or "\\" in source.pattern:
        errors.append(
            "external_audio.pattern debe ser un glob sobre el nombre de archivo, sin separadores de ruta; "
            "la recursión se controla con external_audio.recursive"
        )

    calibration = hearing.calibration
    if calibration is None:
        errors.append(
            "hearing_degradation.calibration es obligatorio con mode: presentation_level en degrade-directory: "
            "el nivel digital de un audio externo no tiene relación conocida con dB SPL"
        )
    elif calibration.mode != "presentation_level":
        errors.append(
            "hearing_degradation.calibration.mode debe ser presentation_level en degrade-directory "
            f"(recibido: {calibration.mode})"
        )
    elif calibration.presentation_level_range_db_spl is not None and source.random_seed is None:
        errors.append("external_audio.random_seed es obligatorio con presentation_level_range_db_spl")

    _validate_hearing_processors(errors, hearing)
    _validate_clarity_runner(errors, hearing.runner)

    profiles_path = hearing.hearing_profiles_path
    if not profiles_path.is_file():
        errors.append(f"hearing_degradation.hearing_profiles_path no existe: {profiles_path.as_posix()}")
    else:
        try:
            load_hearing_profile_catalog(profiles_path, processors=tuple(hearing.processors))
        except ValueError as exc:
            errors.extend(
                f"hearing_degradation.hearing_profiles_path {issue}" for issue in str(exc).splitlines() if issue.strip()
            )

    if errors:
        raise ValueError("\n".join(errors))


def _resolve_relative_paths(config: ExternalAudioDegradationConfig, base_dir: Path) -> None:
    source = config.external_audio
    hearing = config.hearing_degradation
    source.input_dir = _resolve(source.input_dir, base_dir)
    source.output_dir = _resolve(source.output_dir, base_dir)
    hearing.hearing_profiles_path = _resolve(hearing.hearing_profiles_path, base_dir)
    if hearing.runner.backend_project_path is not None:
        hearing.runner.backend_project_path = _resolve(hearing.runner.backend_project_path, base_dir)
    if hearing.whis is not None:
        hearing.whis.install_root = _resolve(hearing.whis.install_root, base_dir)


def _resolve(path: Path, base_dir: Path) -> Path:
    return (path if path.is_absolute() else base_dir / path).resolve()


def _is_same_or_inside(path: Path, directory: Path) -> bool:
    candidate = Path(str(path).casefold())
    parent = Path(str(directory).casefold())
    return candidate == parent or parent in candidate.parents


def _format_validation_error(exc: ValidationError) -> str:
    """One line per error, naming the dotted field: extra keys read as not applicable."""
    lines = []
    for error in exc.errors():
        field = ".".join(str(part) for part in error["loc"])
        if error["type"] == "extra_forbidden":
            lines.append(f"{field} no aplica en degrade-directory")
        else:
            lines.append(f"{field}: {error['msg']}")
    return "\n".join(lines)
