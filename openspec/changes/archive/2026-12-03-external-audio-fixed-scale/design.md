# Design

## Context

Ver `proposal.md` (Why). Estado actual, tras el cambio `external-audio-degradation`:

- **Validación.** `config/external_audio.py::validate_external_audio_config` rechaza `calibration` ausente y cualquier `mode` distinto de `presentation_level`. Las reglas internas de cada modo las aplica `_validate_hearing_processors`, compartida con renders. Esa función ya exige `digital_rms1_spl_db` con `fixed_scale` y rechaza los campos de `presentation_level` en ese modo.
- **Cálculo de K.** `pipeline/level_calibration.py::compute_render_calibration` ya soporta `fixed_scale`: K = `digital_rms1_spl_db`, con `status: ok` aunque la entrada sea silenciosa, y Leq por canal `K + 10·log10(ms)`.
- **Firma.** `effective_calibration` ya registra `configured.digital_rms1_spl_db` e `is_default: false` en la `processing_signature`.
- **Planificación.** `pipeline/external_audio.py::_inspect_file` omite con `calibration_undefined_silent_input` solo cuando `status != "ok"`, así que con `fixed_scale` un archivo silencioso ya se planificaría.
- **Backend.** MSBG y WHIS ya procesan canales silenciosos y los dejan en silencio (`msbg.py` y `whis.py`, campo `silent`).
- **Guía de medición.** `docs/guides/calibration-simulator-validation.md` §2 ya describe cómo medir `k_play_db` (tono de 1 kHz a −26 dBFS RMS, `k_play_db = L + 26`). Su §4 recomienda `presentation_level` para estímulos de escucha y menciona `fixed_scale` solo para conservar la ganancia relativa entre renders.

## Goals / Non-Goals

**Goals:**
- Que un conjunto con escala digital común se simule conservando sus diferencias de nivel.
- Que el K de `fixed_scale` pueda ser el nivel medido de la cadena de reproducción, de modo que las salidas se reproduzcan sin ganancia adicional.
- Mantener la calibración obligatoria y explícita en este modo.

**Non-Goals:**
- Un K distinto por canal. La simulación usa una sola escala para ambos oídos, como en renders.
- Calibración por nivel de habla activa (ITU-T P.56) o por subconjuntos de archivos.
- Cambios en el flujo de renders, en el backend o en `export-presentation`.

## Decisions

### D1. Relajar solo la restricción de modo del validador externo
`validate_external_audio_config` deja de rechazar `fixed_scale`. Sigue exigiendo un bloque `calibration` y sigue delegando las reglas internas de cada modo en `_validate_hearing_processors`, que ya produce `hearing_degradation.calibration.digital_rms1_spl_db es obligatorio con mode=fixed_scale`. El mensaje de bloque ausente pasa a nombrar los dos modos. **Alternativa descartada:** un modo nuevo, por ejemplo `measured_playback`, con `k_play_db` por canal. Sería más expresivo, pero el modelo de simulación usa un solo K, así que un K por canal no tendría efecto real sin cambiar el backend.

### D2. Sin cambios de código en la planificación
El cálculo de K, la firma y la omisión de silencio ya dependen del modo a través de `compute_render_calibration` y de `status`. Las tareas agregan tests que fijan ese comportamiento con `fixed_scale` (K común, diferencias de nivel conservadas, archivo silencioso planificado) en vez de modificar `external_audio.py`. Si un test muestra lo contrario, se corrige allí.

### D3. Archivo silencioso con `fixed_scale`: se procesa, no se omite
Con un K definido, el archivo tiene un SPL de entrada determinado (silencio) y los procesadores ya lo manejan. Omitirlo sería inconsistente con el flujo de renders, que con `fixed_scale` tampoco omite renders silenciosos. Un sweep o un estímulo con un canal mudo es un caso legítimo.

### D4. Cómo obtener K: reutilizar la medición de `k_play_db`
La documentación define el K de `fixed_scale` para audio ya mezclado a escala común como el nivel medido de la cadena: `digital_rms1_spl_db = k_play_db` (§2 de la guía de validación).
- Si los canales difieren en no más de 1 dB, se usa el promedio.
- Si difieren más, se corrige la colocación o el balance de la cadena antes de degradar, porque un solo K no puede representar una cadena desequilibrada.

Con ese K, el WAV degradado se reproduce tal cual por esa misma cadena, sin ganancia adicional, y la pérdida se simuló al SPL de escucha. Antes de degradar hay que verificar el nivel resultante del estímulo de interés (`K + nivel digital en dBFS`, por ejemplo de la voz). Si no es el deseado, se ajusta el volumen de la cadena y se vuelve a medir: K no se corrige a mano.

Para audífonos circumaurales como los HD600, la guía indicará como acoplador el IEC 60318-1 o un simulador de cabeza. El IEC 60318-4 que se menciona hoy como ejemplo corresponde a auriculares de inserción.

### D5. Guía de cuándo usar cada modo
- `presentation_level`: archivos independientes cuyo nivel digital no tiene significado común, como corpus de distintas fuentes.
- `fixed_scale`: conjuntos mezclados con una ganancia común, cuya relación de nivel entre archivos es parte del diseño, como estímulos con SNR controlada. Se documenta en el README del orquestador, en `data-flow.md`, en `contracts.md` y en las dos guías de calibración.

## Risks / Trade-offs

- [Un K que no corresponde a la escucha real simula todo el conjunto a un nivel equivocado, de forma pareja] → No hay valor por defecto, y la documentación exige medir la cadena y verificar el nivel del estímulo.
- [El volumen de la cadena cambia después de degradar] → La guía indica fijar el volumen y repetir la medición y la degradación si cambia; el K usado queda en cada sidecar.
- [Un mismo `output_dir` reprocesado con otro modo o K] → La firma incluye la calibración configurada, así que nada se reutiliza por error.

## Migration Plan

No hay migración: las configuraciones `presentation_level` siguen siendo válidas e idénticas. Orden de archivo: primero `external-audio-degradation`, que crea la capacidad en `openspec/specs/`, y después este cambio, cuyos deltas `RENAMED` y `MODIFIED` requieren que la capacidad exista. Para revertir basta con restaurar el rechazo de `fixed_scale` en el validador.
