from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import pytest
from render_fixtures import write_variant_fixture

from acoustic_orchestrator.config.loader import load_config
from acoustic_orchestrator.pipeline.matlab_runner import RenderVariantPaths, build_render_variant_paths
from acoustic_orchestrator.pipeline.output_index import build_planned_variant_record
from acoustic_orchestrator.pipeline.output_index import build_clarity_record
from acoustic_orchestrator.pipeline.output_index import ClarityJobManifestRecord
from acoustic_orchestrator.pipeline.output_index import inspect_variant
from acoustic_orchestrator.pipeline.output_index import inspect_clarity_record
from acoustic_orchestrator.pipeline.output_index import load_clarity_index
from acoustic_orchestrator.pipeline.output_index import load_variant_index
from acoustic_orchestrator.pipeline.output_index import should_resume_clarity_job
from acoustic_orchestrator.pipeline.output_index import should_resume_variant
from acoustic_orchestrator.pipeline.output_index import summarize_clarity_index
from acoustic_orchestrator.pipeline.output_index import summarize_variant_index
from acoustic_orchestrator.pipeline.output_index import upsert_clarity_record
from acoustic_orchestrator.pipeline.output_index import upsert_variant
from acoustic_orchestrator.pipeline.output_index import write_clarity_job_manifest
from acoustic_orchestrator.pipeline.output_index import VariantRecord
from acoustic_orchestrator.pipeline.output_paths import resolve_artifact_layout


def test_build_render_variant_paths_returns_deterministic_identity(tmp_path: Path) -> None:
    config_path = _write_config(tmp_path)
    config = load_config(config_path)
    hrtf = {"hrtf_id": "binaural_hrtf", "hrtf_path": str(tmp_path / "catalog.daff")}
    scene_manifest = {
        "project_name": "sim_test",
        "scene_id": "scene_static_0001",
        "receiver": {"hrtfs": [hrtf]},
    }

    variant_paths = build_render_variant_paths(
        scene_manifest=scene_manifest,
        hrtf=hrtf,
        runtime_manifest_dir=resolve_artifact_layout(config.outputs, config.experiment.experiment_id)["runtime_manifest_dir"],
        outputs=config.outputs,
        receiver_output=config.receiver_outputs.binaural_hrtf,
    )

    assert variant_paths["variant_id"] == "scene_static_0001__binaural_hrtf"
    assert Path(variant_paths["runtime_manifest_path"]).parts[-4:] == (
        "manifests",
        "runtime",
        "render",
        "scene_static_0001__binaural_hrtf.json",
    )
    assert Path(variant_paths["rendered_wav_path"]).parts[-2:] == ("binaural_hrtf", "scene_static_0001__binaural_hrtf.wav")
    assert Path(variant_paths["render_metadata_path"]).parts[-2:] == (
        "binaural_hrtf",
        "scene_static_0001__binaural_hrtf__render.json",
    )
    assert variant_paths["scene_id"] == "scene_static_0001"
    assert variant_paths["output_type"] == "binaural_hrtf"
    assert variant_paths["output_subdir"] == "binaural_hrtf"
    assert Path(variant_paths["receiver_ir_path"]).name == "catalog.daff"


def test_inspect_variant_returns_normalized_record_payload(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)
    write_variant_fixture(variant_paths)

    record = inspect_variant(variant_paths, metadata_required=False, attempted=True, resumed=True)

    assert record == {
        "variant_id": "scene_static_0001__binaural_hrtf",
        "scene_id": "scene_static_0001",
        "output_type": "binaural_hrtf",
        "status": "completed",
        "resumed": True,
        "attempted": True,
        "metadata_required": False,
        "runtime_manifest_path": variant_paths["runtime_manifest_path"],
        "rendered_wav_path": variant_paths["rendered_wav_path"],
        "render_metadata_path": variant_paths["render_metadata_path"],
        "receiver_ir_path": variant_paths["receiver_ir_path"],
        "observed_outputs": {
            "runtime_manifest": True,
            "rendered_wav": True,
            "render_metadata": False,
        },
        "metadata_snapshot": None,
        "render_validity": "valid",
        "validation": {"ok": True, "issues": []},
        "updated_at": record["updated_at"],
    }
    assert record["updated_at"]


def test_build_planned_variant_record_preserves_expected_paths(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)

    record = build_planned_variant_record(variant_paths, metadata_required=True)

    assert record["status"] == "planned"
    assert record["attempted"] is False
    assert record["resumed"] is False
    assert record["metadata_required"] is True
    assert record["observed_outputs"] == {
        "runtime_manifest": False,
        "rendered_wav": False,
        "render_metadata": False,
    }
    assert record["validation"] == {"ok": True, "issues": []}
    assert record["metadata_snapshot"] is None


def test_upsert_variant_rewrites_current_record_per_variant(tmp_path: Path) -> None:
    index_path = tmp_path / "output_index.jsonl"
    records: dict[str, VariantRecord] = {}
    variant_paths = _variant_paths(tmp_path)

    first_record = inspect_variant(variant_paths, metadata_required=False, attempted=False)
    second_record = inspect_variant(variant_paths, metadata_required=False, attempted=True)

    upsert_variant(index_path, records, first_record)
    upsert_variant(index_path, records, second_record)

    lines = index_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["variant_id"] == variant_paths["variant_id"]
    assert load_variant_index(index_path)[variant_paths["variant_id"]]["attempted"] is True


