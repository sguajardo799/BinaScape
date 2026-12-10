# Design

## Context

See proposal.md (Why) for the motivation. The relevant current state is as follows.

- `config/models.py::PyroomacousticsConfig` is a strict Pydantic model with `max_order`, `max_order_non_shoebox`, `air_absorption`, `temperature_c` and `humidity_pct`. `config/backend_validation.py` already rejects the whole `pyroomacoustics` block under RAVEN.
- `experiment/scene_builder.py` writes `render.backend_parameters = config.pyroomacoustics.model_dump(mode="json")` into every non-RAVEN manifest. The runtime snapshot is the worker's only input. Resume equivalence compares manifests, so whatever is dumped there takes part in reuse decisions. This is how "changed `max_order` → not reusable" works today.
- `backends/pyroomacoustics/job.py::_parameters` re-validates `backend_parameters` from the snapshot and raises `InvalidRenderInput`, which becomes an `invalid_input` failure report.
- `backends/pyroomacoustics/simulation.py::build_room` hardcodes `ray_tracing=False, use_rand_ism=False`. `seed_package` already calls `pra.random.seed(numpy=..., libroom=...)` before simulation.
- `backends/pyroomacoustics/sidecar.py` hardcodes `method: "ism"` and `ray_tracing: False`. `materials.py` hardcodes `scattering_applied: False`.
- The T30 gate (`backends/pyroomacoustics/t30.py`, `pipeline/render_validation.py::validate_t30`) does not depend on how the RIR was produced.
- The probe from the exploration session showed the following. With `pyroomacoustics 0.10.1`, a `Room.from_corners(...).extrude(...)` room accepts `ray_tracing=True` with `max_order=3` plus `set_ray_tracing(n_rays, receiver_radius, energy_thres, time_thres, hist_bin_size)`. It produced 1.1–1.9 s RIRs with 10/10 valid T30 bands in 1.3–2.0 s per 3-microphone render.

## Goals / Non-Goals

**Goals:**
- Hybrid ISM + ray tracing selectable per experiment, for shoebox and extruded rooms alike.
- Zero impact on configurations that do not enable it: identical manifests, sidecars, resume decisions and goldens.
- Hybrid renders stay reproducible and fully described by the runtime snapshot.

**Non-Goals:**
- Choosing the mode per geometry, for example hybrid only for non-shoebox rooms. A single switch applies to every room of an experiment, so all scenes in a dataset share one simulation model.
- Randomized ISM (`use_rand_ism`), directional receivers in ray tracing (`receiver_n_directions` stays at the package value and is not exposed), and multi-threaded ray tracing.
- Matching RAVEN numerically. The measured T30 remains the label, as before.
- Fixing the output-analyzer T30 mislabeling (§9.4 of the original change) or the "MATLAB" wording in the CLI summary.

## Decisions

### 1. Nested `ray_tracing` block with an explicit `enabled` flag and no defaults

```yaml
pyroomacoustics:
  max_order: 3
  max_order_non_shoebox: 3
  air_absorption: true
  ray_tracing:
    enabled: true
    n_rays: 10000
    receiver_radius_m: 0.5
    energy_threshold: 1.0e-7
    time_threshold_s: 3.0
    histogram_bin_s: 0.004
```

- New `PyroomacousticsRayTracingConfig` (strict). When `enabled` is true, every parameter is required. When it is false, the other fields are optional and ignored. This follows the backend's existing "no hidden defaults" rule: package defaults such as `time_thres=10.0` and the `n_rays` derived from room volume would otherwise change silently with the package version.
- Field names use the repository's unit suffixes (`_m`, `_s`), and `job.py`/`simulation.py` map them to the package argument names.
- Alternative considered: a flat `simulation: ism | hybrid` enum plus top-level ray-tracing fields. It was rejected because a nested block keeps the ISM-only schema untouched and makes "absent" the obvious compatible state.

### 2. ISM order fields keep their meaning in hybrid mode

In hybrid mode `max_order` / `max_order_non_shoebox` are the image-source order of the early part. Pyroomacoustics uses `max_order` the same way. No new order field is added.

- Recommended values: about 3 for both. Validation does not enforce this, but it is documented in the example config and in the calibration results.
- Alternative considered: a separate `hybrid_ism_order`. Rejected as a duplicate meaning of the same package argument.

### 3. Omit the block from the config dump when it is absent or disabled

