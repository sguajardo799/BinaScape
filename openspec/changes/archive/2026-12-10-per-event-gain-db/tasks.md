# Tasks

## 1. Configuration (orchestrator `config/`)

- [x] 1.1 Add `gain_db: GainRangeConfig | None = None` to `SourceTypeConfig` in `config/models.py`. Verify that `test_validator.py` and `test_circular_array_config.py` still pass unchanged.
- [x] 1.2 In `config/validator.py`, validate each source type that declares a `gain_db`:
  - reuse `_validate_range` with the field name `source_sampling.source_types[<i>].gain_db` plus the event type;
  - reject non-finite bounds;
  - keep the global `source_sampling.gain_db` checks unchanged.
- [x] 1.3 Add tests to `test_validator.py` for these spec scenarios:
  - "Source type with its own range";
  - "Unknown key inside the range" (`mean`);
  - "Inverted range" (the error names the index and `kettle`);
  - "Non-finite bound" (`.inf`);
  - "Degenerate fixed gain".

  Verify they pass.

## 2. Sampling (orchestrator `experiment/sampler.py`)

- [x] 2.1 In `_sample_sources`, resolve `source_type.gain_db or config.source_sampling.gain_db`. Keep a single `_uniform` draw per placed source at the same position in the random sequence (design decision 2).
- [x] 2.2 Add a test in `test_sampler_audio.py` (or the sampler test module that already builds multi-type configs) for "Mixed configuration". Generate ≥ 50 scenes and assert that every `speech` gain is in [−3, 0] and every `pouring_water` gain is in [2, 6]. Add a "Degenerate fixed gain" sampling test that asserts an exact −6.0.
- [x] 2.3 Add a test for "Re-planning an existing experiment": with a fixed seed, a configuration without per-type ranges yields scene manifests identical to a stored reference, or to the manifests generated from the same config with `gain_db` explicitly `None` on every type. Also assert that positions, audio choices and start times are unchanged when only one type gets a range (only that type's gains differ).

## 3. Plan identity (orchestrator `pipeline/static_plan.py`)

- [x] 3.1 In `normalized_static_config`, remove `gain_db` from each `source_sampling.source_types[]` entry when it is `null`.
- [x] 3.2 Extend `test_static_plan.py`:
  - the normalized config of an existing config has no per-type `gain_db` key and equals the pre-change normalization;
  - editing a per-type range makes the plan incompatible ("Range edited between runs").

  Verify that the existing plan tests and the RAVEN goldens (`test_raven_golden.py`) pass unchanged.

## 4. Backend verification (no backend code changes)

- [x] 4.1 Pyroomacoustics: add a test in `test_pra_e2e.py` (or `test_pra_pipeline.py`) that renders a two-source scene with distinct per-type gains, e.g. `speech` −1.5 dB and `kettle` −7.0 dB. Assert that the sidecar `summary.sources[].gain_db` equals the manifest values and that `render_validation` accepts the output.
- [x] 4.2 RAVEN: confirm that the MATLAB tests `test_build_sources_from_config.m` and `test_build_static_source_summary.m` pass. Then, where MATLAB/RAVEN is available, run `render-static` on a 2-scene RAVEN config with per-type gains in a scratch output directory, and check that `summary.sources[].gain_db` matches the scene manifests. If RAVEN is not available, record that in the change notes instead of skipping silently.
- [x] 4.3 Confirm with `git diff --stat` that no file under `backends/pyroomacoustics/` or `apps/matlab/core/` changed.

## 5. Documentation and experiment configuration

- [x] 5.1 Document `source_types[].gain_db` in `docs/architecture/contracts.md` (config section): fallback to the global range, its validation, its relation to the 0.99 peak normalization, and the positive-gain and guard note. Add a commented example to `apps/orchestrator/examples/example_config.yml`.
- [x] 5.2 Add the per-type ranges from design decision 7 to `configs/experiments/circular_array_fondef.yml`, with a comment that gives the measured offsets and target SIR. Verify that config validation accepts it (`uv run python -m acoustic_orchestrator` validation command).
- [x] 5.3 Save the level-measurement script used for the calibration as `openspec/changes/per-event-gain-db/benchmarks/measure_event_levels.py` and note its output in `verification.md`.

## 6. Verification

- [x] 6.1 Run the orchestrator test suites, one suite at a time (see the note on the flaky `test_circuit_reset`), and `mypy` on the changed modules. All must pass.
- [x] 6.2 Run `render-static` with the Pyroomacoustics backend on a copy of the fondef config reduced to 20 scenes, in a scratch output directory. Measure the per-scene dry SIR from the manifests (gain plus measured event level) and record in `verification.md` that the median per interferer type is about +3 dB.
- [x] 6.3 Run `openspec validate per-event-gain-db --strict`.