def test_upsert_variants_writes_index_once_preserving_existing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import acoustic_orchestrator.pipeline.output_index as output_index

    index_path = tmp_path / "output_index.jsonl"
    base = build_planned_variant_record(_variant_paths(tmp_path), metadata_required=False)
    existing = {**base, "variant_id": "scene_b__hrtf", "status": "completed"}
    records: dict[str, VariantRecord] = {}
    upsert_variant(index_path, records, existing)
    planned = [{**base, "variant_id": f"scene_{name}__hrtf"} for name in ("c", "a")]

    replacements: list[Path] = []
    original_replace = output_index._replace_index
    monkeypatch.setattr(output_index, "_replace_index",
                        lambda temp, target: (replacements.append(target), original_replace(temp, target)))
    output_index.upsert_variants(index_path, records, planned)
    output_index.upsert_variants(index_path, records, [])

    assert replacements == [index_path]
    lines = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines()]
    assert [line["variant_id"] for line in lines] == ["scene_a__hrtf", "scene_b__hrtf", "scene_c__hrtf"]
    assert load_variant_index(index_path)["scene_b__hrtf"]["status"] == "completed"
    assert set(records) == {"scene_a__hrtf", "scene_b__hrtf", "scene_c__hrtf"}


def test_metadata_disabled_allows_completed_without_metadata(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)
    write_variant_fixture(variant_paths)

    record = inspect_variant(variant_paths, metadata_required=False, attempted=True)

    assert record["status"] == "completed"


def test_runtime_input_alone_is_not_a_produced_output(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)
    Path(variant_paths["runtime_manifest_path"]).parent.mkdir(parents=True)
    Path(variant_paths["runtime_manifest_path"]).write_text("{}", encoding="utf-8")

    record = inspect_variant(variant_paths, metadata_required=True, attempted=True)

    assert record["status"] == "failed"
    assert summarize_variant_index({record["variant_id"]: record})["failed_variants"] == 1


def test_wav_without_required_metadata_is_partial(tmp_path: Path) -> None:
    paths = _variant_paths(tmp_path)
    write_variant_fixture(paths)
    record = inspect_variant(paths, metadata_required=True, attempted=True)
    assert record["status"] == "partial"
    assert record["render_validity"] == "incomplete"


@pytest.mark.parametrize("case", ["text_wav", "truncated_wav", "empty_metadata", "changed_source"])
def test_all_present_but_invalid_artifacts_never_complete_or_resume(tmp_path: Path, case: str) -> None:
    paths = _variant_paths(tmp_path)
    write_variant_fixture(paths, metadata=True)
    wav, metadata = Path(paths["rendered_wav_path"]), Path(paths["render_metadata_path"])
    if case == "text_wav":
        wav.write_text("not audio", encoding="utf-8")
    elif case == "truncated_wav":
        wav.write_bytes(wav.read_bytes()[:-4])
    elif case == "empty_metadata":
        metadata.write_text("{}", encoding="utf-8")
    else:
        payload = json.loads(metadata.read_text(encoding="utf-8"))
        payload["summary"]["sources"][0]["gain_db"] = 8
        metadata.write_text(json.dumps(payload), encoding="utf-8")
    record = inspect_variant(paths, metadata_required=True, attempted=True)
    assert record["status"] == "partial"
    assert record["render_validity"] == "invalid"
    assert not record["validation"]["ok"]
    assert not should_resume_variant({}, paths, metadata_required=True)


def test_render_validity_survives_index_roundtrip(tmp_path: Path) -> None:
    paths = _variant_paths(tmp_path)
    write_variant_fixture(paths, metadata=True)
    record = inspect_variant(paths, metadata_required=True, attempted=True)
    index = tmp_path / "index.jsonl"
    upsert_variant(index, {}, record)
    assert load_variant_index(index)[record["variant_id"]]["render_validity"] == "valid"


def test_failed_attempt_with_zero_outputs_is_failed(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)

    record = inspect_variant(variant_paths, metadata_required=True, attempted=True)

    assert record["status"] == "failed"
    assert summarize_variant_index({record["variant_id"]: record})["failed_variants"] == 1


