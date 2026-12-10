# Proposal

## Why

The Pyroomacoustics backend renders with image sources only (`simulation.py` passes `ray_tracing=False`), so extruded rooms (trapezoid, L-shape) cannot reach a decay that the T30 gate accepts at affordable orders. Calibration §7.7 of `add-pyroomacoustics-render-backend` measured 98.7–100 % T30 rejection for L-shapes at orders 6–10, and the run `circular_array_fondef_42` lost 67 of 100 scenes (all trapezoid/L-shape; 774 of 810 worker invocations produced null T30 bands). RAVEN, the reference backend, is a hybrid of image sources and ray tracing and does not have this limitation. Pyroomacoustics already offers the same hybrid model: in a probe L-shaped room, ISM order 3 plus ray tracing gave 10/10 valid bands in 1.3–2.0 s per render, and a T30 of 0.63 s against a hand-computed Sabine value of about 0.66 s. ISM order 8 gave 0.15–0.20 s (truncated) with 2–8 valid bands.

## What Changes

- New optional `pyroomacoustics.ray_tracing` configuration block that enables Pyroomacoustics' hybrid simulation: image sources up to the configured `max_order` / `max_order_non_shoebox` for early reflections, plus stochastic ray tracing for the late tail. All ray-tracing parameters are explicit: `n_rays`, `receiver_radius_m`, `energy_threshold`, `time_threshold_s` and `histogram_bin_s`.
- When the block is absent or `enabled: false`, behavior, manifests and sidecars stay as they are today (ISM only). Existing configurations, runs and resume decisions are unaffected.
- With ray tracing enabled, the runtime manifest carries the ray-tracing parameters. The sidecar then records `method: ism_ray_tracing_hybrid`, `ray_tracing: true`, the effective ray-tracing parameters and `scattering_applied: true` for every surface.
- Hybrid renders are seeded from the effective seed, as ISM renders are, and stay deterministic for identical snapshots on the same platform and package version.
- The T30 measurement, its validity rule and the canonical T30 gate do not change.
- The ray-tracing parameters become part of the resume-compatibility inputs: changing them invalidates previously rendered variants.
- `configs/experiments/circular_array_fondef.yml` switches to hybrid mode, and the order calibration is repeated for hybrid mode on shoebox, trapezoid and L-shape rooms.
- Unchanged and out of scope: RAVEN, randomized image sources (they stay off), the output-analyzer T30 labeling noted in §9.4, and the "MATLAB" wording in the `render-static` summary.

## Capabilities

### New Capabilities
<!-- none -->

### Modified Capabilities
- `pyroomacoustics-render-backend`: the requirement "Image-source-only simulation" becomes a choice between ISM-only and hybrid ISM + ray-tracing simulation. Several other requirements are updated for the hybrid mode:
  - scattering provenance (applied under ray tracing);
  - simulation parameter provenance and the sidecar `backend.simulation.method`;
  - deterministic rendering with ray tracing;
  - timing and anechoic scenarios, which become explicitly ISM-only.
- `render-backend-selection`:
  - validation of the optional `pyroomacoustics.ray_tracing` block;
  - its presence in the runtime manifest only when it is enabled;
  - its inclusion in the inputs that decide whether a variant can be reused on resume.

## Impact

- `apps/orchestrator/src/acoustic_orchestrator/config/models.py`: new `PyroomacousticsRayTracingConfig`, plus an optional field on `PyroomacousticsConfig`.
- `experiment/scene_builder.py`: the `backend_parameters` dump drops the absent ray-tracing block, so manifests of ISM-only configurations stay byte-identical.
- `backends/pyroomacoustics/job.py`: snapshot validation of the ray-tracing parameters.
- `backends/pyroomacoustics/simulation.py`: hybrid room construction and `set_ray_tracing`.
- `backends/pyroomacoustics/materials.py` and `sidecar.py`: provenance fields.
- Tests: `test_pra_worker.py`, `test_pra_e2e.py`, `test_render_backend_config.py`, and the new hybrid tests.
- `configs/experiments/circular_array_fondef.yml`.
- Specs: `openspec/specs/pyroomacoustics-render-backend/spec.md` and `openspec/specs/render-backend-selection/spec.md`.
- No new dependency: ray tracing is part of `pyroomacoustics>=0.10.1,<0.11`, which is already installed through the optional extra.
- Render cost: about 1–3 s per variant in the probe, against up to minutes for high-order ISM in extruded rooms. RIRs get longer (up to `time_threshold_s`), which raises memory use and convolution time.
