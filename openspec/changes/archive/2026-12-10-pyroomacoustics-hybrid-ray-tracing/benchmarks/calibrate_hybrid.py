"""Task 5.1 calibration benchmark for hybrid ISM + ray tracing (Pyroomacoustics).

Adapted from the archived ``add-pyroomacoustics-render-backend`` benchmark
(``calibrate_ism_orders.py``). Differences:

- The base is ``configs/experiments/circular_array_fondef.yml`` (the experiment
  this change targets), with its real material catalog and event audio, rather
  than synthetic spectra. Only the geometry mix, the ``pyroomacoustics`` block,
  the scene count, the workers and the output root are overridden.
- It sweeps ISM order x ``n_rays`` with ray tracing enabled, for shoebox,
  trapezoid and L-shape rooms separately.
- Besides gate statistics and worker wall time, it records the RIR length and
  the measured T30 (mean over the Sabine bands 125 Hz-8 kHz) against the scene's
  Sabine estimate.

It runs the real pipeline: sampler, Sabine stratification, treatments, the
canonical T30 gate with resampling, and real worker subprocesses.

Usage (repository root, extra installed)::

    uv run python openspec/changes/archive/2026-12-10-pyroomacoustics-hybrid-ray-tracing/benchmarks/calibrate_hybrid.py \
        --scenes 10 --workers 8 --out openspec/changes/archive/2026-12-10-pyroomacoustics-hybrid-ray-tracing/benchmarks/results.json
"""

import argparse
import json
from pathlib import Path
import statistics
import tempfile
import time

import yaml

