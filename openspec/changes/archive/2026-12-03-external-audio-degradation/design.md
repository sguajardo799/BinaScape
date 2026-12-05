# Design

## Context

Ver `proposal.md` (Why). Estado actual relevante:

- **Configuración.**
  - `AppConfig` (`config/models.py`) exige `experiment`, `execution`, `render`, muestreo de escenas, etc. No sirve para un corpus sin escenas.
  - `HearingDegradationConfig` mezcla campos de procesamiento (`hearing_profiles_path`, `runner`, `processors`, `calibration`, `outer_middle_ear`, `msbg`, `whis`) con campos propios de renders (`enabled`, `input_targets`, `output_dir`).
  - La validación de procesadores está en `config/validator.py::_validate_hearing_processors`, la del runner en `_validate_clarity_runner` y la del catálogo en `load_hearing_profile_catalog`.
- **Calibración.**
  - `pipeline/level_calibration.py::compute_render_calibration` solo usa `hearing.calibration`, un WAV estéreo, `random_seed` y `variant_id`; no depende de renders.
  - `effective_calibration` cae en `fixed_scale` 90 dB si no hay bloque.
- **Jobs.**
  - `clarity_handoff.build_processor_config` y `build_processing_signature` reciben `AppConfig`, pero solo leen `hearing_degradation` y `experiment.random_seed`.
  - `resolve_clarity_job_paths` impone `<root>/<procesador>/<output_type>/<perfil>/<basename>`.
- **Índice y validación.**
  - `pipeline/output_index.py::_validate_clarity_result` agrega `input_render_metadata_path_missing` si el campo está vacío y compara el campo con el sidecar.
  - `should_resume_clarity_job` reutiliza resultados `completed` válidos.
- **Runner.**
  - `pipeline/clarity_runner.py::submit_clarity_manifest` bloquea todo el manifiesto si una línea tiene `output_type` no elegible (`is_clarity_output_eligible` acepta solo `binaural_hrtf[__n]`).
  - Retiene los jobs WHIS sin entorno.
- **Backend.** `cli.py::_process_job` y `whis.py` (`render_metadata.is_file()`) exigen el sidecar de render; los sidecars escriben su ruta resuelta.

## Goals / Non-Goals

**Goals:**
- Reutilizar sin duplicar el cálculo de K, la firma, la configuración por procesador, la validación de sidecars, el runner y el backend.
- Mantener sin cambios observables el flujo `clarity-handoff` y sus manifiestos.
- Que la reanudación sea correcta frente a cambios de contenido del corpus, no solo de configuración.

**Non-Goals:**
- Un modo dentro de `AppConfig` o de `clarity-handoff`.
- Adaptar formatos (remuestreo, mono→estéreo) o aceptar formatos no WAV.
- Paralelizar la planificación, que es lineal en el número de archivos.

## Decisions

### D1. Comando y modelo de configuración propios
`degrade-directory` carga un modelo raíz nuevo, `ExternalAudioDegradationConfig`, con `external_audio: ExternalAudioSourceConfig` y `hearing_degradation: HearingProcessingConfig`. Tiene su propio cargador, que resuelve rutas relativas al archivo, y su propio validador. **Por qué:** las secciones obligatorias de `AppConfig` no tienen sentido para un corpus, y meter el modo dentro de él obligaría a relajar validaciones del flujo de renders. **Alternativa descartada:** flags de CLI. Se decidió YAML para que la ejecución sea reproducible y versionable.

### D2. Base compartida para el bloque de procesamiento
Se extrae `HearingProcessingConfig(StrictConfigModel)` con los campos de procesamiento. `HearingDegradationConfig` pasa a heredar de ella y agrega `enabled`, `input_targets` y `output_dir`, sin cambiar sus campos ni sus valores por defecto. Como `StrictConfigModel` prohíbe claves extra, `input_targets` y los otros dos campos se rechazan automáticamente en modo externo, con un error que nombra la clave. `_validate_hearing_processors`, `effective_calibration`, `effective_outer_middle_ear` y `compute_render_calibration` se tipan contra la base. **Alternativa descartada:** duplicar el modelo, que haría divergir las reglas.

### D3. Calibración obligatoria por nivel de presentación
El validador externo, además de las reglas compartidas, exige `calibration` presente con `mode == "presentation_level"`, y `external_audio.random_seed` si se declara rango. Con esto, el valor por defecto de `effective_calibration` (`fixed_scale` 90 dB) nunca se alcanza en este modo, sin tocar esa función. `random_seed` es opcional sin rango y entonces no entra en la firma, como hoy.

### D4. Firma y configuración por procesador desacopladas de `AppConfig`
`build_processor_config` y `build_processing_signature` pasan a recibir `(hearing: HearingProcessingConfig, random_seed: int | None)`. Los llamadores de `clarity_handoff` pasan `config.hearing_degradation` y `config.experiment.random_seed`, así que la firma de renders queda byte a byte igual. El job externo no agrega campos a la firma: el contenido de la entrada se controla con `input_sha256` (D7), no con la firma, para que un cambio de corpus no invalide archivos intactos.

### D5. Módulo `pipeline/external_audio.py`
Responsabilidades, en orden:
1. **Descubrimiento.**
   - Con `recursive: true` se usa `os.walk(input_dir, followlinks=False)`; con `false`, solo `os.scandir(input_dir)`.
   - `os.walk(followlinks=False)` sigue entrando en las *junctions* de Windows (verificado con Python 3.12.10), así que se podan de `dirnames` los enlaces simbólicos y las *junctions* (`os.path.isjunction`).
   - Se seleccionan los archivos regulares cuyo `name.casefold()` cumpla `fnmatchcase` con `pattern.casefold()`.
   - El resultado se ordena por ruta relativa POSIX.

   **Por qué no `Path.glob("**/...")`:** en Python 3.12 sigue enlaces simbólicos a directorios, lo que permite ciclos y archivos fuera de `input_dir`. Además, su sensibilidad a mayúsculas depende del sistema operativo. Separar `recursive` de `pattern` deja la recursión explícita en la configuración.