def test_load_variant_index_normalizes_legacy_rows(tmp_path: Path) -> None:
    index_path = tmp_path / "output_index.jsonl"
    index_path.write_text(
        json.dumps(
            {
                "variant_id": "scene_static_0001__binaural_hrtf",
                "scene_id": "scene_static_0001",
                "output_type": "binaural_hrtf",
                "status": "completed",
                "resumed": False,
                "attempted": True,
                "metadata_required": False,
                "runtime_manifest_path": str(tmp_path / "logs" / "variant.json"),
                "rendered_wav_path": str(tmp_path / "wav" / "variant.wav"),
                "render_metadata_path": None,
                "receiver_ir_path": str(tmp_path / "catalog.daff"),
                "updated_at": "2026-04-23T00:00:00+00:00",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    record = load_variant_index(index_path)["scene_static_0001__binaural_hrtf"]

    assert record["observed_outputs"] == {
        "runtime_manifest": False,
        "rendered_wav": False,
        "render_metadata": False,
    }
    assert record["metadata_snapshot"] is None
    assert record["validation"] == {"ok": True, "issues": []}


def test_inspect_variant_collects_metadata_snapshot_from_summary_fallback(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)
    Path(variant_paths["runtime_manifest_path"]).parent.mkdir(parents=True)
    Path(variant_paths["runtime_manifest_path"]).write_text("{}", encoding="utf-8")
    Path(variant_paths["rendered_wav_path"]).parent.mkdir(parents=True)
    Path(variant_paths["rendered_wav_path"]).write_text("wav", encoding="utf-8")
    Path(variant_paths["render_metadata_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(variant_paths["render_metadata_path"]).write_text(
        json.dumps(
            {
                "summary": {
                    "scene_id": "scene_static_0001",
                    "output_type": "binaural_hrtf",
                    "hrtf_id": "binaural_hrtf",
                    "output_wav_path": variant_paths["rendered_wav_path"],
                    "output_metadata_path": variant_paths["render_metadata_path"],
                }
            }
        ),
        encoding="utf-8",
    )

    record = inspect_variant(variant_paths, metadata_required=True, attempted=True)

    assert record["status"] == "partial"  # Snapshot extraction is not acceptance.
    assert record["metadata_snapshot"] == {
        "scene_id": "scene_static_0001",
        "output_type": "binaural_hrtf",
        "hrtf_id": "binaural_hrtf",
        "rendered_wav_path": variant_paths["rendered_wav_path"],
        "render_metadata_path": variant_paths["render_metadata_path"],
    }
    assert record["validation"]["ok"] is False


def test_inspect_variant_preserves_metadata_mismatch_for_debugging(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)
    Path(variant_paths["runtime_manifest_path"]).parent.mkdir(parents=True)
    Path(variant_paths["runtime_manifest_path"]).write_text("{}", encoding="utf-8")
    Path(variant_paths["rendered_wav_path"]).parent.mkdir(parents=True)
    Path(variant_paths["rendered_wav_path"]).write_text("wav", encoding="utf-8")
    Path(variant_paths["render_metadata_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(variant_paths["render_metadata_path"]).write_text(
        json.dumps(
            {
                "scene_id": "scene_static_9999",
                "hrtf_id": "different_hrtf",
                "render": {
                    "output_wav_path": str(tmp_path / "wrong.wav"),
                    "output_metadata_path": variant_paths["render_metadata_path"],
                },
            }
        ),
        encoding="utf-8",
    )

    record = inspect_variant(variant_paths, metadata_required=True, attempted=True)

    assert record["status"] == "partial"
    assert record["validation"]["ok"] is False
    assert any("scene_id" in issue for issue in record["validation"]["issues"])
    assert any("output_type" in issue or "hrtf_id" in issue for issue in record["validation"]["issues"])
    assert any("rendered_wav_path" in issue for issue in record["validation"]["issues"])
    assert record["metadata_snapshot"] is not None


def test_should_resume_only_when_outputs_are_observably_complete(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)
    write_variant_fixture(variant_paths)

    assert should_resume_variant({}, variant_paths, metadata_required=False) is True
    assert should_resume_variant({}, variant_paths, metadata_required=True) is False


def test_should_resume_rejects_completed_record_with_validation_issues(tmp_path: Path) -> None:
    variant_paths = _variant_paths(tmp_path)
    Path(variant_paths["runtime_manifest_path"]).parent.mkdir(parents=True)
    Path(variant_paths["runtime_manifest_path"]).write_text("{}", encoding="utf-8")
    Path(variant_paths["rendered_wav_path"]).parent.mkdir(parents=True)
    Path(variant_paths["rendered_wav_path"]).write_text("wav", encoding="utf-8")
    Path(variant_paths["render_metadata_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(variant_paths["render_metadata_path"]).write_text("{}", encoding="utf-8")

    existing_record = inspect_variant(variant_paths, metadata_required=True, attempted=True)
    existing_record["validation"] = {"ok": False, "issues": ["metadata could not be parsed"]}

    assert should_resume_variant(
        {existing_record["variant_id"]: existing_record},
        variant_paths,
        metadata_required=True,
    ) is False


def test_upsert_clarity_record_rewrites_current_record_per_variant(tmp_path: Path) -> None:
    index_path = tmp_path / "clarity_index.jsonl"
    records = {}
    job = _clarity_job(tmp_path)

    first_record = build_clarity_record(
        job,
        manifest_path=tmp_path / "clarity_jobs.jsonl",
        status="planned",
        attempted=False,
        resumed=False,
        runnable=True,
    )
    second_record = build_clarity_record(
        job,
        manifest_path=tmp_path / "clarity_jobs.jsonl",
        status="blocked",
        attempted=False,
        resumed=False,
        runnable=False,
        validation_issues=["missing_input_wav"],
    )

    upsert_clarity_record(index_path, records, first_record)
    upsert_clarity_record(index_path, records, second_record)

    lines = index_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert load_clarity_index(index_path)[job["job_id"]]["status"] == "blocked"


def test_upsert_clarity_record_uses_unique_temp_file_per_write(tmp_path: Path, monkeypatch) -> None:
    index_path = tmp_path / "clarity_index.jsonl"
    records = {}
    replace_sources: list[str] = []
    path_class = type(index_path)
    original_replace = path_class.replace

    def recording_replace(self, target):  # type: ignore[no-untyped-def]
        replace_sources.append(self.name)
        return original_replace(self, target)

    monkeypatch.setattr(path_class, "replace", recording_replace)

    for suffix in ["mild_loss", "moderate_loss", "severe_loss"]:
        job = _clarity_job(tmp_path)
        job["job_id"] = f"clarity__scene_static_0001__binaural_hrtf__{suffix}"
        job["hearing_profile_id"] = suffix
        upsert_clarity_record(
            index_path,
            records,
            build_clarity_record(
                job,
                manifest_path=tmp_path / "clarity_jobs.jsonl",
                status="planned",
                attempted=False,
                resumed=False,
                runnable=True,
            ),
        )

    assert len(replace_sources) == 3
    assert len(set(replace_sources)) == 3
    assert "clarity_index.jsonl.tmp" not in replace_sources
    assert not (tmp_path / "clarity_index.jsonl.tmp").exists()


def test_upsert_clarity_record_serializes_same_process_writers(tmp_path: Path) -> None:
    index_path = tmp_path / "clarity_index.jsonl"
    records = {}

    def upsert_job(index: int) -> None:
        job = _clarity_job(tmp_path)
        job["job_id"] = f"clarity__scene_static_{index:04d}__binaural_hrtf__mild_loss"
        job["variant_id"] = f"scene_static_{index:04d}__binaural_hrtf"
        job["scene_id"] = f"scene_static_{index:04d}"
        upsert_clarity_record(
            index_path,
            records,
            build_clarity_record(
                job,
                manifest_path=tmp_path / "clarity_jobs.jsonl",
                status="planned",
                attempted=False,
                resumed=False,
                runnable=True,
            ),
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(upsert_job, range(1, 25)))

    loaded_records = load_clarity_index(index_path)
    assert len(loaded_records) == 24
    assert not list(tmp_path.glob("*.tmp"))


def test_inspect_clarity_record_detects_completed_outputs(tmp_path: Path) -> None:
    job = _clarity_job(tmp_path)
    Path(job["expected_output_wav_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(job["expected_output_wav_path"]).write_text("wav", encoding="utf-8")
    Path(job["expected_output_metadata_path"]).write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job["job_id"],
                "variant_id": job["variant_id"],
                "scene_id": job["scene_id"],
                "output_type": job["output_type"],
                "hearing_profile_id": job["hearing_profile_id"],
                "status": "completed",
                "input_wav_path": job["input_wav_path"],
                "input_render_metadata_path": job["input_render_metadata_path"],
                "output_wav_path": job["expected_output_wav_path"],
                "degradation_applied": {"left": {"250": 10}, "right": {"250": 12}},
                **_processing_identity(job),
            }
        ),
        encoding="utf-8",
    )

    record = inspect_clarity_record(
        job,
        manifest_path=tmp_path / "clarity_jobs.jsonl",
        attempted=True,
    )

    assert record["status"] == "completed"
    assert record["validation"] == {"ok": True, "issues": []}


def test_should_resume_clarity_job_requires_existing_completed_outputs(tmp_path: Path) -> None:
    job = _clarity_job(tmp_path)
    Path(job["expected_output_wav_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(job["expected_output_wav_path"]).write_text("wav", encoding="utf-8")
    Path(job["expected_output_metadata_path"]).write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job["job_id"],
                "variant_id": job["variant_id"],
                "scene_id": job["scene_id"],
                "output_type": job["output_type"],
                "hearing_profile_id": job["hearing_profile_id"],
                "status": "completed",
                "input_wav_path": job["input_wav_path"],
                "input_render_metadata_path": job["input_render_metadata_path"],
                "output_wav_path": job["expected_output_wav_path"],
                "degradation_applied": {"left": {"250": 10}, "right": {"250": 12}},
                **_processing_identity(job),
            }
        ),
        encoding="utf-8",
    )

    assert should_resume_clarity_job({}, job, manifest_path=tmp_path / "clarity_jobs.jsonl") is True

    existing_record = inspect_clarity_record(
        job,
        manifest_path=tmp_path / "clarity_jobs.jsonl",
        attempted=True,
    )
    existing_record["validation"] = {"ok": False, "issues": ["bad metadata"]}

    assert (
        should_resume_clarity_job(
            {job["job_id"]: existing_record},
            job,
            manifest_path=tmp_path / "clarity_jobs.jsonl",
        )
        is False
    )


def test_inspect_clarity_record_marks_resumed_completed_outputs_as_skipped(tmp_path: Path) -> None:
    job = _clarity_job(tmp_path)
    Path(job["expected_output_wav_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(job["expected_output_wav_path"]).write_text("wav", encoding="utf-8")
    Path(job["expected_output_metadata_path"]).write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job["job_id"],
                "variant_id": job["variant_id"],
                "scene_id": job["scene_id"],
                "output_type": job["output_type"],
                "hearing_profile_id": job["hearing_profile_id"],
                "status": "completed",
                "input_wav_path": job["input_wav_path"],
                "input_render_metadata_path": job["input_render_metadata_path"],
                "output_wav_path": job["expected_output_wav_path"],
                "degradation_applied": {"left": {"250": 10}, "right": {"250": 12}},
                **_processing_identity(job),
            }
        ),
        encoding="utf-8",
    )

    record = inspect_clarity_record(
        job,
        manifest_path=tmp_path / "clarity_jobs.jsonl",
        attempted=False,
        resumed=True,
    )

    assert record["status"] == "skipped"
    assert record["resumed"] is True


def test_write_clarity_job_manifest_and_summary(tmp_path: Path) -> None:
    manifest_path = tmp_path / "clarity_jobs.jsonl"
    job = _clarity_job(tmp_path)
    write_clarity_job_manifest(manifest_path, [job])

    record = build_clarity_record(
        job,
        manifest_path=manifest_path,
        status="skipped",
        attempted=False,
        resumed=False,
        runnable=False,
        validation_issues=["output_type_not_targeted"],
    )
    summary = summarize_clarity_index({job["job_id"]: record})

    assert manifest_path.read_text(encoding="utf-8").strip()
    assert summary["total_jobs"] == 1
    assert summary["skipped_jobs"] == 1
    assert summary["invalid_jobs"] == 1
    assert summary["batch_status"] == "blocked"


def test_inspect_clarity_record_uses_failed_metadata_without_treating_batch_as_terminal_missing_wav(tmp_path: Path) -> None:
    job = _clarity_job(tmp_path)
    Path(job["expected_output_metadata_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(job["expected_output_metadata_path"]).write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job["job_id"],
                "variant_id": job["variant_id"],
                "scene_id": job["scene_id"],
                "output_type": job["output_type"],
                "hearing_profile_id": job["hearing_profile_id"],
                "status": "failed",
                "input_wav_path": job["input_wav_path"],
                "input_render_metadata_path": job["input_render_metadata_path"],
                "output_wav_path": None,
                "error": {"type": "FileNotFoundError", "message": "input missing"},
            }
        ),
        encoding="utf-8",
    )

    record = inspect_clarity_record(job, manifest_path=tmp_path / "clarity_jobs.jsonl", attempted=True)
    summary = summarize_clarity_index({job["job_id"]: record})

    assert record["status"] == "failed"
    assert record["validation"] == {"ok": True, "issues": []}
    assert summary["failed_jobs"] == 1
    assert summary["batch_status"] == "failed"


def test_inspect_clarity_record_treats_completed_metadata_without_wav_as_partial(tmp_path: Path) -> None:
    job = _clarity_job(tmp_path)
    Path(job["expected_output_metadata_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(job["expected_output_metadata_path"]).write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job["job_id"],
                "variant_id": job["variant_id"],
                "scene_id": job["scene_id"],
                "output_type": job["output_type"],
                "hearing_profile_id": job["hearing_profile_id"],
                "status": "completed",
                "input_wav_path": job["input_wav_path"],
                "input_render_metadata_path": job["input_render_metadata_path"],
                "output_wav_path": job["expected_output_wav_path"],
                "degradation_applied": {"left": {"250": 10}, "right": {"250": 12}},
                **_processing_identity(job),
            }
        ),
        encoding="utf-8",
    )

    record = inspect_clarity_record(job, manifest_path=tmp_path / "clarity_jobs.jsonl", attempted=True)

    assert record["status"] == "partial"
    assert record["validation"]["ok"] is False
    assert any("expected_output_wav_missing" in issue for issue in record["validation"]["issues"])


def test_summarize_clarity_index_marks_mixed_batch_as_partial(tmp_path: Path) -> None:
    completed_job = _clarity_job(tmp_path)
    failed_job = {
        **_clarity_job(tmp_path),
        "job_id": "clarity__scene_static_0001__binaural_hrtf__severe_loss__msbg",
        "hearing_profile_id": "severe_loss",
        "output_dir": str(tmp_path / "degraded" / "binaural_hrtf" / "severe_loss"),
        "expected_output_wav_path": str(tmp_path / "degraded" / "binaural_hrtf" / "severe_loss" / "scene_static_0001__binaural_hrtf.wav"),
        "expected_output_metadata_path": str(
            tmp_path / "degraded" / "binaural_hrtf" / "severe_loss" / "scene_static_0001__binaural_hrtf.json"
        ),
    }

    Path(completed_job["expected_output_wav_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(completed_job["expected_output_wav_path"]).write_text("wav", encoding="utf-8")
    Path(completed_job["expected_output_metadata_path"]).write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": completed_job["job_id"],
                "variant_id": completed_job["variant_id"],
                "scene_id": completed_job["scene_id"],
                "output_type": completed_job["output_type"],
                "hearing_profile_id": completed_job["hearing_profile_id"],
                "status": "completed",
                "input_wav_path": completed_job["input_wav_path"],
                "input_render_metadata_path": completed_job["input_render_metadata_path"],
                "output_wav_path": completed_job["expected_output_wav_path"],
                "degradation_applied": {"left": {"250": 10}, "right": {"250": 12}},
                **_processing_identity(completed_job),
            }
        ),
        encoding="utf-8",
    )
    Path(failed_job["expected_output_metadata_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(failed_job["expected_output_metadata_path"]).write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": failed_job["job_id"],
                "variant_id": failed_job["variant_id"],
                "scene_id": failed_job["scene_id"],
                "output_type": failed_job["output_type"],
                "hearing_profile_id": failed_job["hearing_profile_id"],
                "status": "failed",
                "input_wav_path": failed_job["input_wav_path"],
                "input_render_metadata_path": failed_job["input_render_metadata_path"],
                "output_wav_path": None,
                "error": {"type": "RuntimeError", "message": "boom"},
            }
        ),
        encoding="utf-8",
    )

    records = {
        completed_job["job_id"]: inspect_clarity_record(completed_job, manifest_path=tmp_path / "clarity_jobs.jsonl", attempted=True),
        failed_job["job_id"]: inspect_clarity_record(failed_job, manifest_path=tmp_path / "clarity_jobs.jsonl", attempted=True),
    }

    summary = summarize_clarity_index(records)

    assert summary["completed_jobs"] == 1
    assert summary["failed_jobs"] == 1
    assert summary["batch_status"] == "partial"


