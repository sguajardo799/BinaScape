# external-audio-degradation Specification

## Purpose

Aplicar los procesadores de degradación auditiva (MSBG y WHIS) a directorios de audio estéreo que no fueron renderizados por RAVEN ni Pyroomacoustics. Usa los mismos perfiles, la misma calibración por nivel de presentación, el mismo contrato de job y la misma trazabilidad que la degradación de renders.

## Requirements

### Requirement: Comando de degradación de directorios
El orquestador SHALL ofrecer el comando `degrade-directory <config.yml>` con las opciones `--submit` y `--no-progress`. El comando SHALL planificar jobs desde un directorio de audio sin leer escenas, renders ni índices de una corrida de simulación. Sin `--submit`, la ejecución SHALL quedar determinada por `hearing_degradation.runner.auto_submit`.

#### Scenario: Solo planificación
- **WHEN** se ejecuta `degrade-directory config.yml` con `auto_submit: false`
- **THEN** se escribe el manifiesto de jobs, no se invoca `clarity-backend` y el resumen indica la ejecución pendiente

#### Scenario: Planificación y envío
- **WHEN** se ejecuta `degrade-directory config.yml --submit`
- **THEN** el manifiesto se envía a `clarity-backend` y el resumen reporta los jobs completados y fallidos

### Requirement: Configuración del modo de audio externo
El archivo SHALL tener exactamente dos secciones: `external_audio` y `hearing_degradation`. `external_audio` SHALL exigir `input_dir` (directorio existente) y `output_dir`, y SHALL aceptar `random_seed` (entero). `hearing_degradation` SHALL aceptar los campos del bloque de degradación de renders salvo `enabled`, `input_targets` y `output_dir`, que SHALL rechazarse. Las rutas relativas SHALL resolverse contra el directorio del archivo.

#### Scenario: Campo de renders en modo externo
- **WHEN** la sección `hearing_degradation` declara `input_targets`
- **THEN** la validación falla nombrando `hearing_degradation.input_targets` como no aplicable

#### Scenario: Directorio de entrada inexistente
- **WHEN** `external_audio.input_dir` no existe
- **THEN** la validación falla nombrando `external_audio.input_dir` y no se escribe ningún archivo

