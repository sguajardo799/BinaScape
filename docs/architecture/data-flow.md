# Flujo de artefactos

[Índice](../README.md) · [Arquitectura](overview.md) · [Contratos](contracts.md)

El layout de generación es común a develop y HEAD. Su productor principal es `pipeline/output_paths.py:resolve_artifact_layout` del orquestador. La raíz efectiva es `{outputs.artifact_root}/{outputs.run_name o experiment.experiment_id}`.

```text
<run>/
  metadata/
    manifests/
      scene/                         # escenas públicas
      runtime/render/                # entradas de cada variante MATLAB
      runtime/clarity/clarity_jobs.jsonl
    indexes/
      render_index.jsonl
      clarity_index.jsonl
      level_calibration.jsonl        # escala K por render
      scene_sampling_failures.jsonl
  output_audio/
    render/<output_subdir>/          # WAV y sidecar de render
    degraded/<processor>/<output_type>/<hearing_profile_id>/
    presentation/<playback_id>/      # solo tras export-presentation
  cropped_audio/                    # únicamente si se prepara audio
  analysis/                         # destino predeterminado del analizador
```

Es una descripción de paths resueltos, no garantía de que todos existan. Se crean al escribir. `analysis` también puede ubicarse fuera del run mediante `--output-dir`.

## 1. Configuración a escenas

`generate-manifests CONFIG` carga YAML, resuelve paths relativos respecto de su directorio, valida entradas y muestrea. `scene_builder.build_static_manifest` materializa geometría, superficies, fuentes, poses públicas, HRTF, render, muestreo y tratamientos en schema 3.0. Se escriben escenas bajo `metadata/manifests/scene` y fallos bajo el índice de muestreo cuando corresponde.

Un run puede ser parcial: no se convierte automáticamente un fallo de escena en éxito. La CLI distingue muestreo parcial (2), fallido (1) y completo (0). La documentación histórica de un PRD no modifica esos resultados.

## 2. Escenas a render

`render-static CONFIG` prepara audio de runtime cuando procede y manifiestos por variante. Estos conservan geometría y poses públicas; la adaptación a RAVEN ocurre en MATLAB. El orquestador invoca `matlab -batch` y `run_raven_static_render` y registra resultados en `render_index.jsonl`.

Los paths WAV/JSON se resuelven según `output_subdir` y patrones configurados; variantes HRTF reciben identidad propia. No reconstruir nombres arbitrariamente desde un glob. MATLAB exporta sidecars render (habitualmente `*__render.json`) con `summary` de la variante y `batch.other_variants` para hermanas.

## 3. Render a Clarity opcional

`clarity-handoff CONFIG` selecciona variantes render completadas/validadas, con WAV, sidecar y perfil disponibles y tipo incluido en `input_targets`. Calcula una vez por render la escala K (dB SPL para RMS digital 1.0) y la registra en `level_calibration.jsonl`. Produce un job schema 1.0 por combinación elegible variante/perfil/procesador (`hearing_degradation.processors`: `msbg`, `whis`), todos con el mismo K del render, y actualiza el índice Clarity. `--submit` invoca el backend hermano; el render también puede enviar automáticamente según `runner.auto_submit`.

Clarity consume `input_wav_path`, `input_render_metadata_path`, `hearing_profiles_path`, `expected_output_wav_path` y `expected_output_metadata_path`. Preserva el basename del WAV render; el JSON usa su stem. Su directorio es `output_audio/degraded/{processor}/{output_type}/{hearing_profile_id}`; el layout anterior sin `{processor}` no se reutiliza, aunque el analizador lo sigue leyendo como `msbg` con marca `legacy`. Además consume `processor`, `calibration`, `outer_middle_ear`, `processor_config` y `processing_signature`, y los repite en el sidecar. Un `hearing_degradation.output_dir` explícito puede sustituir la raíz degradada. Estos paths son autoritativos, no nombres fijos inferidos.

Cuando el job declara un sidecar de render, el backend verifica que exista, pero no interpreta su contenido; los jobs de audio externo no tienen sidecar de render (sección 3b). MSBG corre en Python; todos los jobs WHIS de un manifiesto corren en una sola sesión `matlab -batch`. Escribe sidecar degradado 1.0 con estado completed/failed cuando el error se captura.

`export-presentation RUN --playback ARCHIVO` lleva cada render y sus versiones degradadas a una cadena de reproducción calibrada con la misma ganancia por canal (`K − k_play_db`), en `output_audio/presentation/<playback_id>/`. Ver las guías de [validación de simuladores](../guides/calibration-simulator-validation.md) y de [datasets para redes](../guides/calibration-nn-dataset.md). El orquestador inspecciona artefactos y mantiene estados/resume; no equivale a validar el contenido acústico del WAV.

