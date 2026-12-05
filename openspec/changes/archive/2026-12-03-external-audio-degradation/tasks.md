# Tasks

## 1. Orquestador: refactor sin cambio de comportamiento

- [x] 1.1 Extraer `HearingProcessingConfig` en `config/models.py` y hacer que `HearingDegradationConfig` herede de ella con `enabled`, `input_targets` y `output_dir`. Verificar que los tests de configuración existentes pasan sin cambios.
- [x] 1.2 Tipar contra la base `effective_calibration`, `effective_outer_middle_ear`, `compute_render_calibration` y `_validate_hearing_processors`. Verificar que `test_level_calibration.py` pasa.
- [x] 1.3 Cambiar `build_processor_config` y `build_processing_signature` para que reciban `(hearing, random_seed)` y actualizar los llamadores de `clarity_handoff`. Verificar con un test de regresión que la firma y la configuración de un job de render son idénticas a las actuales, y que `test_clarity_handoff.py` pasa.

## 2. Orquestador: contrato de job y validación de sidecar

- [x] 2.1 En `pipeline/output_index.py`, permitir `input_render_metadata_path: str | None` y agregar los campos opcionales `input_source` e `input_sha256` a `ClarityJobManifestRecord` y `ClarityRecord`, copiándolos en `build_clarity_record`. Verificar que `test_output_index.py` pasa.
- [x] 2.2 En `_validate_clarity_result`, cuando `input_source == "external_audio"`, omitir la exigencia de metadata de render y exigir que el sidecar coincida en `input_source` e `input_sha256`. Agregar tests: sidecar externo válido, hash distinto → inválido, y job de render sin metadata → sigue `input_render_metadata_path_missing`.
- [x] 2.3 En `clarity_runner.submit_clarity_manifest`, admitir las líneas con `output_type == input_source == "external_audio"`. Agregar tests en `test_clarity_runner.py`: línea externa admitida, `external_audio` sin `input_source` bloqueada, y HARTF sigue bloqueado.
- [x] 2.4 Actualizar el delta y la documentación de elegibilidad en `apps/orchestrator/README.md`. Verificar que `test_degraded_output_docs_contract.py` sigue pasando.

## 3. Clarity backend: jobs sin metadata de render

- [x] 3.1 En `cli.py`, hacer opcional `input_render_metadata_path` (sin verificar si es `None` o falta). Escribir en los sidecars completados y fallidos el campo resuelto o `null`, `input_source` (por defecto `"render"`) e `input_sha256` si viene. Agregar tests en `test_cli.py` para un job MSBG externo completado y uno fallido.
- [x] 3.2 En `whis.py`, aplicar la misma condición antes de verificar el sidecar de render. Agregar un test en `test_whis.py` con MATLAB simulado para un job WHIS sin metadata de render. Verificar que los tests de WHIS existentes pasan.
- [x] 3.3 Documentar en `apps/clarity-backend/README.md` (Manifest Contract y Outputs) los campos opcionales y el comportamiento con `null`. Verificar que `test_readme_contract.py` pasa.

## 4. Orquestador: configuración del modo externo

- [x] 4.1 Agregar `ExternalAudioSourceConfig` (`input_dir`, `output_dir`, `recursive=True`, `pattern="*.wav"` sin separadores de ruta, `random_seed: int | None`) y `ExternalAudioDegradationConfig` en `config/models.py`. Agregar un cargador que resuelva rutas relativas al archivo (incluidos `hearing_profiles_path`, `runner.backend_project_path` y `whis.install_root`). Agregar tests de carga y de rechazo de `input_targets`, `enabled` y `output_dir` en `hearing_degradation`.
- [x] 4.2 Agregar un validador externo que reutilice `_validate_hearing_processors`, `_validate_clarity_runner` y `load_hearing_profile_catalog`, y que además exija:
  - `input_dir` existente.
  - `output_dir` fuera de `input_dir`.
  - `calibration` presente con `presentation_level`.
  - `random_seed` si hay rango.

  Agregar tests: un caso por cada escenario de configuración del spec `external-audio-degradation`.
- [x] 4.3 Agregar el ejemplo `apps/orchestrator/examples/example_config_external_audio.yml`. Verificar con un test que carga y valida sin errores, con rutas de fixture.

