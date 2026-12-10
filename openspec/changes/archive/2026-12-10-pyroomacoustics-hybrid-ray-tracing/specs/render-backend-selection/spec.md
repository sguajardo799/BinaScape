# Spec Delta

## ADDED Requirements

### Requirement: Optional hybrid ray-tracing parameters
The `pyroomacoustics` block SHALL accept an optional `ray_tracing` block with boolean `enabled`. When `enabled` is true, it SHALL require `n_rays` (integer ≥ 1), `receiver_radius_m` (> 0), `energy_threshold` (in (0, 1)), `time_threshold_s` (> 0) and `histogram_bin_s` (> 0), all finite, with no hidden defaults. Unknown fields SHALL be rejected.

#### Scenario: Valid hybrid configuration
- **WHEN** `render.backend` is `pyroomacoustics` and `pyroomacoustics.ray_tracing` has `enabled: true`, `n_rays: 10000`, `receiver_radius_m: 0.5`, `energy_threshold: 1e-7`, `time_threshold_s: 3.0` and `histogram_bin_s: 0.004`
- **THEN** validation passes

#### Scenario: Missing ray-tracing parameter
- **WHEN** `pyroomacoustics.ray_tracing.enabled` is true and `time_threshold_s` is absent
- **THEN** validation fails, naming `pyroomacoustics.ray_tracing.time_threshold_s`, instead of applying a package default

#### Scenario: Out-of-range ray-tracing parameter
- **WHEN** `pyroomacoustics.ray_tracing.n_rays` is 0, or `energy_threshold` is 1.5
- **THEN** validation fails, naming the offending field

#### Scenario: Ray tracing under RAVEN
- **WHEN** `render.backend` is `raven` and a `pyroomacoustics.ray_tracing` block is configured
- **THEN** validation fails as for any other `pyroomacoustics` block under RAVEN

### Requirement: Stable manifests of ISM-only Pyroomacoustics configurations
A Pyroomacoustics configuration without a `ray_tracing` block, or with `enabled: false`, SHALL produce scene and runtime manifests identical to those produced before hybrid ray tracing existed. In particular, `render.backend_parameters` SHALL NOT contain a `ray_tracing` key.

#### Scenario: Existing Pyroomacoustics example unchanged
- **WHEN** manifests are generated for `configs/experiments/circular_array_pyroomacoustics.yml`, which has no `ray_tracing` block
- **THEN** they are byte-identical to the manifests generated before this change

#### Scenario: Disabled block equals absent block
- **WHEN** manifests are generated for a configuration with `ray_tracing: {enabled: false}`, and for the same configuration without the block
- **THEN** the two sets of manifests are byte-identical

## MODIFIED Requirements

### Requirement: Backend identity in manifests and render metadata
For a non-RAVEN backend, scene and runtime manifests SHALL record `render.backend` and the effective backend parameters needed by the worker, so the runtime snapshot alone determines the simulation. Render metadata of non-RAVEN variants SHALL identify the backend name, the backend package version and the effective simulation parameters. Render validation SHALL reject a non-RAVEN variant whose metadata backend identity does not match its runtime manifest.

#### Scenario: Pyroomacoustics runtime manifest
- **WHEN** a runtime manifest is generated for a Pyroomacoustics array variant
- **THEN** it contains `render.backend: pyroomacoustics` and the effective ISM order, air-absorption flag and atmospheric parameters

#### Scenario: Hybrid runtime manifest
- **WHEN** a runtime manifest is generated for a Pyroomacoustics array variant with ray tracing enabled
- **THEN** `render.backend_parameters.ray_tracing` contains `enabled: true` and the five configured ray-tracing parameters

#### Scenario: Metadata from a different backend
- **WHEN** a runtime manifest selects `pyroomacoustics` but the sidecar identifies another backend or omits backend identity
- **THEN** render validation rejects the variant, citing a backend identity mismatch

### Requirement: No cross-backend reuse on resume
Resume compatibility SHALL treat the effective backend and its effective parameters as part of the render inputs. An output produced by one backend, or with different backend parameters, SHALL NOT be reused as a completed variant of a run that expects another backend or other parameters. Existing protection against overwriting non-reusable outputs SHALL continue to apply.

#### Scenario: Switching an existing run to Pyroomacoustics
- **WHEN** a run directory containing RAVEN outputs is resumed with a configuration whose backend is `pyroomacoustics`
- **THEN** no RAVEN variant is reused, and the existing plan or overwrite protection reports the incompatibility instead of rendering over protected files

#### Scenario: Changed ISM order
- **WHEN** a Pyroomacoustics run is resumed with a different `pyroomacoustics.max_order`
- **THEN** previously rendered variants are not considered equivalent render inputs

#### Scenario: Enabling ray tracing on an existing run
- **WHEN** an ISM-only Pyroomacoustics run is resumed with `pyroomacoustics.ray_tracing.enabled: true`
- **THEN** previously rendered variants are not considered equivalent render inputs

#### Scenario: Changed ray-tracing parameter
- **WHEN** a hybrid Pyroomacoustics run is resumed with a different `pyroomacoustics.ray_tracing.n_rays`
- **THEN** previously rendered variants are not considered equivalent render inputs
