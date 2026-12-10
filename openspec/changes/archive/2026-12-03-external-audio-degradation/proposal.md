# Proposal

## Why

Hoy MSBG y WHIS solo pueden aplicarse a renders de RAVEN o Pyroomacoustics. Los jobs nacen del índice de variantes renderizadas (`pipeline/clarity_handoff.py`). El backend exige un sidecar de render (`input_render_metadata_path`) que nunca lee. El runner rechaza cualquier `output_type` distinto de `binaural_hrtf` (`pipeline/clarity_runner.py`). Esto impide degradar corpus estéreo existentes, como grabaciones binaurales, bases de datos públicas o estímulos de experimentos, con los mismos perfiles, calibración y trazabilidad que los renders.

## What Changes

- Nuevo comando del orquestador `degrade-directory <config.yml> [--submit] [--no-progress]`. Recorre un directorio de WAVs, arma un manifiesto de jobs con el contrato vigente de `clarity-backend` y, opcionalmente, lo envía.
- Nuevo archivo de configuración independiente de `AppConfig`:
  - Sección `external_audio`: `input_dir`, `output_dir`, `recursive` (por defecto `true`), `pattern` (glob sobre el nombre de archivo, por defecto `*.wav`) y `random_seed`.
- Recorrido recursivo: por defecto se procesan todos los archivos de `input_dir` y de sus subcarpetas, a cualquier profundidad. Con `recursive: false` se procesa solo el primer nivel.
  - Sección `hearing_degradation`: reutiliza el bloque actual sin `enabled`, `input_targets` ni `output_dir`.
- La calibración es obligatoria y SHALL ser `presentation_level`, con nivel fijo o rango. `fixed_scale` y la calibración por defecto de 90 dB se rechazan, porque el nivel digital de un audio externo no tiene relación conocida con dB SPL. K se calcula una vez por archivo con `compute_render_calibration` y lo comparten todos los procesadores.
- Validación de formato al planificar. Un archivo incompatible con un procesador queda `skipped` para ese procesador, con un motivo explícito (`channels_unsupported:1`, `sample_rate_unsupported:16000`, `format_unsupported:<fmt>`, `input_unreadable`). No hay adaptación: ni remuestreo ni conversión mono→estéreo.
- Identidad y layout:
  - `variant_id`: ruta relativa sin extensión, con `/`.
  - `scene_id`: directorio relativo.
  - `output_type`: `external_audio`.
  - `input_source`: `external_audio`.
  - Las salidas replican el árbol de subcarpetas de la entrada bajo cada procesador y perfil: `<output_dir>/degraded/<processor>/<perfil>/<ruta_relativa>.wav` con su `.json`. Solo se crean las subcarpetas que contienen al menos una salida.
  - Manifiesto, índice, calibración y `whis_work/` van en `<output_dir>/metadata/`.
- Reanudación: un resultado se reutiliza solo si su sidecar es válido, coincide la `processing_signature` y coincide el `input_sha256` del archivo de entrada.
- El runner admite jobs `external_audio`. El handoff de renders mantiene intacta su restricción a HRTF binaural.
- `apps/clarity-backend`:
  - `input_render_metadata_path` pasa a ser opcional (ausente o `null` → no se verifica).
  - Los sidecars repiten `input_source` (por defecto `render`) e `input_sha256` cuando el job lo trae.
  - Los procesadores y la lógica de K no cambian.
- Compatibilidad: el flujo `clarity-handoff` y sus manifiestos no cambian. Los jobs de render siguen exigiendo y registrando el sidecar de render.
- Fuera de alcance (no soportado):
  - Remuestreo o conversión de canales.
  - Formatos no WAV.
  - Exportación de presentación (`export-presentation`) para audio externo.
  - Lectura de estas salidas en el output analyzer.

## Capabilities

### New Capabilities
- `external-audio-degradation`: degradación auditiva de directorios de audio no renderizados, con configuración, descubrimiento, identidad y layout espejado, validación de formato por procesador, calibración por nivel de presentación, contrato de job, reanudación por firma y hash, envío y resumen.

### Modified Capabilities
- `clarity-input-eligibility`: se agrega un requisito que acota la restricción a HRTF binaural a los jobs derivados de renders y admite en el envío los jobs con `input_source: external_audio`.

## Impact

- `apps/orchestrator`:
  - `config/models.py`: base compartida para el bloque de procesamiento auditivo y nuevo modelo raíz.
  - Carga y validación de la nueva configuración, reutilizando la validación de procesadores y del catálogo.
  - Nuevo módulo `pipeline/external_audio.py`: descubrimiento, jobs, índice y resumen.
  - `pipeline/clarity_runner.py`: elegibilidad.
  - `pipeline/output_index.py`: validación del sidecar sin metadata de render y con `input_sha256`.
  - `cli.py`: nuevo comando.
  - Tests y README.
- `apps/clarity-backend`:
  - `cli.py` (ruta MSBG y sidecars).
  - `whis.py` (verificación del sidecar de render).
  - Tests y README.
- No hay dependencias nuevas.