### Requirement: Parámetros de selección de archivos
`external_audio` SHALL aceptar `recursive` (booleano, por defecto `true`) y `pattern` (glob sobre el nombre de archivo, por defecto `*.wav`). Un `pattern` vacío o con separadores de ruta (`/`, `\`) SHALL rechazarse.

#### Scenario: Patrón con ruta
- **WHEN** `pattern` es `**/*.wav` o contiene `/`
- **THEN** la validación falla nombrando `external_audio.pattern`, porque la recursión se controla con `recursive`

### Requirement: Salida fuera del directorio de entrada
`external_audio.output_dir` SHALL NOT ser igual a `input_dir` ni estar dentro de él, para que las salidas degradadas nunca se descubran como entradas.

#### Scenario: Salida anidada
- **WHEN** `output_dir` es `<input_dir>/degradado`
- **THEN** la validación falla nombrando `external_audio.output_dir`

### Requirement: Validación compartida de procesadores y catálogo
La lista de procesadores, los bloques `msbg` y `whis`, `outer_middle_ear` y el catálogo de perfiles SHALL validarse con las mismas reglas que en la degradación de renders, incluidos los requisitos del catálogo para WHIS.

#### Scenario: WHIS sin corrección de oído
- **WHEN** `processors` incluye `whis` y no se declara `outer_middle_ear`
- **THEN** la validación falla nombrando `hearing_degradation.outer_middle_ear` como obligatorio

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

### Requirement: Descubrimiento determinista de archivos
El comando SHALL seleccionar los archivos regulares cuyo nombre cumpla `pattern`, sin distinguir mayúsculas en ningún sistema operativo. SHALL procesarlos en orden lexicográfico de su ruta relativa POSIX. Un directorio sin coincidencias SHALL producir un manifiesto vacío y un resumen con cero jobs, sin error.

#### Scenario: Directorio sin WAVs
- **WHEN** `input_dir` no contiene archivos que cumplan `pattern`
- **THEN** el comando termina con un resumen de cero jobs y un manifiesto vacío

### Requirement: Recorrido recursivo de subcarpetas
Con `recursive: true`, el descubrimiento SHALL incluir los archivos de `input_dir` y de todas sus subcarpetas, a cualquier profundidad. Con `recursive: false` SHALL incluir solo los archivos del primer nivel. Los enlaces simbólicos a directorios SHALL NOT recorrerse, para evitar ciclos y archivos fuera de `input_dir`.

#### Scenario: Corpus anidado
- **WHEN** `input_dir` contiene `a.wav`, `s1/b.wav` y `s1/s2/s3/c.wav` con `recursive` por defecto
- **THEN** se descubren los tres archivos con rutas relativas `a.wav`, `s1/b.wav` y `s1/s2/s3/c.wav`

#### Scenario: Sin recursión
- **WHEN** el mismo directorio se procesa con `recursive: false`
- **THEN** solo se descubre `a.wav`

#### Scenario: Enlace simbólico a un directorio
- **WHEN** una subcarpeta de `input_dir` es un enlace simbólico a otro directorio
- **THEN** su contenido no se descubre

### Requirement: Identidad de los jobs externos
Cada archivo SHALL identificarse así:
- `variant_id`: su ruta relativa POSIX sin extensión.
- `scene_id`: su directorio relativo POSIX (`.` en la raíz).
- `output_type`: `external_audio`.

El `job_id` SHALL ser `clarity__<variant_id>__<perfil>__<procesador>`. Si dos archivos producen el mismo `variant_id`, comparado sin distinguir mayúsculas, ninguno de los dos SHALL planificarse: ambos SHALL quedar `skipped` con `variant_id_collision`.

#### Scenario: Archivo en subdirectorio
- **WHEN** se descubre `hablantes/f01/utt_003.wav`
- **THEN** su `variant_id` es `hablantes/f01/utt_003`, su `scene_id` es `hablantes/f01` y su `output_type` es `external_audio`

#### Scenario: Misma ruta con distinta extensión
- **WHEN** con el `pattern` por defecto existen `a/x.wav` y `a/x.WAV`
- **THEN** ambos quedan `skipped` con `variant_id_collision` y no se procesan

### Requirement: Layout espejado de salidas
Para cada job, el WAV degradado SHALL escribirse en `<output_dir>/degraded/<procesador>/<perfil>/<variant_id>.wav` y su sidecar en la misma ruta con extensión `.json`. El manifiesto, el índice de jobs, el índice de calibración y el directorio de trabajo de WHIS SHALL ubicarse bajo `<output_dir>/metadata/`. Salidas de distintos procesadores o perfiles SHALL NOT compartir ruta.

#### Scenario: Dos procesadores y un perfil
- **WHEN** `hablantes/f01/utt_003.wav` se degrada con `msbg` y `whis` para `mild_loss`
- **THEN** existen `degraded/msbg/mild_loss/hablantes/f01/utt_003.wav` y `degraded/whis/mild_loss/hablantes/f01/utt_003.wav`, cada uno con su `.json`

### Requirement: Estructura de subcarpetas conservada
El árbol de subcarpetas de la entrada SHALL reproducirse, a cualquier profundidad, bajo cada `<output_dir>/degraded/<procesador>/<perfil>/`. SHALL crearse solo las subcarpetas que reciben al menos un archivo de salida.

#### Scenario: Estructura profunda conservada
- **WHEN** `s1/s2/s3/c.wav` se degrada con `whis` para `mild_loss`
- **THEN** su salida es `degraded/whis/mild_loss/s1/s2/s3/c.wav`, con `c.json` en la misma carpeta

#### Scenario: Subcarpeta sin archivos procesables
- **WHEN** la subcarpeta `s4/` contiene solo archivos mono, omitidos por formato
- **THEN** no se crea `s4/` bajo ningún `<procesador>/<perfil>/`

### Requirement: Validación de formato por procesador al planificar
Antes de escribir el manifiesto, el orquestador SHALL leer el encabezado de cada archivo. SHALL marcar `skipped`, sin enviarlo, el job de cada procesador cuyo formato no sea compatible. Motivos:
- `input_unreadable`
- `format_unsupported:<formato>` si el contenedor no es aceptado por el procesador
- `channels_unsupported:<n>` si no tiene 2 canales
- `sample_rate_unsupported:<Hz>` si la frecuencia no es aceptada por el procesador

No SHALL remuestrearse ni convertir canales.

#### Scenario: WAV mono
- **WHEN** un archivo tiene 1 canal a 44100 Hz y `processors` es `[msbg, whis]`
- **THEN** sus jobs de ambos procesadores quedan `skipped` con `channels_unsupported:1`

#### Scenario: WAV extensible
- **WHEN** un archivo estéreo a 44100 Hz tiene contenedor `WAVEX` y `processors` es `[msbg, whis]`
- **THEN** el job `msbg` queda `skipped` con `format_unsupported:WAVEX` y el job `whis` se planifica

#### Scenario: WAV estéreo a 48 kHz
- **WHEN** un archivo estéreo a 48000 Hz se planifica con `[msbg, whis]`
- **THEN** el job `msbg` queda `skipped` con `sample_rate_unsupported:48000` y el job `whis` se planifica

### Requirement: Formatos aceptados por procesador
La validación al planificar SHALL usar las mismas reglas que el backend de cada procesador. MSBG SHALL aceptar el contenedor `WAV` a 44100 Hz. WHIS SHALL aceptar los contenedores `WAV` y `WAVEX` (WAV extensible) a 44100 o 48000 Hz. Ambos SHALL exigir 2 canales.

#### Scenario: Frecuencia aceptada solo por WHIS
- **WHEN** un WAV estéreo a 48000 Hz se planifica con `[msbg, whis]`
- **THEN** solo el job `msbg` queda `skipped`

### Requirement: Entradas silenciosas
Con `presentation_level`, un archivo cuyos dos canales tienen media cuadrática nula SHALL tener K indefinido, y todos sus jobs SHALL quedar `skipped` con `calibration_undefined_silent_input`, sin enviarse. Con `fixed_scale`, K está definido y ese archivo SHALL planificarse como cualquier otro; los procesadores conservan en silencio los canales silenciosos.

#### Scenario: Archivo de silencio con nivel de presentación
- **WHEN** un archivo estéreo contiene solo ceros y `calibration.mode` es `presentation_level`
- **THEN** sus jobs quedan `skipped` con `calibration_undefined_silent_input`

#### Scenario: Archivo de silencio con escala fija
- **WHEN** un archivo estéreo contiene solo ceros y `calibration.mode` es `fixed_scale`
- **THEN** sus jobs se planifican con K = `digital_rms1_spl_db`

### Requirement: Contrato del job externo
Cada job externo SHALL seguir el contrato vigente del manifiesto de `clarity-backend` (procesador, calibración, `outer_middle_ear`, configuración y `processing_signature`), con estos campos:
- `input_source: "external_audio"`.
- `input_render_metadata_path: null`.
- `input_sha256` con el SHA-256 del archivo de entrada.

La firma SHALL cubrir lo mismo que en la degradación de renders, con `random_seed` cuando hay rango de nivel.

#### Scenario: Línea de manifiesto externa
- **WHEN** se planifica un job `msbg` para un archivo externo
- **THEN** su línea contiene `input_source: "external_audio"`, `input_render_metadata_path: null`, `input_sha256` del archivo, K y la firma

### Requirement: El backend acepta jobs sin metadata de render
`clarity-backend` SHALL procesar con MSBG y con WHIS un job cuyo `input_render_metadata_path` sea `null` o esté ausente, sin verificar ningún sidecar de render. Si el campo trae una ruta, SHALL seguir exigiendo que el archivo exista. Las reglas de formato, de K y de perfiles de cada procesador SHALL mantenerse.

#### Scenario: Job WHIS externo
- **WHEN** un job `whis` sin `input_render_metadata_path` trae un WAV estéreo a 44100 Hz y un K válido
- **THEN** el job se procesa y su sidecar registra `input_render_metadata_path: null`

#### Scenario: Job de render sin su sidecar
- **WHEN** un job trae `input_render_metadata_path` apuntando a un archivo inexistente
- **THEN** el job queda `failed` como hasta ahora

### Requirement: El sidecar registra origen y hash de la entrada
El sidecar de cada job, completado o fallido, SHALL incluir `input_source`, con `render` cuando el job no lo declara. SHALL incluir `input_sha256` cuando el job lo trae.

#### Scenario: Sidecar externo
- **WHEN** un job externo se completa
- **THEN** su sidecar contiene `input_source: "external_audio"` y el mismo `input_sha256` del job

### Requirement: Validación del resultado externo
El orquestador SHALL validar un resultado externo `completed` con las reglas vigentes de sidecar por procesador, salvo la exigencia de metadata de render. Además SHALL exigir que el sidecar declare el mismo `input_source` y el mismo `input_sha256` que el job. Si no, el resultado SHALL quedar inválido.

#### Scenario: Hash distinto en el sidecar
- **WHEN** el sidecar esperado de un job externo declara otro `input_sha256`
- **THEN** el resultado se marca inválido por entrada no coincidente

### Requirement: Reanudación por firma y contenido
Un job externo SHALL reutilizarse sin reenviarse solo si su resultado existente es `completed` y válido para el job actual: mismo procesador, misma `processing_signature` y mismo `input_sha256`. `hearing_degradation.runner.force_rerun: true` SHALL desactivar la reutilización.

#### Scenario: Archivo modificado
- **WHEN** un archivo ya degradado cambia de contenido y se vuelve a ejecutar el comando
- **THEN** sus jobs se planifican y reprocesan

#### Scenario: Agregar un perfil
- **WHEN** una ejecución completada se repite con un perfil adicional sin otros cambios
- **THEN** los jobs existentes se reutilizan y solo se envían los del perfil nuevo

### Requirement: Envío y resumen
El envío SHALL usar el mismo runner que la degradación de renders, incluida la verificación previa del entorno WHIS. Los jobs WHIS retenidos por un entorno incompleto SHALL quedar `blocked` con el motivo, y los MSBG del mismo manifiesto SHALL ejecutarse. Al terminar, el comando SHALL imprimir los totales planificados, reutilizados, omitidos, bloqueados, completados y fallidos, y las rutas del manifiesto y del índice.

#### Scenario: WHIS no instalado
- **WHEN** se envía un manifiesto con jobs `msbg` y `whis` y falta `GCFBv234` bajo `install_root`
- **THEN** los jobs `whis` quedan `blocked` con el motivo y los `msbg` se ejecutan