def test_should_resume_clarity_job_rejects_legacy_fixed_filename_outputs(tmp_path: Path) -> None:
    job = _clarity_job(tmp_path)
    legacy_dir = tmp_path / "clarity" / "binaural_hrtf" / job["variant_id"]
    legacy_dir.mkdir(parents=True, exist_ok=True)
    (legacy_dir / "degraded.wav").write_text("wav", encoding="utf-8")
    (legacy_dir / "clarity_result.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "job_id": job["job_id"],
                "variant_id": job["variant_id"],
                "scene_id": job["scene_id"],
                "output_type": job["output_type"],
                "hearing_profile_id": job["hearing_profile_id"],
                "status": "completed",
                "input_wav_path": job["input_wav_path"],
                "input_render_metadata_path": job["input_render_metadata_path"],
                "output_wav_path": str((legacy_dir / "degraded.wav").resolve()),
                "degradation_applied": {"left": {"250": 10}, "right": {"250": 12}},
                **_processing_identity(job),
            }
        ),
        encoding="utf-8",
    )

    assert should_resume_clarity_job({}, job, manifest_path=tmp_path / "clarity_jobs.jsonl") is False


def _variant_paths(tmp_path: Path) -> RenderVariantPaths:
    return {
        "variant_id": "scene_static_0001__binaural_hrtf",
        "scene_id": "scene_static_0001",
        "output_type": "binaural_hrtf",
        "output_subdir": "binaural_hrtf",
        "runtime_manifest_path": str(tmp_path / "artifacts" / "sim_test" / "metadata" / "manifests" / "runtime" / "render" / "scene_static_0001__binaural_hrtf.json"),
        "rendered_wav_path": str(tmp_path / "artifacts" / "sim_test" / "output_audio" / "render" / "binaural_hrtf" / "scene_static_0001__binaural_hrtf.wav"),
        "render_metadata_path": str(tmp_path / "artifacts" / "sim_test" / "output_audio" / "render" / "binaural_hrtf" / "scene_static_0001__binaural_hrtf__render.json"),
        "receiver_ir_path": str(tmp_path / "catalog.daff"),
    }


