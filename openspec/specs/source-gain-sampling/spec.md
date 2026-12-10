# source-gain-sampling Specification

## Purpose

Define how static scene sampling picks each source's gain: per event type when a source type sets its own range, otherwise from the global range. The sampled gain is consumed unchanged by the RAVEN and Pyroomacoustics backends.

## Requirements

### Requirement: Optional per-event-type gain range

Each `source_sampling.source_types[]` entry SHALL accept an optional `gain_db` object with numeric `min` and `max`. The global `source_sampling.gain_db` range SHALL remain required. A configuration without per-type ranges SHALL be accepted exactly as before.

#### Scenario: Source type with its own range
- **WHEN** a source type declares `gain_db: {min: -9.0, max: -5.0}`
- **THEN** configuration loading succeeds and the global `source_sampling.gain_db` is still required

#### Scenario: Existing configuration without per-type ranges
- **WHEN** a configuration that was valid before this change is loaded
- **THEN** it loads and validates without changes

#### Scenario: Unknown key inside the range
- **WHEN** a source type declares `gain_db: {min: -6.0, max: 0.0, mean: -3.0}`
- **THEN** configuration loading fails, naming the unexpected field

### Requirement: Per-type gain range validation

Configuration validation SHALL reject a per-type `gain_db` whose `min` is greater than its `max`, or whose bounds are not finite. It SHALL do so before any scene is planned or rendered, with an error naming `source_sampling.source_types[<index>].gain_db` and the event type. Validation of the global `source_sampling.gain_db` SHALL keep its current rules.

#### Scenario: Inverted range
- **WHEN** the source type `kettle` declares `gain_db: {min: -4.0, max: -8.0}`
- **THEN** validation fails before planning, and the error names the field path of that source type and `kettle`

#### Scenario: Non-finite bound
- **WHEN** a source type declares `gain_db.max: .inf`
- **THEN** validation fails before planning, naming the per-type `gain_db` field

#### Scenario: Degenerate fixed gain
- **WHEN** a source type declares `gain_db: {min: -6.0, max: -6.0}`
- **THEN** validation succeeds and every source of that type receives `gain_db: -6.0`

### Requirement: Effective gain range per source

The sampler SHALL draw each source's `gain_db` uniformly from its source type's `gain_db` range when that type declares one, and from the global `source_sampling.gain_db` otherwise. The gain SHALL be drawn exactly once per placed source, at the same point in the random sequence as before this change.

#### Scenario: Mixed configuration
- **WHEN** `speech` declares no range, the global range is `{min: -3.0, max: 0.0}`, and `pouring_water` declares `{min: 2.0, max: 6.0}`
- **THEN** every `speech` source in the scene manifests has a `gain_db` in [−3, 0], and every `pouring_water` source has a `gain_db` in [2, 6]

#### Scenario: Positive gain is allowed
- **WHEN** a source type range has a positive `max`
- **THEN** sampled gains above 0 dB are written to the manifest unchanged, and backend output is still limited only by the existing 0.999 peak guards

### Requirement: Unchanged manifests without per-type ranges

For a configuration with no per-type `gain_db`, scene and runtime manifests SHALL be byte-identical in content to those produced before this change for the same seed and catalogs, for both backends. The normalized configuration used for static plan identity SHALL also be identical.

#### Scenario: Re-planning an existing experiment
- **WHEN** an experiment without per-type ranges is planned with the same seed before and after this change
- **THEN** every scene manifest is identical, and the normalized plan configuration does not contain per-type `gain_db` keys

#### Scenario: Plan in progress across the generator change
- **WHEN** a plan written before this change is inspected after the sampler or validator implementation changed
- **THEN** the existing explicit generator-contract conflict behavior applies, with no silent reuse

### Requirement: Per-type range in plan identity

When any source type declares `gain_db`, the static plan identity SHALL include that range. Changing, adding or removing a per-type range SHALL be treated as a configuration change, under the existing plan-compatibility rules.

#### Scenario: Range edited between runs
- **WHEN** a run is resumed after the `kettle` range changed from `{min: -9, max: -5}` to `{min: -12, max: -8}`
- **THEN** the plan is reported incompatible with the stored plan, as for any other functional configuration change

### Requirement: Backends apply the sampled gain unchanged

The RAVEN and Pyroomacoustics backends SHALL apply each source's manifest `gain_db` as `10^(gain_db/20)` after peak-normalizing the source to 0.99, whatever range it was drawn from. Each `summary.sources[].gain_db` in the render metadata SHALL equal the manifest value.

#### Scenario: Pyroomacoustics render with per-type gains
- **WHEN** a scene with a `speech` source at −1.5 dB and a `kettle` source at −7.0 dB is rendered with `render.backend: pyroomacoustics`
- **THEN** the sidecar `summary.sources` records `gain_db` −1.5 and −7.0 for those sources, and the existing render validation accepts the output

#### Scenario: RAVEN render with per-type gains
- **WHEN** the same scene manifest is rendered with `render.backend: raven`
- **THEN** the RAVEN render metadata `summary.sources` records the same `gain_db` values, and the existing render validation accepts the output