## 5. Orquestador: planificación, índice y envío

- [x] 5.1 Crear `pipeline/external_audio.py` con:
  - descubrimiento ordenado, recursivo o de un nivel, sin seguir enlaces simbólicos y sin distinguir mayúsculas;
  - identidad (`variant_id`, `scene_id`, detección de colisiones con casefold);
  - rutas espejadas en `output_paths.py`.

  Agregar tests:
  - árbol de 3 niveles con `recursive` por defecto y con `false`;
  - archivos en la raíz (`scene_id == "."`);
  - directorio vacío;
  - enlace simbólico a directorio no recorrido (se omite si el SO no permite crearlo);
  - `.WAV` seleccionado por `*.wav`;
  - colisión `x.wav`/`x.WAV` → ambos `skipped` con `variant_id_collision`;
  - ruta de salida espejada `degraded/<proc>/<perfil>/s1/s2/s3/c.wav`.
- [x] 5.2 Implementar la inspección por archivo (info de formato, SHA-256 en streaming, `compute_render_calibration`) y los motivos de omisión por procesador. Agregar tests:
  - mono → `channels_unsupported:1` en ambos procesadores;
  - estéreo a 48 kHz → MSBG `sample_rate_unsupported:48000` y WHIS planificado;
  - archivo no WAV → `format_unsupported:<fmt>`;
  - archivo corrupto → `input_unreadable`;
  - silencio → `calibration_undefined_silent_input`;
  - mismo K en todos los jobs de un archivo;
  - P reproducible con rango y semilla.
- [x] 5.3 Construir los jobs con el contrato de D6 y escribir manifiesto, índice y calibración bajo `<output_dir>/metadata/`. Agregar un test que verifique una línea de manifiesto (`input_source`, `input_render_metadata_path: null`, `input_sha256`, K, firma) y las rutas de salida.
- [x] 5.4 Implementar la reanudación (`should_resume_clarity_job`, `force_rerun`) y el envío con `submit_clarity_manifest`, incluidos el bloqueo de WHIS sin entorno y la reinspección posterior. Agregar tests con un backend simulado:
  - reejecución sin cambios → todo reutilizado;
  - archivo modificado → replanificado;
  - perfil nuevo → solo sus jobs;
  - WHIS sin `GCFBv234` → `blocked` y MSBG ejecutado.
- [x] 5.5 Agregar el comando `degrade-directory` en `cli.py`, con `--submit` y `--no-progress`, progreso con `TerminalProgress` y la línea de resumen con los contadores y las rutas. Agregar un test con `CliRunner`: configuración inválida → exit code distinto de 0, y planificación exitosa → resumen impreso.
- [x] 5.6 Documentar el comando en `apps/orchestrator/README.md`: configuración, calibración obligatoria, formatos aceptados y motivos de omisión, layout, reanudación y limitaciones (rutas largas en Windows, corpus estático durante la ejecución). Verificar que el ejemplo del README coincide con el archivo de `examples/`.

## 6. Verificación integrada

- [x] 6.1 Ejecutar las suites completas del orquestador y del backend (`uv run --project apps/orchestrator --extra dev pytest apps/orchestrator/tests apps/clarity-backend/tests`). Verificar que solo persisten las 5 fallas golden de RAVEN preexistentes.
- [x] 6.2 Prueba de extremo a extremo real: ejecutar `degrade-directory --submit` sobre un directorio temporal con WAVs estéreo a 44.1 kHz en la raíz y en subcarpetas de dos niveles, uno mono en una subcarpeta propia y uno a 48 kHz, con `[msbg, whis]` y `install_root=C:/Tesis/whis`. Verificar que el árbol de salida replica el de entrada bajo cada procesador y perfil, sin la subcarpeta que solo tiene el mono, los sidecars con `input_source`/`input_sha256`, los motivos de omisión y que una segunda ejecución reutiliza todo.
- [x] 6.3 Ejecutar `openspec validate external-audio-degradation --strict` y verificar que no hay errores.

## Workflow follow-up

- Abrir el PR de `feat/external-audio-degradation` hacia `develop` tras la revisión.
- Archivar el cambio (`/opsx:archive`) cuando esté integrado y verificado.