def _write_config(tmp_path: Path) -> Path:
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        """
experiment:
  experiment_id: sim_test
  description: test
  scene_type: static
  random_seed: 123

execution:
  num_simulations: 1
  num_workers: 1
  overwrite_existing: true
  resume_if_possible: true
  save_scene_manifest: true
  save_render_metadata: true

raven:
  base_rpf_file: ./base_room.rpf

render:
  sample_rate_hz: 48000
  generate_rir: false
  generate_brir: true
  simulation_type_rt: true
  simulation_type_is: true
  num_particles: 100
  is_order_ps: 2

receiver_sampling:
  one_receiver_per_scene: true
  position_strategy:
    type: random_uniform_inside_room
    margin_m: {x: 0.5, y: 0.2, z: 0.5}
    fixed_height_m: {min: 1.2, max: 1.4}
  orientation_strategy:
    type: random_yaw
    yaw_deg: {min: -180.0, max: 180.0}
    pitch_deg: {fixed: 0.0}
    roll_deg: {fixed: 0.0}

receiver_outputs:
  binaural_hrtf:
    enabled: true
    ir_catalog_path: ./assets/hrtf
    file_pattern: "*.daff"
    output_subdir: binaural_hrtf
    num_channels: 2
    required: true

room_sampling:
  reverberation:
    metric: estimated_rt30_s
    estimator: sabine
    estimator_version: sabine_polygon_octaves_v4
    aggregation: arithmetic_mean
    mean_bands_hz: [125, 250, 500, 1000, 2000, 4000, 8000]
    distribution: {type: uniform, scope: global, range_s: {min: 0.1, max: 1.2}, bin_width_s: 0.1, quota_tolerance_fraction: 0.10}
    treatment: {catalog_version: 1, mix_model: area_weighted_linear, mix_model_version: 1, eligible_surface_types: [wall, ceiling], max_treatments_per_surface: 1, preserve_base_scattering: true, allow_none: true, wall_coverage: {min: 0.0, max: 1.0}, ceiling_coverage: {min: 0.0, max: 1.0}}
  dimensions_m:
    length: {min: 4.0, max: 4.5}
    width: {min: 3.0, max: 3.5}
    height: {min: 2.4, max: 2.8}
  materials:
    walls: [painted_brick]
    floor: [wood]
    ceiling: [plaster]
  semantic_surfaces:
    enable_walls: true
    enable_floor: true
    enable_ceiling: true

source_sampling:
  min_sources: 1
  max_sources: 1
  timing:
    allow_offsets: false
    start_time_s: {min: 0.0, max: 0.0}
  gain_db: {min: 0.0, max: 0.0}
  default_orientation_strategy:
    type: random_yaw
    yaw_deg: {min: -180.0, max: 180.0}
    pitch_deg: {fixed: 0.0}
    roll_deg: {fixed: 0.0}
  source_types:
    - event_type: speech
      role: base
      min_count: 1
      max_count: 1
      probability: 1.0
      audio_dir: ./assets/events/speech
      spatial_policy:
        type: random_valid

scene_validation:
  min_distance_source_to_receiver_m: 0.1
  min_distance_between_sources_m: 0.1
  require_sources_inside_room: true
  require_receiver_inside_room: true
  max_sampling_attempts_per_scene: 10

outputs:
  artifact_root: ./artifacts
  naming:
    scene_id_prefix: scene_static
    wav_pattern: "{scene_id}__{output_type}.wav"
    metadata_pattern: "{scene_id}__{output_type}__render.json"

hearing_degradation:
  enabled: false
  input_targets: [binaural_hrtf]
  hearing_profiles_path: ./hearing_profiles.yaml
        """.strip(),
        encoding="utf-8",
    )

    (tmp_path / "base_room.rpf").write_text("dummy", encoding="utf-8")
    (tmp_path / "hearing_profiles.yaml").write_text("dummy", encoding="utf-8")
    (tmp_path / "assets" / "hrtf").mkdir(parents=True)
    (tmp_path / "assets" / "hrtf" / "subject01.daff").write_text("dummy", encoding="utf-8")
    (tmp_path / "assets" / "events" / "speech").mkdir(parents=True)
    (tmp_path / "assets" / "events" / "speech" / "speech_01.wav").write_text("dummy", encoding="utf-8")
    for material_id in ["painted_brick", "wood", "plaster"]:
        material_dir = tmp_path / "assets" / "materials" / material_id
        material_dir.mkdir(parents=True)
        (material_dir / "sample.mat").write_text(
            "[Material]\nname=test\nnotes=test\nabsorp=" + ", ".join(["0.2"] * 31) + "\nscatter=" + ", ".join(["0.1"] * 31),
            encoding="utf-8",
        )
    return config_path


