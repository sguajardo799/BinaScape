# Spec Delta

## RENAMED Requirements

- FROM: `### Requirement: Calibración por nivel de presentación obligatoria`
- TO: `### Requirement: Calibración explícita obligatoria`

## MODIFIED Requirements

### Requirement: Calibración explícita obligatoria
En modo externo, `hearing_degradation.calibration` SHALL ser obligatorio y explícito. SHALL aceptar `mode: presentation_level` con `presentation_level_db_spl` o `presentation_level_range_db_spl`, o `mode: fixed_scale` con `digital_rms1_spl_db`. Un bloque ausente SHALL rechazarse: no SHALL existir calibración por defecto, porque el nivel digital de un audio externo solo tiene relación con dB SPL si el usuario la declara.

#### Scenario: Sin calibración
- **WHEN** la configuración solo declara `processors: [msbg]` sin bloque `calibration`
- **THEN** la validación falla nombrando `hearing_degradation.calibration` como obligatorio y los modos aceptados

#### Scenario: Escala fija
- **WHEN** `calibration` es `{mode: fixed_scale, digital_rms1_spl_db: 96.5}`
- **THEN** la configuración es válida

#### Scenario: Escala fija sin valor
- **WHEN** `calibration.mode` es `fixed_scale` sin `digital_rms1_spl_db`
- **THEN** la validación falla nombrando `hearing_degradation.calibration.digital_rms1_spl_db`

#### Scenario: Rango sin semilla
- **WHEN** se declara `presentation_level_range_db_spl` sin `external_audio.random_seed`
- **THEN** la validación falla nombrando `external_audio.random_seed`

### Requirement: Escala efectiva única por archivo
Para cada archivo legible, el orquestador SHALL calcular una sola vez su registro de calibración. Ese registro SHALL compartirse sin cambios entre los jobs del archivo y SHALL escribirse en el índice de calibración de `<output_dir>/metadata/`. K depende del modo:
- con `presentation_level`, K = P − 10·log10(media binaural de los cuadrados), donde P es el nivel fijo o el muestreado de forma determinista con `(random_seed, variant_id)`;
- con `fixed_scale`, K = `digital_rms1_spl_db`, el mismo para todos los archivos.

#### Scenario: Dos procesadores del mismo archivo
- **WHEN** un archivo se planifica para `msbg` y `whis` con dos perfiles
- **THEN** los cuatro jobs llevan el mismo registro de calibración con el mismo K

#### Scenario: Reanudación con rango
- **WHEN** se vuelve a planificar con la misma semilla y el mismo directorio
- **THEN** cada archivo obtiene el mismo P y el mismo K que en la planificación anterior

#### Scenario: Escala fija conserva las diferencias de nivel
- **WHEN** con `fixed_scale` y `digital_rms1_spl_db: 96.5` se planifican dos archivos cuyo nivel digital difiere en 20 dB
- **THEN** ambos jobs llevan K = 96.5 y el Leq por canal registrado difiere en los mismos 20 dB

### Requirement: Entradas silenciosas
Con `presentation_level`, un archivo cuyos dos canales tienen media cuadrática nula SHALL tener K indefinido, y todos sus jobs SHALL quedar `skipped` con `calibration_undefined_silent_input`, sin enviarse. Con `fixed_scale`, K está definido y ese archivo SHALL planificarse como cualquier otro; los procesadores conservan en silencio los canales silenciosos.

#### Scenario: Archivo de silencio con nivel de presentación
- **WHEN** un archivo estéreo contiene solo ceros y `calibration.mode` es `presentation_level`
- **THEN** sus jobs quedan `skipped` con `calibration_undefined_silent_input`

#### Scenario: Archivo de silencio con escala fija
- **WHEN** un archivo estéreo contiene solo ceros y `calibration.mode` es `fixed_scale`
- **THEN** sus jobs se planifican con K = `digital_rms1_spl_db`
