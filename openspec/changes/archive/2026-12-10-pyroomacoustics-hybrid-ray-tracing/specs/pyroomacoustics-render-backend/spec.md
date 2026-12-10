# Spec Delta

## RENAMED Requirements

- FROM: `### Requirement: Image-source-only simulation with explicit parameters`
- TO: `### Requirement: Image-source simulation with optional hybrid ray tracing`

## MODIFIED Requirements

### Requirement: Image-source simulation with optional hybrid ray tracing
The backend SHALL compute room impulse responses with the Image Source Method. It SHALL use `pyroomacoustics.max_order` for shoebox rooms and `max_order_non_shoebox` for extruded rooms, the configured air-absorption flag, and the configured temperature and humidity when present (otherwise the backend's default propagation physics). Ray tracing SHALL be disabled unless enabled in the snapshot. Randomized image sources SHALL always be disabled.

#### Scenario: Anechoic configuration
- **WHEN** `max_order` is 0, ray tracing is disabled and the room is a shoebox
- **THEN** each microphone's impulse response contains only the direct-path contribution of each source

#### Scenario: Ray tracing never enabled
- **WHEN** a Pyroomacoustics variant is rendered from a snapshot without an enabled ray-tracing block
- **THEN** the metadata records `ray_tracing: false` and `randomized_image_sources: false`, and `backend.simulation.method` is `ism`

### Requirement: Simulation parameter provenance
Render metadata SHALL record the effective ISM orders, air-absorption flag, temperature, humidity, effective speed of sound, RIR high-pass filter settings and fractional-delay length. When ray tracing is enabled, it SHALL also record the effective ray-tracing parameters: number of rays, receiver radius, energy threshold, time threshold and histogram bin width.

#### Scenario: Effective simulation parameters recorded
- **WHEN** a Pyroomacoustics variant completes
- **THEN** its backend metadata contains the effective orders, atmospheric parameters, propagation speed and RIR filter and fractional-delay settings

#### Scenario: Effective ray-tracing parameters recorded
- **WHEN** a hybrid Pyroomacoustics variant completes
- **THEN** `backend.simulation.ray_tracing_parameters` contains `n_rays`, `receiver_radius_m`, `energy_threshold`, `time_threshold_s` and `histogram_bin_s` equal to the runtime manifest values

#### Scenario: No ray-tracing parameters under ISM only
- **WHEN** an ISM-only Pyroomacoustics variant completes
- **THEN** `backend.simulation.ray_tracing_parameters` is null

### Requirement: Converted material provenance
Render metadata SHALL record each surface's converted octave values and whether scattering influenced the simulation. Under ISM-only simulation, scattering SHALL be reported as not applied. Under hybrid simulation, scattering SHALL be reported as applied. Metadata and documentation SHALL NOT claim acoustically equivalent rooms between Pyroomacoustics and RAVEN.

#### Scenario: Scattering under ISM
- **WHEN** an ISM-only Pyroomacoustics variant is rendered
- **THEN** the metadata lists each surface's converted scattering values, with `scattering_applied: false`

#### Scenario: Scattering under hybrid simulation
- **WHEN** a hybrid Pyroomacoustics variant is rendered
- **THEN** the metadata lists each surface's converted scattering values, with `scattering_applied: true`

### Requirement: Backend sidecar identity and provenance
`summary.render_backend` SHALL be `Pyroomacoustics`. A top-level `backend` object SHALL record backend name, package version, simulation parameters, coordinate transform, converted materials, reported RIR timing and per-pair T30 values. `backend.simulation.method` SHALL be `ism` for ISM-only renders and `ism_ray_tracing_hybrid` for hybrid renders.

#### Scenario: Backend block
- **WHEN** a Pyroomacoustics sidecar of an ISM-only variant is read
- **THEN** `backend.name` is `pyroomacoustics`, `backend.version` equals the installed package version, and `backend.simulation.method` is `ism`

#### Scenario: Backend block of a hybrid render
- **WHEN** a Pyroomacoustics sidecar of a hybrid variant is read
- **THEN** `backend.name` is `pyroomacoustics`, `backend.version` equals the installed package version, and `backend.simulation.method` is `ism_ray_tracing_hybrid`

### Requirement: Physically consistent propagation and reported timing
Render metadata SHALL report the global delay that the backend's fractional-delay filtering introduces into every impulse response, in samples. Under ISM, with or without hybrid ray tracing, the direct-path peak of a source at distance `d` from a microphone SHALL occur at `d / c * fs` plus the reported global delay, within ±1 sample, where `c` is the recorded speed of sound.

#### Scenario: Direct-path arrival
- **WHEN** an anechoic shoebox renders one source 2.0 m from one microphone at 44100 Hz with ray tracing disabled
- **THEN** the impulse-response peak index equals `round(2.0 / c * 44100) + global_delay` ± 1

#### Scenario: Direct-path arrival under hybrid simulation
- **WHEN** a hybrid render places one source 2.0 m from one microphone at 44100 Hz in a room whose first reflection arrives at least 2 ms after the direct path
- **THEN** the impulse-response peak index equals `round(2.0 / c * 44100) + global_delay` ± 1

### Requirement: Deterministic rendering
Two renders of identical snapshots, with the same backend package version and the same platform, SHALL produce byte-identical WAV files and sidecars that are equal as JSON values. This SHALL hold for ISM-only and hybrid renders. The backend SHALL seed its package-level random state, including the state used by ray tracing, from the effective seed before simulation, and SHALL record that it did.

#### Scenario: Repeat render
- **WHEN** the same snapshot is rendered twice in separate worker processes
- **THEN** the two WAV files have equal SHA-256 hashes, and the two sidecars are equal JSON documents

#### Scenario: Repeat hybrid render
- **WHEN** the same snapshot with ray tracing enabled is rendered twice in separate worker processes
- **THEN** the two WAV files have equal SHA-256 hashes, and the two sidecars are equal JSON documents

#### Scenario: Different seed changes the stochastic tail
- **WHEN** two otherwise identical hybrid snapshots differ only in their effective seed
- **THEN** the two WAV files differ, and both sidecars record `seed_applied`

## ADDED Requirements

### Requirement: Hybrid ray-tracing simulation
When the snapshot's `render.backend_parameters.ray_tracing.enabled` is true, the backend SHALL add the package's stochastic ray tracing to the image sources, using exactly the snapshot's ray-tracing parameters and the configured ISM orders for the early part.

#### Scenario: Hybrid simulation enabled
- **WHEN** a Pyroomacoustics variant is rendered from a snapshot whose `ray_tracing.enabled` is true
- **THEN** the metadata records `ray_tracing: true` and `randomized_image_sources: false`, and `backend.simulation.method` is `ism_ray_tracing_hybrid`

#### Scenario: Extruded room reaches a valid decay under hybrid simulation
- **WHEN** an L-shaped room 2.7 m high with uniform absorption 0.15 and scattering 0.1 is rendered with `max_order_non_shoebox: 3` and ray tracing enabled (`n_rays: 10000`, `receiver_radius_m: 0.5`, `energy_threshold: 1e-7`, `time_threshold_s: 3.0`, `histogram_bin_s: 0.004`)
- **THEN** all ten T30 bands are valid, and the mean T30 from 125 Hz to 4 kHz is within ±25 % of the room's Sabine estimate

### Requirement: Deterministic ray-tracing input failures
The worker SHALL reject a snapshot whose enabled ray-tracing parameters are missing, non-finite or out of range by publishing an `invalid_input` failure report, without simulating. Ranges: `n_rays` integer ≥ 1; `receiver_radius_m`, `time_threshold_s` and `histogram_bin_s` > 0; `energy_threshold` in (0, 1).

#### Scenario: Missing ray count in snapshot
- **WHEN** a snapshot has `ray_tracing.enabled: true` but no `n_rays`
- **THEN** the worker publishes an `invalid_input` failure report naming `render.backend_parameters.ray_tracing.n_rays`, and no WAV or sidecar is written
