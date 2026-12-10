# Verification — pyroomacoustics-hybrid-ray-tracing

Host: Windows 11, 16 logical CPUs, Python venv from the repository, `pyroomacoustics 0.10.1`.

## 2.1 ISM-only manifests unchanged

Manifests and plan were generated with `generate-manifests` for a copy of
`configs/experiments/circular_array_pyroomacoustics.yml` (4 scenes, absolute asset paths, scratch output root). The same copy was run twice: once with the `develop` sources, from a temporary git worktree placed first on `PYTHONPATH` (the import was verified to resolve there), and once with this branch. `diff -r` over the two output trees (scene and runtime manifests, `static_plan.json`, indexes) found no difference.

The `ray_tracing` key is omitted by a wrap serializer in `config/models.py`. That file is not part of the plan's generation fingerprint, while `scene_builder.py` and `config/validator.py` are. So existing runs keep their plan identity and resume without a contract conflict (design decision 3).

## 4.3 Determinism

`test_pra_worker.py::test_two_hybrid_worker_processes_are_byte_identical` renders the same hybrid snapshot (order 3, 2000 rays, air absorption) in two separate worker processes. The WAV SHA-256 hashes are equal and the sidecars are equal JSON. `test_hybrid_seed_changes_stochastic_tail` shows that seeds 42 and 43 give different WAVs, with no background noise, so the difference comes from the ray-traced tail. The existing `seed_package` seeding of numpy and libroom covers ray tracing; no extra seeding was needed.

## 4.x Observations made while writing the tests

- The package quantizes `hist_bin_size` to whole samples: 0.004 s at 44.1 kHz becomes 176/44100 = 0.003991 s. The sidecar records the configured value, as the spec requires (the runtime manifest value). The test asserts the quantized value within one sample.
- Direct-path timing under hybrid simulation holds within ±1 sample (`test_direct_path_arrival_under_hybrid_simulation`).
  - A first draft placed source and microphone at mid-height and at equal wall distance. Four image paths (wall × floor, wall × ceiling) coincided at 4.5 m and their sum exceeded the direct peak, with ray tracing off as well as on. This is a property of the test geometry, not of the hybrid mode. The test uses asymmetric positions and documents why.
- Every hybrid and ISM RIR starts with a small non-zero offset (about −2.7e-3 at sample 0). It comes from the package's RIR high-pass/fractional-delay processing, is present in ISM-only renders too, and is not introduced by this change.

## 5.1 Calibration

Harness: `benchmarks/calibrate_hybrid.py`. It uses the real pipeline:
- the sampler with Sabine RT30 stratification from 0.2 to 0.9 s;
- treatments;
- the canonical T30 gate with resampling;
- real worker subprocesses with 8 workers.

The base is `configs/experiments/circular_array_fondef.yml`, with the real material catalog and event audio, 1–2 sources and 5 s scenes. Each run fixes one geometry, with `ray_tracing` set to `receiver_radius_m 0.5, energy_threshold 1e-7, time_threshold_s 3.0, histogram_bin_s 0.004`, and covers 10 scenes. The seed is the same in every run, so scene *k* is the same room in every point of one geometry. Raw results are in `benchmarks/results_2026-12-10.json`.

| geometry | order | n_rays | accepted / 10 | T30 rejections | valid-band rate | worker wall median / max (s) | RIR length median / max (s) | measured T30 / Sabine, median [min, max] |
|---|---|---|---|---|---|---|---|---|
| shoebox | 2 | 5 000 | 10 | 0 | 100 % | 5.0 / 9.4 | 1.13 / 2.13 | 1.05 [0.71, 1.46] |
| shoebox | 3 | 5 000 | 10 | 0 | 100 % | 5.2 / 9.7 | 1.13 / 2.13 | 1.05 [0.71, 1.47] |
| shoebox | 3 | 10 000 | 10 | 0 | 100 % | 5.9 / 11.0 | 1.22 / 2.32 | 1.03 [0.69, 1.42] |
| shoebox | 3 | 20 000 | 10 | 0 | 100 % | 6.4 / 13.4 | 1.22 / 2.32 | 1.04 [0.71, 1.40] |
| shoebox | 4 | 20 000 | 10 | 0 | 100 % | 6.9 / 13.8 | 1.22 / 2.32 | 1.05 [0.70, 1.41] |
| trapezoid | 2 | 5 000 | 10 | 0 | 100 % | 6.9 / 9.6 | 0.99 / 1.83 | 0.95 [0.68, 1.18] |
| trapezoid | 3 | 5 000 | 10 | 0 | 100 % | 7.0 / 9.7 | 0.99 / 1.83 | 0.95 [0.69, 1.19] |
| trapezoid | 3 | 10 000 | 10 | 0 | 100 % | 8.3 / 10.7 | 1.12 / 1.74 | 0.94 [0.69, 1.19] |
| trapezoid | 3 | 20 000 | 10 | 0 | 100 % | 10.3 / 14.1 | 1.07 / 1.74 | 0.96 [0.72, 1.18] |
| trapezoid | 4 | 20 000 | 10 | 0 | 100 % | 10.3 / 14.6 | 1.07 / 1.74 | 0.96 [0.73, 1.18] |
| l_shape | 2 | 5 000 | 10 | 0 | 100 % | 7.1 / 11.6 | 1.12 / 2.06 | 1.10 [0.86, 1.24] |
| l_shape | 3 | 5 000 | 10 | 0 | 100 % | 7.9 / 12.8 | 1.12 / 2.06 | 1.10 [0.85, 1.24] |
| l_shape | 3 | 10 000 | 10 | 0 | 100 % | 9.0 / 15.7 | 1.08 / 1.96 | 1.10 [0.84, 1.27] |
| l_shape | 3 | 20 000 | 10 | 0 | 100 % | 13.5 / 24.6 | 1.14 / 2.22 | 1.11 [0.84, 1.27] |
| l_shape | 4 | 20 000 | 10 | 0 | 100 % | 11.0 / 20.2 | 1.14 / 2.22 | 1.12 [0.84, 1.27] |

