"""Per-event-type gain ranges (openspec change per-event-gain-db)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from acoustic_orchestrator.config.loader import load_config
from acoustic_orchestrator.config.models import GainRangeConfig
from acoustic_orchestrator.config.validator import validate_config
from acoustic_orchestrator.pipeline.render_pipeline import generate_static_manifests
from acoustic_orchestrator.pipeline.output_paths import resolve_artifact_layout
from acoustic_orchestrator.pipeline.static_plan import (
    StaticPlanConflict,
    apply_static_plan,
    inspect_static_plan,
    normalized_static_config,
    static_writer_lock,
)
from test_generate_manifests import _build_workspace, _write_config
from test_validator import _write_config as _write_validator_config

CLAPPING_AUDIO_LINE = "      audio_dir: ./assets/events/clapping\n"


def _with_clapping_gain(config_path: Path, gain_yaml: str) -> Path:
    text = config_path.read_text(encoding="utf-8")
    assert text.count(CLAPPING_AUDIO_LINE) == 1
    config_path.write_text(
        text.replace(CLAPPING_AUDIO_LINE, CLAPPING_AUDIO_LINE + f"      gain_db: {gain_yaml}\n"), encoding="utf-8"
    )
    return config_path


def _always_clapping_config(workspace: Path, run_name: str, num_simulations: int) -> Path:
    return _write_config(
        workspace,
        run_name,
        num_simulations=num_simulations,
        min_sources=2,
        max_sources=2,
        speech_min_count=1,
        speech_max_count=1,
        clapping_min_count=1,
        clapping_max_count=1,
        clapping_probability=1.0,
    )


def _manifests(config_path: Path) -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in generate_static_manifests(config_path)]


def _gains(manifests: list[dict], event_type: str) -> list[float]:
    return [s["gain_db"] for m in manifests for s in m["sources"] if s["event_type"] == event_type]


# --- configuration and validation --------------------------------------------------


def test_source_type_accepts_its_own_gain_range(tmp_path: Path) -> None:
    workspace = _build_workspace(tmp_path)
    config = load_config(_with_clapping_gain(_always_clapping_config(workspace, "own", 1), "{min: -9.0, max: -5.0}"))
    clapping = next(t for t in config.source_sampling.source_types if t.event_type == "clapping")
    assert clapping.gain_db == GainRangeConfig(min=-9.0, max=-5.0)
    assert config.source_sampling.gain_db == GainRangeConfig(min=-3.0, max=1.0)
    speech = next(t for t in config.source_sampling.source_types if t.event_type == "speech")
    assert speech.gain_db is None


def test_unknown_key_inside_per_type_range_is_rejected(tmp_path: Path) -> None:
    workspace = _build_workspace(tmp_path)
    path = _with_clapping_gain(_always_clapping_config(workspace, "extra", 1), "{min: -6.0, max: 0.0, mean: -3.0}")
    with pytest.raises(ValidationError, match="mean"):
        load_config(path)


@pytest.mark.parametrize(
    ("gain", "message"),
    [
        (GainRangeConfig(min=-4.0, max=-8.0), r"source_sampling\.source_types\[0\]\.gain_db \(speech\)\.min no puede ser mayor"),
        (GainRangeConfig(min=-4.0, max=float("inf")), r"source_sampling\.source_types\[0\]\.gain_db \(speech\) debe tener min y max finitos"),
        (GainRangeConfig(min=float("nan"), max=0.0), r"source_sampling\.source_types\[0\]\.gain_db \(speech\) debe tener min y max finitos"),
    ],
)
def test_invalid_per_type_range_is_rejected_before_planning(tmp_path: Path, gain: GainRangeConfig, message: str) -> None:
    config = load_config(_write_validator_config(tmp_path))
    config.source_sampling.source_types[0].gain_db = gain
    with pytest.raises(ValueError, match=message):
        validate_config(config)


def test_kettle_inverted_range_names_index_and_event_type(tmp_path: Path) -> None:
    config = load_config(_write_validator_config(tmp_path))
    source_type = config.source_sampling.source_types[0]
    source_type.event_type = "kettle"
    source_type.gain_db = GainRangeConfig(min=-4.0, max=-8.0)
    with pytest.raises(ValueError, match=r"source_types\[0\]\.gain_db \(kettle\)"):
        validate_config(config)


def test_degenerate_fixed_per_type_range_is_valid(tmp_path: Path) -> None:
    config = load_config(_write_validator_config(tmp_path))
    config.source_sampling.source_types[0].gain_db = GainRangeConfig(min=-6.0, max=-6.0)
    validate_config(config)


def test_existing_configuration_without_per_type_ranges_still_validates(tmp_path: Path) -> None:
    config = load_config(_write_validator_config(tmp_path))
    assert all(t.gain_db is None for t in config.source_sampling.source_types)
    validate_config(config)


# --- sampling ----------------------------------------------------------------------


def test_mixed_configuration_draws_each_type_from_its_range(tmp_path: Path) -> None:
    workspace = _build_workspace(tmp_path)
    path = _with_clapping_gain(_always_clapping_config(workspace, "mixed", 50), "{min: 2.0, max: 6.0}")
    manifests = _manifests(path)
    speech, clapping = _gains(manifests, "speech"), _gains(manifests, "clapping")
    assert len(speech) == 50 and len(clapping) == 50
    assert all(-3.0 <= g <= 1.0 for g in speech)  # global range of the fixture
    assert all(2.0 <= g <= 6.0 for g in clapping)


def test_degenerate_range_gives_exact_gain(tmp_path: Path) -> None:
    workspace = _build_workspace(tmp_path)
    path = _with_clapping_gain(_always_clapping_config(workspace, "fixed", 5), "{min: -6.0, max: -6.0}")
    assert _gains(_manifests(path), "clapping") == [-6.0] * 5


def _comparable(manifests: list[dict], workspace: Path) -> list[str]:
    return [json.dumps(m, sort_keys=True).replace(workspace.as_posix(), "<ws>") for m in manifests]


def test_override_equal_to_global_range_keeps_manifests_identical(tmp_path: Path) -> None:
    # Same bounds through the per-type path must consume the RNG exactly like the global path.
    base_ws = _build_workspace(tmp_path / "base")
    over_ws = _build_workspace(tmp_path / "over")
    base = _manifests(_always_clapping_config(base_ws, "same", 8))
    over = _manifests(_with_clapping_gain(_always_clapping_config(over_ws, "same", 8), "{min: -3.0, max: 1.0}"))
    assert _comparable(base, base_ws) == _comparable(over, over_ws)


def test_override_changes_only_that_type_gains(tmp_path: Path) -> None:
    base_ws = _build_workspace(tmp_path / "base")
    over_ws = _build_workspace(tmp_path / "over")
    base = [json.loads(m) for m in _comparable(_manifests(_always_clapping_config(base_ws, "only", 8)), base_ws)]
    over = [json.loads(m) for m in _comparable(
        _manifests(_with_clapping_gain(_always_clapping_config(over_ws, "only", 8), "{min: 2.0, max: 6.0}")), over_ws)]
    for before, after in zip(base, over, strict=True):
        assert before["room"] == after["room"]
        assert before["receiver"] == after["receiver"]
        for s_before, s_after in zip(before["sources"], after["sources"], strict=True):
            assert s_before["event_type"] == s_after["event_type"]
            for field in ("position_m", "audio_relpath", "start_time_s", "orientation_deg"):
                assert s_before[field] == s_after[field]
            if s_before["event_type"] == "speech":
                assert s_before["gain_db"] == s_after["gain_db"]
            else:
                assert 2.0 <= s_after["gain_db"] <= 6.0


# --- plan identity -----------------------------------------------------------------


def _plan_fixture(tmp_path: Path, gain_yaml: str | None):
    workspace = _build_workspace(tmp_path)
    path = _write_config(workspace, "preflight", num_simulations=2, resume_if_possible=True, overwrite_existing=False)
    if gain_yaml is not None:
        _with_clapping_gain(path, gain_yaml)
    config = load_config(path)
    return config, resolve_artifact_layout(config.outputs, config.experiment.experiment_id)


def test_normalized_config_omits_absent_per_type_ranges(tmp_path: Path) -> None:
    config, _ = _plan_fixture(tmp_path, None)
    normalized = normalized_static_config(config)
    assert all("gain_db" not in t for t in normalized["source_sampling"]["source_types"])
    assert normalized["source_sampling"]["gain_db"] == {"min": -3.0, "max": 1.0}


def test_normalized_config_keeps_present_per_type_range(tmp_path: Path) -> None:
    config, _ = _plan_fixture(tmp_path, "{min: -9.0, max: -5.0}")
    by_type = {t["event_type"]: t for t in normalized_static_config(config)["source_sampling"]["source_types"]}
    assert by_type["clapping"]["gain_db"] == {"min": -9.0, "max": -5.0}
    assert "gain_db" not in by_type["speech"]


@pytest.mark.parametrize("edit", ["changed", "added", "removed"])
def test_editing_per_type_range_makes_plan_incompatible(tmp_path: Path, edit: str) -> None:
    initial = None if edit == "added" else "{min: -9.0, max: -5.0}"
    config, layout = _plan_fixture(tmp_path, initial)
    plan = inspect_static_plan(config, layout)
    with static_writer_lock(layout) as lock:
        apply_static_plan(plan, lock=lock)
    changed = config.model_copy(deep=True)
    clapping = next(t for t in changed.source_sampling.source_types if t.event_type == "clapping")
    clapping.gain_db = {"changed": GainRangeConfig(min=-12.0, max=-8.0),
                        "added": GainRangeConfig(min=-12.0, max=-8.0),
                        "removed": None}[edit]
    with pytest.raises(StaticPlanConflict, match="contract changed"):
        inspect_static_plan(changed, layout)
