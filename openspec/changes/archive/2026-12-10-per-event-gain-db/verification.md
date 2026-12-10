# Verification: per-event-gain-db

Date: 2026-12-10. Branch `feat/per-event-gain-db`, based on `origin/develop` (22a4974).

## Calibration source (task 5.3)

`benchmarks/measure_event_levels.py <run_root>` was run on `outputs/circular_array_fondef_42`, a 1000-scene run that used only the global range of −3 to 0 dB. It measures the median "active" level of each event type after the 0.99 peak normalization that both backends apply:

| event type | files | active level (median) | vs. speech |
|---|---|---|---|
| speech | 968 | −15.8 dBFS | — |
| kettle | 67 | −13.6 dBFS | +2.2 dB |
| vacuum_cleaner | 47 | −14.5 dBFS | +1.2 dB |
| bable | 34 | −14.6 dBFS | +1.1 dB |
| pouring_water | 36 | −24.8 dBFS | −9.0 dB |

From these offsets, design decision 7 sets the per-type ranges:

| event type | range |
|---|---|
| speech (global) | −3 to 0 dB |
| kettle | −9 to −5 dB |
| vacuum_cleaner | −8 to −4 dB |
| bable | −8 to −4 dB |
| pouring_water | +2 to +6 dB |

## Compatibility

- **Manifests unchanged against `develop`.** Manifests were generated from a 30-scene copy of `circular_array_fondef.yml`, before the per-type ranges were added. One copy ran with `develop` code (a worktree on `PYTHONPATH`) and one with this branch. All 30 scene manifests are byte-identical after normalizing the output root.
- **Plan files.** In `static_plan.json`, the normalized `config` differs only in `outputs`, because of the output root. The contract differs only in the `generation.implementation` hashes of `sampler.py` and `config/validator.py`, which is the expected explicit generator-contract conflict.
- **Random sequence.** With the per-type ranges set, a 1000-scene `generate-manifests` produces the same source composition as `circular_array_fondef_42`: 78 kettle, 81 pouring_water, 67 vacuum_cleaner and 67 bable sources. Only gains change, as the design intends.
- **Test.** `test_override_equal_to_global_range_keeps_manifests_identical` checks that a per-type range equal to the global one consumes the RNG exactly like the global path.

## Tests (tasks 1.3, 2.2, 2.3, 3.2, 4.1, 6.1)

- `tests/test_source_gain_sampling.py`: 17 tests, all passed. They cover configuration, validation, sampling, alignment of the random sequence, normalized plan identity, and plan conflicts when a range is changed, added or removed.
- `tests/test_pra_e2e.py::test_render_static_applies_per_event_gain_ranges` passed. It runs `render-static` with Pyroomacoustics, speech at −1.5 dB and kettle at −7.0 dB. The sidecar `summary.sources[].gain_db` equals the manifest, and the variant is validated.
- **Full orchestrator suite:** 1561 passed, 1 skipped, 1 failed. The failure was `test_circuit_reset.py::test_renewal_inspection_reports_plan_without_writes`, a known flake when the full suite runs. Run alone, `test_circuit_reset.py` passed 35/35.
- `test_static_plan.py`, `test_raven_golden.py`, `test_validator.py` and `test_circular_array_config.py` passed unchanged (203 tests).
- **mypy on the changed modules:** the same 3 errors as on `develop` (`models.py` default_factory, two in `validator.py`). No new errors.

## Backends (tasks 4.2, 4.3)

- No file under `backends/pyroomacoustics/` or `apps/matlab/core/` changed (`git diff --stat` is empty).
- **MATLAB unit tests** (R2026b): `test_build_sources_from_config.m`, `test_build_static_source_summary.m` and `test_prepare_receiver_source_audio.m` passed 12/12.
- **RAVEN render.** `render-static` ran on a 2-scene copy of `circular_array_only.yml` with speech in the global range (fixed at −1.5 dB) and kettle with its own range (fixed at −7.0 dB). Both variants completed and were validated, with `summary.render_backend: "RAVEN + ITA"`. For both scenes, `summary.sources[].gain_db` was {src_0001: −1.5, src_0002: −7.0}, matching the scene manifests.

## Experiment run (task 6.2)

**Pyroomacoustics render, 20 scenes.** `render-static` ran on a 20-scene copy of `circular_array_fondef.yml` with the per-type ranges, in hybrid ray-tracing mode with 6 workers:
- 20 of 20 variants completed and were validated;
- in 0 scenes did the sidecar gains differ from the manifest;
- the 20 scenes contain only 3 kettle and 2 vacuum_cleaner sources, with median dry SIR of +2.1 and +2.5 dB.

**Dry SIR over 1000 generated scenes.** Because 20 scenes give too few interferers, the per-type dry SIR was also measured on the 1000 scenes generated from the same configuration. SIR is computed as (speech gain + speech file active level) − (interferer gain + interferer file active level):

| interferer | n | median | p10 | p90 |
|---|---|---|---|---|
| kettle | 78 | +3.1 dB | −1.2 | +7.3 |
| pouring_water | 81 | +4.1 dB | −2.7 | +8.5 |
| vacuum_cleaner | 67 | +4.3 dB | +0.2 | +7.6 |
| bable | 67 | +3.9 dB | −0.1 | +6.5 |

Every interferer now sits around +3 to +4 dB below speech. Before, kettle, vacuum_cleaner and bable were about +1 to +2 dB above speech and pouring_water about 9 dB below it. The SIR is slightly above the +3 dB target because the files actually drawn are a little quieter than the median of their pool.

## Notes

- `configs/experiments/circular_array_fondef.yml` is git-ignored (`/configs/experiments/*`), so its per-type ranges exist only in the local working copy. The config validates.