The remaining points (order 2/4 × 10 000, order 2 × 20 000 and order 4 × 5 000) are in the JSON. They follow the same pattern: **all 27 points accepted 10/10 scenes with zero T30 rejections.** For comparison, the ISM-only backend rejected 98.7–100 % of L-shape attempts at orders 6–10 (archived §7.7), and the run `circular_array_fondef_42` lost 67/100 scenes, all of them trapezoid or L-shape.

Stability of each scene's T30, relative to order 4 with 20 000 rays (same rooms):

| geometry | order 3, 5 000 rays | order 3, 10 000 rays | order 3, 20 000 rays |
|---|---|---|---|
| shoebox | mean 1.4 %, max 4.4 % | mean 1.4 %, max 2.2 % | mean 0.2 %, max 0.6 % |
| trapezoid | mean 1.4 %, max 6.5 % | mean 1.6 %, max 5.2 % | mean 0.4 %, max 2.6 % |
| l_shape | mean 1.3 %, max 2.6 % | mean 1.3 %, max 2.5 % | mean 0.1 %, max 0.4 % |

Findings:
1. The ISM order (2–4) has almost no effect on the late decay: order 3 against order 4 at 20 000 rays differs by ≤ 0.4 %. It only shapes the early reflections.
2. The ray count governs the stochastic spread of the tail: about 1.5 % mean variation at 5 000–10 000 rays. Cost grows with rays, most visibly in L-shapes (median 7.9 s → 9.0 s → 13.5 s).
3. In the median, measured T30 tracks the Sabine estimate (0.94–1.12) for every geometry. The per-scene spread (0.69–1.47) is larger than the ray noise. It comes from non-uniform absorption: Sabine assumes a diffuse field. The measured T30 remains the label, and stratification by the Sabine bin drifts by that spread.

**Chosen operating point: `max_order = max_order_non_shoebox = 3`, `n_rays = 10000`**, plus the parameters above. Reasons:
- It is equivalent to the reference within ~1.5 % on average.
- It is about 33 % cheaper than 20 000 rays on L-shapes.
- Order 3 is the conventional hybrid split.
- Order 2 saves no meaningful time.

Batch elapsed for 10 scenes with 8 workers is 16–22 s.

## 5.3 / 5.4 Experiment configuration and end-to-end run

`configs/experiments/circular_array_fondef.yml` now uses `max_order: 3`, `max_order_non_shoebox: 3` and an enabled `ray_tracing` block with the chosen point. `load_config` and `validate_config` accept it. The file is local-only: `/configs/experiments/*` is git-ignored. The tracked example `circular_array_pyroomacoustics.yml` stays ISM-only on purpose, because its manifests must not change (§2.1).

`render-static` was run on a copy of that config reduced to 10 scenes, with absolute asset paths and a scratch output root:

- **Geometries:** 5 trapezoid, 3 shoebox and 2 L-shape.
- **Scenes:** 10 planned, 10 completed, 0 failed, 0 retries, `muestreo_fallidos=[]`. Elapsed: 22 s.
- **Renders:** each of the 10 worker invocations was accepted on its first attempt. All sidecars have `method: ism_ray_tracing_hybrid` and 10/10 valid bands, with mean T30 from 0.16 to 0.85 s.
- **Parallelism:** `invocation.json` timestamps show up to 4 concurrent workers (`num_workers: 4`).

The same configuration with ISM only (`circular_array_fondef_42` before this change) completed 33/100 scenes, with 810 invocations, an average concurrency of 1.86, and no worker running for ~40 % of the wall time. The idle time came from serial T30 resampling inside scenes that were doomed to fail.

## Known limitations

- **Late-tail inter-microphone coherence.** The ray-traced tail of each microphone is synthesized from its own energy histogram with independent noise. For the 5 cm array, the late reverberation is therefore less coherent between channels than in a physical diffuse field. Direct path and early ISM reflections keep exact inter-channel delays. This matters for methods that exploit late-field coherence, such as some dereverberation and diffuse-noise models.
- **`receiver_radius_m` against the receiver margin.** The histogram uses a 0.5 m receiver sphere. The fondef config keeps the receiver ≥ 0.5 m from walls in x/z only (`margin_m: {x: 0.5, y: 0.0, z: 0.5}`), and the receiver height is 1.5–1.6 m in rooms 2.1–3.0 m high, so the sphere can touch the ceiling in low rooms. This is not validated (design, Risks). The measured T30 is unaffected in the calibration above.
- **T30 against Sabine drift.** See finding 3: the Sabine RT30 bin used for stratification is not the measured T30. Datasets should use the measured `t30_s` from the sidecar.
- **Not equivalent to RAVEN.** Same model family (image sources plus stochastic tail), different implementation, scattering model and receiver model. No numerical equivalence is claimed.