def _clarity_job(tmp_path: Path) -> ClarityJobManifestRecord:
    return {
        "schema_version": "1.0",
        "run_id": "sim_test",
        "job_id": "clarity__scene_static_0001__binaural_hrtf__mild_loss__msbg",
        "variant_id": "scene_static_0001__binaural_hrtf",
        "scene_id": "scene_static_0001",
        "output_type": "binaural_hrtf",
        "hearing_profile_id": "mild_loss",
        "hearing_profiles_path": str(tmp_path / "hearing_profiles.yaml"),
        "backend_invocation": {
            "mode": "uv_project",
            "entrypoint": "clarity-backend",
            "use_uv": True,
            "backend_project_path": None,
        },
        "input_wav_path": str(tmp_path / "input.wav"),
        "input_render_metadata_path": str(tmp_path / "render.json"),
        "output_dir": str(tmp_path / "degraded" / "msbg" / "binaural_hrtf" / "mild_loss"),
        "expected_output_wav_path": str(
            tmp_path / "degraded" / "msbg" / "binaural_hrtf" / "mild_loss" / "scene_static_0001__binaural_hrtf.wav"
        ),
        "expected_output_metadata_path": str(
            tmp_path / "degraded" / "msbg" / "binaural_hrtf" / "mild_loss" / "scene_static_0001__binaural_hrtf.json"
        ),
        "processor": "msbg",
        "calibration": {"variant_id": "scene_static_0001__binaural_hrtf", "effective_scale_db_spl": 90.0},
        "outer_middle_ear": "free_field",
        "processor_config": {"level_handling": "true_level"},
        "processing_signature": {
            "processor": "msbg",
            "calibration": {"mode": "fixed_scale", "configured": {"digital_rms1_spl_db": 90.0}, "is_default": True},
            "random_seed": None,
            "outer_middle_ear": "free_field",
            "msbg": {"level_handling": "true_level"},
        },
    }