## 3b. Audio externo a degradación (sin render)

`degrade-directory CONFIG` aplica los mismos procesadores a un directorio de WAV estéreo que no produjo RAVEN ni Pyroomacoustics. No lee escenas, renders ni índices de una corrida: su configuración tiene solo las secciones `external_audio` (`input_dir`, `output_dir`, `recursive`, `pattern`, `random_seed`) y `hearing_degradation` (sin `enabled`, `input_targets` ni `output_dir`). El ejemplo es [`example_config_external_audio.yml`](../../apps/orchestrator/examples/example_config_external_audio.yml).

```text
<output_dir>/                        # fuera de input_dir
  degraded/<processor>/<hearing_profile_id>/<ruta_relativa_sin_extensión>.wav (+ .json)
  metadata/
    external_jobs.jsonl              # manifiesto enviado al backend
    external_index.jsonl             # un registro por job
    level_calibration.jsonl          # P y K por archivo
    whis_work/                       # temporales de WHIS
```

1. **Descubrimiento.** Con `recursive: true` (por defecto) recorre `input_dir` y todas sus subcarpetas; con `false`, solo el primer nivel. `pattern` (por defecto `*.wav`) se aplica al nombre de archivo sin distinguir mayúsculas. No sigue enlaces simbólicos ni *junctions* de Windows hacia directorios.
2. **Identidad.** `variant_id` es la ruta relativa sin extensión, `scene_id` su carpeta (`.` en la raíz) y `output_type` `external_audio`. Las salidas replican el árbol de la entrada bajo cada procesador y perfil; solo se crean las subcarpetas que reciben una salida.
3. **Validación por procesador.** Antes de enviar nada, los jobs que un procesador no puede usar quedan `skipped` con su motivo: `input_unreadable`, `format_unsupported:<fmt>`, `channels_unsupported:<n>`, `sample_rate_unsupported:<Hz>`, `calibration_undefined_silent_input` (solo con `presentation_level`) o `variant_id_collision:<rutas>`. No hay remuestreo ni conversión de canales.
4. **Calibración.** Es obligatoria y explícita, porque el nivel digital de un audio externo no tiene relación conocida con dB SPL. Acepta `presentation_level` (K por archivo para que cada uno quede al nivel P; para archivos independientes) o `fixed_scale` (K = `digital_rms1_spl_db`, común a todos los archivos; conserva sus diferencias de nivel en conjuntos mezclados con una ganancia común). K se calcula una vez por archivo y lo comparten todos los perfiles y procesadores. Con `fixed_scale`, un archivo silencioso tiene K definido y se procesa.
5. **Jobs y envío.** Cada job sigue el contrato de la sección 3 con `input_render_metadata_path: null`, `input_source: external_audio` e `input_sha256` (hash del WAV al planificar). `--submit`, o `runner.auto_submit`, invoca el mismo runner y backend; los jobs WHIS sin instalación quedan `blocked` sin frenar los MSBG.
6. **Reanudación.** Un job se reutiliza solo si su resultado `completed` es válido y coinciden el procesador, la `processing_signature` y el `input_sha256`. Un archivo modificado se vuelve a procesar.

`export-presentation` y el analizador no leen estas salidas. Ver la [guía del comando](../../apps/orchestrator/README.md#degrade-directory-external-audio).

## 4. Análisis posterior de metadatos

`output-analyzer analyze RUN [--output-dir DEST] [--quiet]` lee metadatos de escena/render/degradación e índices presentes, sin WAV ni assets. El run puede ser una copia que contenga solo metadatos. No se necesita ejecutar generación o Clarity para iniciar el análisis.

En develop exporta summary, render_scenes JSON, joined_render_sources y degraded_metadata JSONL/CSV, SVG y HTML con imágenes relativas. En HEAD añade escenas/fuentes únicas, incidencias, cobertura, materiales, muestreo y RT30 auditables en JSON/JSONL/CSV, general_parameters y metrics, con SVG inline. Consulte la [matriz de revisiones](../maintenance/documentation-audit.md#diferencias-del-analizador-entre-revisiones) y la [guía del analizador](../../apps/output-analyzer/README.md).

Los índices ausentes no prueban cobertura completa ni cero fallos. Las cifras históricas de runs E2E son referencias de aquellos datasets, no valores universales de estas etapas.