A wrap `model_serializer` on `PyroomacousticsConfig` removes the `ray_tracing` key unless `enabled` is true. That one dump feeds both `render.backend_parameters` (`scene_builder.py`) and plan identity (`normalized_static_config`), so ISM-only manifests and plan identity stay byte-identical. "Disabled" therefore equals "absent" (spec: *Stable manifests of ISM-only Pyroomacoustics configurations*).

- The serializer lives in `config/models.py`, which is not part of the plan's generation fingerprint. `scene_builder.py` and `config/validator.py` are part of it, so editing them would turn every existing run into a plan conflict on resume. They stay untouched.
- Because an enabled block is dumped in full, resume equivalence covers it with no extra code: any parameter change modifies the manifest.
- Alternatives considered:
  - Always dump `ray_tracing: null`. Rejected because it changes every existing Pyroomacoustics manifest and triggers plan conflicts on resume.
  - Filter the dump in `scene_builder.py`. Rejected because that file is fingerprinted, with the effect described above.

### 4. Worker re-validates and stays single-source-of-truth

- `job.py::_parameters` validates `ray_tracing` when it is present: `enabled` is a strict bool, and the five parameters pass type and range checks with finite floats. A malformed block becomes `InvalidRenderInput` → `invalid_input`.
- `IsmParameters` gains an optional `ray_tracing: RayTracingParameters | None` (dataclass). `build_room` passes `ray_tracing=parameters.ray_tracing is not None` and, when it is set, calls `room.set_ray_tracing(...)` before sources and microphones are added.
- `use_rand_ism` stays False.

### 5. Provenance fields

- In `sidecar.py`, `method` is `"ism_ray_tracing_hybrid"` or `"ism"`, and `ray_tracing` is a bool.
- New `ray_tracing_parameters`: the five values under their config names, or `null`.
- `materials.py` receives the mode and sets `scattering_applied` accordingly. The scattering coefficients already passed to `pra.Material` are what ray tracing uses, so no conversion changes.
- `t30_method` and the reverberation descriptor do not change.

### 6. Determinism relies on the existing package seeding

`seed_package` already seeds both numpy and libroom state. Pyroomacoustics ray tracing draws from libroom's generator, so seeding before `build_room` covers it. This is a verification task, not an assumption: if cross-process repeat hashes differ, the change blocks. The task fails explicitly and the mode is not shipped as deterministic.

### 7. Calibration instead of a guessed default

The fondef config takes the probe's parameter values. A benchmark (adapting `benchmarks/calibrate_ism_orders.py` from the archived change) then measures, for shoebox, trapezoid and L-shape rooms:
- the T30 rejection rate;
- worker wall time;
- RIR length;
- measured T30 against the Sabine bin.

It does this at an `n_rays` sweep (e.g. 5 000 / 10 000 / 20 000) and ISM order 2–4. The results are recorded in this change's `verification.md`, and the example config is adjusted to the chosen point.

## Risks / Trade-offs

- [Ray-tracing determinism across processes is not guaranteed by the package documentation] → Task 4.3 checks SHA-256 equality across two worker processes. On failure the change stops before the config switch, rather than weakening the determinism requirement.
- [Longer RIRs (up to `time_threshold_s`) raise worker memory and convolution time, and `trim_tail` behavior differs] → Calibration records wall time and RIR length. `time_threshold_s` is explicit, so the user bounds it.
- [Late-tail inter-microphone coherence: ray tracing builds each microphone's tail from its own histogram with independent noise, so channels 5 cm apart can be less coherent than in a real diffuse field] → Recorded as a known limitation in `verification.md`. Early ISM reflections and the direct path keep exact inter-channel delays, and the existing inter-microphone delay requirement is tested in anechoic or ISM conditions.
- [`receiver_radius_m` larger than the microphone–wall distance biases the histogram] → The receiver sampling margin (0.5 m in the fondef config) currently matches the probe radius. The design documents the relationship and leaves validation for later, because the margin is per-axis and per-geometry.
- [Measured T30 still differs from the Sabine bin, so stratification by estimated RT30 drifts from the measured distribution] → This is unchanged behavior, since the measured T30 is the label. Calibration reports the drift.
- [Mixing hybrid and ISM-only runs in one analysis] → The sidecar `method` distinguishes them, and resume never reuses across modes.

## Migration Plan

- No migration for existing runs or configs: the block is opt-in, and absent means today's behavior.
- To switch an experiment, add the block and use a new `run_name` or let resume reject the previous variants as non-equivalent. The existing overwrite protection applies.
- Rollback: remove the block from the config. Code rollback leaves ISM-only behavior untouched.

## Open Questions

- Final `n_rays` and ISM order for the fondef config: decided by the calibration task and recorded there. The specs and tasks do not depend on the values.
