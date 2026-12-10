# Design

## Context

See proposal.md (Why) for the motivation. The facts below shape the approach.

- **Where the gain is drawn.** `source_sampling.gain_db` is the only gain range. `experiment/sampler.py::_sample_sources` draws it once per placed source with `_uniform(rng, min, max)`, i.e. a single `rng.uniform` call. The value is written to the scene manifest as `sources[].gain_db` and copied into the runtime manifest by `scene_builder.py`.
- **How the backends use it.** Both backends apply the manifest value and never look at the range:
  - Pyroomacoustics: `synthesis.prepare_source` normalizes the peak to 0.99, then multiplies by `10^(gain_db/20)`.
  - RAVEN: `prepare_receiver_source_audio.m` uses `normalize_audio_peak(…, 0.99) * 10^(gain_db/20)`.
  - Both report the value in `summary.sources[].gain_db`.
  - `pipeline/render_validation.py` already checks that this reported value matches the manifest.
- **Strict config models.** Config models forbid extra keys (`StrictConfigModel`, `extra="forbid"`), so no existing configuration can contain `source_types[].gain_db`.
- **Plan identity.** `pipeline/static_plan.py::normalized_static_config` derives plan identity from `config.model_dump(mode="json")`. It already drops new optional fields at their defaults (`render.backend`, `pyroomacoustics`, `subject_pairing`) so older configurations keep their identity.
- **Generator contract.** `_generation_contract` hashes `sampler.py` and `config/validator.py`. Editing either file is reported as an explicit plan conflict for plans in progress; this is existing behavior.

## Goals / Non-Goals

**Goals:**
- Control the gain range per event type, with the global range as the fallback.
- Bit-identical scene and runtime manifests, and identical plan identity, for configurations that do not use the new field. This is checked against both RAVEN and Pyroomacoustics configurations.
- No backend code changes.

**Non-Goals:**
- Level calibration by measured loudness or a target SIR. Gains stay relative to the 0.99-peak-normalized source, as today.
- Changing the 0.99 source peak normalization or the 0.999 mix guards, including the unrecorded first mix guard found in `circular_array_fondef_42`, which is a separate issue.
- Per-type `start_time_s` or other per-type overrides.
- Recording the effective gain range in manifests or render metadata.

## Decisions

1. **Optional `gain_db: GainRangeConfig | None = None` on `SourceTypeConfig`, reusing the existing range model.**
   - This mirrors how `orientation_strategy` already overrides `default_orientation_strategy` per source type, and the YAML shape stays literal.
   - Alternative rejected: a separate `source_sampling.gain_db_by_event: {event_type: range}` map. It duplicates the event-type keys, can drift from `source_types`, and needs its own validation for unknown event types.

2. **Resolve the range at the draw site, with a single draw:** `gain_range = source_type.gain_db or config.source_sampling.gain_db`, then call `_uniform` exactly as today.
   - Only the bounds change, and `rng.uniform` consumes one value from the random sequence whatever its bounds. So the random sequence, and every later sampled value, is unchanged when no type overrides the range.
   - With overrides, only those sources' gains change; positions and other draws stay aligned.
   - Alternative rejected: drawing a normalized value and then scaling it. It gives the same result but changes the code shape for no benefit.

3. **Keep the global `source_sampling.gain_db` required.**
   - This preserves compatibility and gives a single fallback.
   - Alternative rejected: making it optional when every type defines its own range. That adds a conditional validation rule for little benefit.

4. **Validation in `config/validator.py`.**
   - For each source type with a range, reuse `_validate_range` with the field name `source_sampling.source_types[<i>].gain_db (<event_type>)`.
   - Add a finiteness check for the per-type bounds only. The global range keeps its current rules, so existing behavior does not change.

5. **Plan identity.**
   - In `normalized_static_config`, drop `gain_db` from each `source_sampling.source_types[]` entry when it is `null`, following the existing "omit at default" pattern.
   - When it is present, it remains part of the identity, so editing a range is a functional config change.

6. **Backends are untouched, but verified on both.**
   - Pyroomacoustics: an orchestrator-level e2e or integration test renders a two-source scene with per-type gains and checks the sidecar values.
   - RAVEN: verified through the existing MATLAB summary tests (`test_build_static_source_summary.m`) plus one render run with distinct per-type gains, where RAVEN is available. RAVEN needs MATLAB and the RAVEN license, so its verification is a manual or CI-optional task, not a unit test.

7. **Example calibration for `circular_array_fondef.yml`.**
   - Measured active level relative to speech after 0.99 normalization: kettle +2.2 dB, vacuum_cleaner +1.2 dB, bable +1.1 dB, pouring_water −9.0 dB.
   - Global range (speech): `{-3, 0}`.
   - Per-type ranges:
     - kettle: `{-9, -5}`
     - vacuum_cleaner: `{-8, -4}`
     - bable: `{-8, -4}`
     - pouring_water: `{2, 6}`
   - This puts the median dry SIR at about +3 dB for every interferer, with roughly ±4 dB of spread.
   - The values go into the config file only. They are documented as example values, not as a spec requirement.

## Risks / Trade-offs

- [Positive per-type gains push mixes over the 0.999 guard more often] → The behavior already exists (the global range accepts positive values). The guard scales the whole mix linearly and keeps SIR and inter-channel cues. Document it next to the example.
- [Plans in progress are flagged as conflicting after the upgrade, because `sampler.py` and `validator.py` hashes change] → This is existing, specified behavior (`render-backend-selection`: generator-contract changes give an explicit conflict). Finish or re-plan runs before upgrading.
- [Gain ranges are relative to peak normalization, so the same range gives different loudness for recordings with different crest factors] → Out of scope. The analysis script used for the calibration stays documented so ranges can be recalibrated when the asset pools change.
- [The RAVEN path cannot be exercised in CI without MATLAB] → The backend code does not change. The MATLAB unit tests already cover `gain_db` pass-through. A manual RAVEN render is a listed verification task.

## Migration Plan

- No migration is required. Existing configurations remain valid and produce identical manifests.
- To adopt the feature, add `gain_db` to the source types that need it and start a new run, or accept the plan-incompatibility report on resume.
- Rollback: remove the per-type `gain_db` keys. The configuration returns to the global-range behavior and its previous plan identity.