2. **Identidad.** `variant_id = rel.with_suffix("").as_posix()` y `scene_id = rel.parent.as_posix()`. Las colisiones se detectan con `variant_id.casefold()`, porque en Windows `x.wav` y `x.WAV` producirían la misma salida.
3. **Inspección por archivo.** Se hace una sola vez, aunque haya varios procesadores:
   - `soundfile.info` da formato, canales y frecuencia, o `input_unreadable`.
   - SHA-256 en streaming.
   - Si es un WAV estéreo legible, `compute_render_calibration`.
4. **Jobs.** Por archivo × perfil × procesador se construye un `ClarityJobManifestRecord`. Los motivos de omisión de formato se calculan por procesador con las mismas reglas que los backends: contenedor MSBG {`WAV`} y WHIS {`WAV`, `WAVEX`}; frecuencia MSBG {44100} y WHIS {44100, 48000}. El backend MSBG rechaza `WAVEX` (`format != "WAV"`), así que la planificación lo omite para MSBG en vez de enviar un job que fallaría.
5. **Índice, manifiesto, envío y resumen.** Reutilizan `build_clarity_record`, `inspect_clarity_record`, `should_resume_clarity_job`, `upsert_clarity_record`, `write_clarity_job_manifest`, `submit_clarity_manifest` y `summarize_clarity_index`.

Layout fijo bajo `output_dir`. El árbol de subcarpetas se reproduce porque la ruta de salida deriva de `variant_id`, que conserva la ruta relativa completa. El backend ya crea con `mkdir(parents=True)` el directorio de cada salida, así que solo existen las subcarpetas que reciben archivos:
- `degraded/<procesador>/<perfil>/<variant_id>.wav|.json`, con una función de rutas nueva junto a `resolve_clarity_job_paths`.
- `metadata/external_jobs.jsonl` (manifiesto).
- `metadata/external_index.jsonl`.
- `metadata/level_calibration.jsonl`.
- `metadata/whis_work/`. El backend ya lo crea junto al manifiesto.

**Alternativa descartada:** generalizar `_prepare_clarity_handoff`. Su lógica de revalidación de renders, historial y elegibilidad por target no aplica, y mezclarla complicaría el camino crítico de renders.

### D6. Contrato del job y tipos
- `ClarityJobManifestRecord` y `ClarityRecord` aceptan `input_render_metadata_path: str | None`.
- Se agregan los campos opcionales `input_source` e `input_sha256` (TypedDict `total=False`).
- Los jobs de render no los emiten, así que sus manifiestos no cambian.

### D7. Validación de sidecar y reanudación
`_validate_clarity_result`:
- Omite `input_render_metadata_path_missing` y la comparación de ese campo solo cuando `job.get("input_source") == "external_audio"`.
- Para esos jobs exige que el sidecar coincida en `input_source` e `input_sha256`.

Como la reanudación ya pasa por esa validación, un archivo modificado produce otro hash, el sidecar existente queda inválido y el job se replanifica. `force_rerun` desactiva la reanudación, igual que en renders. Los jobs omitidos por formato, colisión o silencio se registran `skipped` antes de evaluar la reanudación.

### D8. Elegibilidad en el runner
`submit_clarity_manifest` admite una línea si `is_clarity_output_eligible(output_type)` o si `output_type == input_source == "external_audio"`. La función `is_clarity_output_eligible` no cambia, porque también la usan la planificación de renders y el validador.

### D9. Backend
- **`cli.py`:**
  - Si `input_render_metadata_path` es `None` o está ausente, no se verifica.
  - Los sidecars completados y fallidos escriben ese campo resuelto o `null`, `input_source` (por defecto `"render"`) e `input_sha256` si viene en el job.
- **`whis.py`:** aplica la misma condición antes de `render_metadata.is_file()`.

El backend no calcula hashes, solo repite los del job. No cambia la lógica de procesadores ni de K.

## Risks / Trade-offs

- [Rutas largas en Windows: `output_dir/degraded/<proc>/<perfil>/<ruta relativa>` puede superar 260 caracteres en corpus profundos] → El directorio de trabajo de WHIS ya usa nombres cortos con hash. Para las salidas, la escritura falla en ese job y queda `failed` con el error del SO. La limitación se documenta en el README.
- [Leer completo cada archivo para la media cuadrática y el hash en corpus grandes] → Se hace una sola vez por archivo y planificación. El hash se calcula en streaming. Es aceptable frente al costo de MSBG/WHIS (≥1 s por segundo de audio).
- [El archivo cambia entre la planificación y el procesamiento] → El sidecar repite el hash planificado, no el procesado, y la siguiente ejecución no lo detecta. Es aceptable: el corpus se considera estático durante una ejecución, y se documenta.
- [Corpus con miles de subcarpetas: el recorrido y el índice crecen linealmente] → El recorrido es un único `os.walk`, y el índice JSONL ya se reescribe por lotes (`_upsert_many_jsonl`).
- [Cambiar la firma de `build_processing_signature` afecta a los llamadores de renders] → Hay un test de regresión que compara la firma de un job de render antes y después.

## Migration Plan

No hay migración: es un comando nuevo con un archivo de configuración nuevo. Los manifiestos, índices y sidecars de renders no cambian, salvo los campos nuevos de los sidecars del backend (`input_source: "render"`), que son aditivos y los validadores actuales ignoran. Para revertir basta con quitar el comando y el módulo; las salidas externas quedan autocontenidas bajo su `output_dir`.
