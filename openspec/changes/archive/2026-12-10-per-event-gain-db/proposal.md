# Proposal

## Why

Source gain is sampled from a single global range, `source_sampling.gain_db`, for every source regardless of its event type. Both backends peak-normalize every dry source to 0.99 before applying that gain: Pyroomacoustics in `synthesis.prepare_source` and RAVEN in `prepare_receiver_source_audio.m`. So the speech-to-interferer level in a mixture is decided by the content of each recording, not by the experiment design.

The run `circular_array_fondef_42` shows the effect. After normalization, the median active level relative to speech is:

| event type | level vs. speech |
|---|---|
| kettle | +2.2 dB |
| vacuum_cleaner | +1.2 dB |
| bable | +1.1 dB |
| pouring_water | −9.0 dB |

The global gain range of −3 to 0 dB cannot correct these offsets. Rescaling the asset files does not help either, because the peak normalization undoes it. Today no configuration controls the signal-to-interferer ratio per event type.

## What Changes

- Each `source_sampling.source_types[]` entry accepts an optional `gain_db: {min, max}` range. When present, every source of that event type samples its gain from it instead of from the global range.
- `source_sampling.gain_db` stays required and remains the fallback for source types that omit their own range. Existing configurations are valid unchanged.
- A per-type range is validated like the global one: both bounds are finite and `min` is not greater than `max`. Errors name the field path (`source_sampling.source_types[<i>].gain_db`).
- The gain is still drawn once per source, at the same position in the random sequence, so a configuration without per-type ranges produces byte-identical scene and runtime manifests.
- The static plan identity omits the per-type field when it is absent, so the normalized configuration of existing experiments keeps its identity. The usual generator-contract check still flags changes to `sampler.py` and `config/validator.py` as an explicit plan conflict for plans in progress.
- Backends are not changed. Both already apply each source's manifest `gain_db` after the 0.99 peak normalization and record it in `summary.sources[].gain_db`. Verification covers both backends.
- No new manifest fields. The gain actually applied is already recorded per source. The range it came from can be traced through the experiment configuration.
- Documentation and examples describe the new field. `configs/experiments/circular_array_fondef.yml` gets per-type ranges as a calibrated example.

## Capabilities

### New Capabilities
- `source-gain-sampling`: how source gains are configured, validated and sampled per event type, plus the guarantees that existing configurations keep their manifests and plan identity unchanged. It covers both render backends, which consume the sampled gain unchanged.

### Modified Capabilities
<!-- none: render-backend-selection and pyroomacoustics-render-backend already
     require the backend to apply the manifest gain_db; their requirements do not change. -->

## Impact

- `apps/orchestrator/src/acoustic_orchestrator/config/models.py`: optional `gain_db: GainRangeConfig | None` on `SourceTypeConfig`.
- `config/validator.py`: range validation for each source type.
- `experiment/sampler.py`: `_sample_sources` resolves the effective range per source type.
- `pipeline/static_plan.py`: `normalized_static_config` drops `gain_db: null` from source types.
- No changes to the backends (`backends/pyroomacoustics/*`, `apps/matlab/core/*`). Only their tests or verification may be touched.
- Docs: `docs/architecture/contracts.md` (config section) and `apps/orchestrator/examples/example_config.yml`.
- Config: `configs/experiments/circular_array_fondef.yml`.