def _processing_identity(job: ClarityJobManifestRecord) -> dict:
    return {
        "processor": {"name": job["processor"]},
        "processing_signature": job["processing_signature"],
        "calibration": dict(job["calibration"]),
    }


def _write_completed_sidecar(job: ClarityJobManifestRecord, **overrides) -> None:
    Path(job["expected_output_wav_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(job["expected_output_wav_path"]).write_text("wav", encoding="utf-8")
    payload = {
        "schema_version": "1.0",
        "job_id": job["job_id"],
        "variant_id": job["variant_id"],
        "scene_id": job["scene_id"],
        "output_type": job["output_type"],
        "hearing_profile_id": job["hearing_profile_id"],
        "status": "completed",
        "input_wav_path": job["input_wav_path"],
        "input_render_metadata_path": job["input_render_metadata_path"],
        "output_wav_path": job["expected_output_wav_path"],
        "degradation_applied": {"left": {"250": 10}, "right": {"250": 12}},
        **_processing_identity(job),
        **overrides,
    }
    Path(job["expected_output_metadata_path"]).write_text(json.dumps(payload), encoding="utf-8")


def test_completed_sidecar_from_another_processor_is_invalid(tmp_path: Path) -> None:
    job = {**_clarity_job(tmp_path), "processor": "whis"}
    job["processing_signature"] = {**job["processing_signature"], "processor": "whis"}
    _write_completed_sidecar(job, processor={"name": "msbg"})

    record = inspect_clarity_record(job, manifest_path=tmp_path / "clarity_jobs.jsonl", attempted=True)

    assert record["status"] == "partial"
    assert "clarity_result_processor_mismatch: expected whis got msbg" in record["validation"]["issues"]
    assert should_resume_clarity_job({}, job, manifest_path=tmp_path / "clarity_jobs.jsonl") is False


@pytest.mark.parametrize(
    "change, issue",
    [
        (lambda job: job["processing_signature"].update(outer_middle_ear="itu"), "processing_signature_mismatch"),
        (lambda job: job["processing_signature"]["calibration"].update(
            mode="fixed_scale", configured={"digital_rms1_spl_db": 100.0}, is_default=False), "processing_signature_mismatch"),
        (lambda job: job["processing_signature"].update(random_seed=43), "processing_signature_mismatch"),
        (lambda job: job["calibration"].update(effective_scale_db_spl=95.0), "calibration_mismatch"),
    ],
    ids=["outer_middle_ear", "calibration", "seed_with_range", "scale_k"],
)
def test_completed_result_is_not_resumed_when_the_job_processing_changes(tmp_path: Path, change, issue: str) -> None:
    completed_job = _clarity_job(tmp_path)
    _write_completed_sidecar(completed_job)
    assert should_resume_clarity_job({}, completed_job, manifest_path=tmp_path / "clarity_jobs.jsonl") is True

    current_job = json.loads(json.dumps(completed_job))
    change(current_job)

    assert should_resume_clarity_job({}, current_job, manifest_path=tmp_path / "clarity_jobs.jsonl") is False
    record = inspect_clarity_record(current_job, manifest_path=tmp_path / "clarity_jobs.jsonl", attempted=False, resumed=True)
    assert any(issue in item for item in record["validation"]["issues"])


def test_completed_sidecar_without_processing_identity_is_invalid(tmp_path: Path) -> None:
    job = _clarity_job(tmp_path)
    _write_completed_sidecar(job)
    payload = json.loads(Path(job["expected_output_metadata_path"]).read_text(encoding="utf-8"))
    for field in ("processor", "processing_signature", "calibration"):
        payload.pop(field)
    Path(job["expected_output_metadata_path"]).write_text(json.dumps(payload), encoding="utf-8")

    issues = inspect_clarity_record(job, manifest_path=tmp_path / "x.jsonl", attempted=True)["validation"]["issues"]

    assert "clarity_result_processor_mismatch: expected msbg got None" in issues
    assert "clarity_result_processing_signature_missing" in issues
    assert "clarity_result_calibration_missing" in issues


def test_legacy_index_records_load_without_processor(tmp_path: Path) -> None:
    index_path = tmp_path / "clarity_index.jsonl"
    record = build_clarity_record(
        _clarity_job(tmp_path), manifest_path=tmp_path / "clarity_jobs.jsonl", status="completed",
        attempted=True, resumed=False, runnable=True,
    )
    legacy = {key: value for key, value in record.items() if key != "processor"}
    legacy["job_id"] = "clarity__scene_static_0001__binaural_hrtf__mild_loss"
    index_path.write_text(json.dumps(legacy) + "\n", encoding="utf-8")

    loaded = load_clarity_index(index_path)

    assert loaded[legacy["job_id"]]["processor"] is None


def _external_clarity_job(tmp_path: Path) -> ClarityJobManifestRecord:
    job = _clarity_job(tmp_path)
    job.update({
        "job_id": "clarity__s1/utt__mild_loss__msbg",
        "variant_id": "s1/utt",
        "scene_id": "s1",
        "output_type": "external_audio",
        "input_render_metadata_path": None,
        "expected_output_wav_path": str(tmp_path / "degraded" / "msbg" / "mild_loss" / "s1" / "utt.wav"),
        "expected_output_metadata_path": str(tmp_path / "degraded" / "msbg" / "mild_loss" / "s1" / "utt.json"),
        "input_source": "external_audio",
        "input_sha256": "a" * 64,
    })
    return job


def _write_external_sidecar(job: ClarityJobManifestRecord, **overrides) -> None:
    Path(job["expected_output_wav_path"]).parent.mkdir(parents=True, exist_ok=True)
    Path(job["expected_output_wav_path"]).write_text("wav", encoding="utf-8")
    payload = {
        "schema_version": "1.0",
        "job_id": job["job_id"],
        "variant_id": job["variant_id"],
        "scene_id": job["scene_id"],
        "output_type": job["output_type"],
        "hearing_profile_id": job["hearing_profile_id"],
        "status": "completed",
        "input_wav_path": job["input_wav_path"],
        "input_render_metadata_path": None,
        "input_source": "external_audio",
        "input_sha256": job["input_sha256"],
        "output_wav_path": job["expected_output_wav_path"],
        "degradation_applied": {"left": {"250": 10}, "right": {"250": 12}},
        **_processing_identity(job),
        **overrides,
    }
    Path(job["expected_output_metadata_path"]).write_text(json.dumps(payload), encoding="utf-8")


def test_external_audio_result_is_valid_without_render_metadata(tmp_path: Path) -> None:
    job = _external_clarity_job(tmp_path)
    _write_external_sidecar(job)

    record = inspect_clarity_record(job, manifest_path=tmp_path / "jobs.jsonl", attempted=True)

    assert record["status"] == "completed"
    assert record["validation"] == {"ok": True, "issues": []}
    assert record["input_render_metadata_path"] is None
    assert record["input_source"] == "external_audio"
    assert record["input_sha256"] == "a" * 64


def test_external_audio_result_with_other_hash_is_invalid(tmp_path: Path) -> None:
    job = _external_clarity_job(tmp_path)
    _write_external_sidecar(job, input_sha256="b" * 64)

    record = inspect_clarity_record(job, manifest_path=tmp_path / "jobs.jsonl", attempted=False, resumed=True)

    assert not record["validation"]["ok"]
    assert any(issue.startswith("clarity_result_input_sha256_mismatch") for issue in record["validation"]["issues"])
    assert not should_resume_clarity_job({}, job, manifest_path=tmp_path / "jobs.jsonl")


def test_external_audio_result_requires_external_source_in_sidecar(tmp_path: Path) -> None:
    job = _external_clarity_job(tmp_path)
    _write_external_sidecar(job, input_source="render")

    record = inspect_clarity_record(job, manifest_path=tmp_path / "jobs.jsonl", attempted=True)

    assert any(issue.startswith("clarity_result_input_source_mismatch") for issue in record["validation"]["issues"])


def test_render_job_without_render_metadata_is_still_rejected(tmp_path: Path) -> None:
    job = _clarity_job(tmp_path)
    job["input_render_metadata_path"] = ""

    record = inspect_clarity_record(job, manifest_path=tmp_path / "jobs.jsonl", attempted=True)

    assert "input_render_metadata_path_missing" in record["validation"]["issues"]


def test_external_audio_record_fields_survive_index_reload(tmp_path: Path) -> None:
    job = _external_clarity_job(tmp_path)
    index_path = tmp_path / "index.jsonl"
    records: dict = {}
    upsert_clarity_record(index_path, records, build_clarity_record(
        job, manifest_path=tmp_path / "jobs.jsonl", status="planned", attempted=False, resumed=False, runnable=True,
    ))

    reloaded = load_clarity_index(index_path)[job["job_id"]]

    assert reloaded["input_render_metadata_path"] is None
    assert reloaded["input_source"] == "external_audio"
    assert reloaded["input_sha256"] == "a" * 64