# Search upward: the script lives deeper once its change is archived.
REPOSITORY = next(parent for parent in Path(__file__).resolve().parents if (parent / "configs" / "experiments").is_dir())
BASE_CONFIG = REPOSITORY / "configs" / "experiments" / "circular_array_fondef.yml"
SABINE_BANDS_HZ = (125, 250, 500, 1000, 2000, 4000, 8000)
BAND_ORDER = (31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
RAY_TRACING = {"enabled": True, "receiver_radius_m": 0.5, "energy_threshold": 1e-7, "time_threshold_s": 3.0,
               "histogram_bin_s": 0.004}


def _absolute(node, base: Path):
    if isinstance(node, dict):
        return {key: (str((base / value).resolve()).replace("\\", "/")
                      if key in ("audio_dir", "hearing_profiles_path", "artifact_root") and isinstance(value, str)
                      else _absolute(value, base)) for key, value in node.items()}
    if isinstance(node, list):
        return [_absolute(item, base) for item in node]
    return node


def write_config(root: Path, geometry: str, order: int, n_rays: int, scenes: int, workers: int) -> Path:
    raw = _absolute(yaml.safe_load(BASE_CONFIG.read_text(encoding="utf-8")), BASE_CONFIG.parent)
    shapes = [shape for shape in raw["room_sampling"]["geometry"]["shape_mix"] if shape["type"] == geometry]
    shapes[0]["probability"] = 1.0
    raw["room_sampling"]["geometry"]["shape_mix"] = shapes
    raw["pyroomacoustics"] = {"max_order": order, "max_order_non_shoebox": order, "air_absorption": True,
                              "ray_tracing": {**RAY_TRACING, "n_rays": n_rays}}
    raw["execution"].update(num_simulations=scenes, num_workers=workers, resume_if_possible=False)
    raw["outputs"]["artifact_root"] = (root / "outputs").as_posix()
    raw["outputs"]["run_name"] = f"bench_{geometry}_o{order}_r{n_rays}"
    path = root / "bench.yml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return path


def _sabine_band_mean(t30_s: list) -> float | None:
    bands = dict(zip(BAND_ORDER, t30_s, strict=True))
    values = [bands[f] for f in SABINE_BANDS_HZ]
    return None if any(v is None for v in values) else sum(values) / len(values)


def measure(geometry: str, order: int, n_rays: int, scenes: int, workers: int) -> dict:
    from acoustic_orchestrator.config.loader import load_config
    from acoustic_orchestrator.pipeline.output_paths import resolve_artifact_layout
    from acoustic_orchestrator.pipeline.render_pipeline import RenderStaticRunError, render_static_scenes

    with tempfile.TemporaryDirectory() as directory:
        config_path = write_config(Path(directory), geometry, order, n_rays, scenes, workers)
        config = load_config(config_path)
        layout = resolve_artifact_layout(config.outputs, config.experiment.experiment_id)
        started = time.perf_counter()
        error = None
        try:
            _, summary = render_static_scenes(config_path)
        except RenderStaticRunError as exc:
            summary, error = exc.summary, repr(exc.__cause__)
        elapsed = time.perf_counter() - started
        outcomes = [json.loads(p.read_text(encoding="utf-8")) for p in layout["render_attempts_dir"].rglob("outcome.json")]
        durations = [o["duration_s"] for o in outcomes if isinstance(o.get("duration_s"), (int, float))]
        rejections, invalid_bands = 0, 0
        sabine_by_scene = {}
        for path in layout["scene_manifest_dir"].glob("*.json"):
            sampling = json.loads(path.read_text(encoding="utf-8"))["reverberation_sampling"]
            sabine_by_scene[path.stem] = sampling.get("estimated_mean_rt30_s")
            for rejection in sampling.get("raven_t30_rejections", []):
                rejections += 1
                invalid_bands += len(rejection.get("invalid_bands", []))
        failures = [json.loads(line) for line in layout["sampling_failures_path"].read_text(encoding="utf-8").splitlines()
                    if line.strip()] if layout["sampling_failures_path"].exists() else []
        for failure in failures:
            for rejection in failure.get("raven_t30_rejections", []):
                rejections += 1
                invalid_bands += len(rejection.get("invalid_bands", []))
        t30_exhausted = sum(1 for failure in failures if failure.get("stage") == "raven_t30")
        accepted = summary["completed_variants"]
        canonical_attempts = accepted + rejections
        per_scene, rir_seconds, ratios = {}, [], []
        for metadata in layout["render_outputs_root"].rglob("*__render.json"):
            payload = json.loads(metadata.read_text(encoding="utf-8"))
            measured = _sabine_band_mean(payload["summary"]["room"]["reverberation"]["t30_s"])
            sabine = sabine_by_scene.get(payload["scene_id"])
            lengths = [n for row in payload["backend"]["rir"]["lengths_samples"] for n in row]
            rir_seconds.append(max(lengths) / payload["sample_rate_hz"])
            if measured is not None and sabine:
                ratios.append(measured / sabine)
            per_scene[payload["scene_id"]] = {
                "sabine_mean_rt30_s": None if sabine is None else round(sabine, 3),
                "measured_mean_t30_s": None if measured is None else round(measured, 3)}
        return {
            "geometry": geometry, "max_order": order, "n_rays": n_rays, "scenes_requested": scenes,
            "scenes_accepted": accepted, "scenes_t30_exhausted": t30_exhausted,
            "scenes_planning_failures": len(failures) - t30_exhausted,
            "canonical_attempts": canonical_attempts, "t30_rejections": rejections,
            "canonical_rejection_rate": rejections / canonical_attempts if canonical_attempts else None,
            "t30_valid_band_rate": 1 - invalid_bands / (10 * canonical_attempts) if canonical_attempts else None,
            "worker_attempts": len(outcomes),
            "worker_wall_time_s": {"median": statistics.median(durations) if durations else None,
                                   "max": max(durations) if durations else None},
            "rir_length_s": {"median": statistics.median(rir_seconds) if rir_seconds else None,
                             "max": max(rir_seconds) if rir_seconds else None},
            "measured_over_sabine": {"median": statistics.median(ratios) if ratios else None,
                                     "min": min(ratios) if ratios else None, "max": max(ratios) if ratios else None},
            "per_scene": dict(sorted(per_scene.items())),
            "batch_elapsed_s": round(elapsed, 1), "error": error,
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenes", type=int, default=10)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--geometries", nargs="+", default=["shoebox", "trapezoid", "l_shape"])
    parser.add_argument("--orders", type=int, nargs="+", default=[2, 3, 4])
    parser.add_argument("--n-rays", type=int, nargs="+", default=[5000, 10000, 20000])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    results = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else []
    done = {(r["geometry"], r["max_order"], r["n_rays"]) for r in results}
    for geometry in args.geometries:
        for order in args.orders:
            for n_rays in args.n_rays:
                if (geometry, order, n_rays) in done:
                    continue
                result = measure(geometry, order, n_rays, args.scenes, args.workers)
                print(json.dumps({k: v for k, v in result.items() if k != "per_scene"}), flush=True)
                results.append(result)
                # Incremental save: an interrupted sweep resumes from the last finished point.
                args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
