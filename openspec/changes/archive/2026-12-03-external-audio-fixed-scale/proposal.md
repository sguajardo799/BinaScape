# Proposal

## Why

`degrade-directory` (cambio `external-audio-degradation`) solo acepta `calibration.mode: presentation_level`, que calcula un K por archivo para que todos queden al mismo nivel total. Eso es correcto para corpus cuyos archivos son independientes, pero borra las diferencias de nivel de conjuntos que ya comparten una escala digital común.

El primer uso real lo mostró. Los estímulos de la prueba auditiva de habla en ruido (`C:\Tesis\PruebasAuditivas\output`) tienen la voz fija, el ruido escalado según la SNR y una única ganancia global para todo el conjunto. Su nivel digital varía 20,6 dB, unos 5 dB por paso de SNR. Con `presentation_level`, la voz se simula unos 19 dB más baja en SNR −20 que en SNR 0, y como la pérdida auditiva depende del nivel, eso altera el resultado de la prueba.

## What Changes

- `degrade-directory` acepta también `calibration.mode: fixed_scale`, con `digital_rms1_spl_db` obligatorio. K es ese valor y es el mismo para todos los archivos, así que conserva las diferencias de nivel entre ellos.
- La calibración sigue siendo obligatoria y explícita. Un bloque `calibration` ausente sigue rechazándose, y no se usa el valor por defecto de 90 dB del flujo de renders. `presentation_level` sigue disponible y no cambia.
- Con `fixed_scale`, un archivo silencioso tiene K definido. Se procesa como en el flujo de renders, en vez de omitirse con `calibration_undefined_silent_input`; esa omisión sigue aplicándose con `presentation_level`.
- Documentación: cuándo usar cada modo, y cómo obtener K midiendo la cadena de reproducción. El procedimiento es un tono de 1 kHz a −26 dBFS RMS medido en un oído artificial o acoplador IEC 60318 o en un simulador de cabeza, con ponderación Z, y `K = L + 26`. Con ese K, los WAV degradados se reproducen sin ganancia adicional.
- Compatibilidad:
  - Las configuraciones `presentation_level` existentes no cambian.
  - Pasar de un modo a otro cambia la `processing_signature`, así que los resultados previos no se reutilizan.
  - El flujo de renders no cambia.

## Capabilities

### New Capabilities

### Modified Capabilities
- `external-audio-degradation`: la calibración obligatoria admite `fixed_scale` además de `presentation_level`. La escala efectiva y el tratamiento de entradas silenciosas se definen por modo. Esta capacidad la introduce el cambio `external-audio-degradation`, todavía sin archivar: este cambio se archiva después de él.

## Impact

- `apps/orchestrator`:
  - `config/external_audio.py`: validación del modo.
  - Planificación de `pipeline/external_audio.py`, revisada y sin cambio esperado, porque `compute_render_calibration` ya soporta `fixed_scale`.
  - Tests de configuración y de planificación.
  - README, ejemplo de configuración, `ARCHITECTURE.md` y `AGENTS.md`.
- `docs/`:
  - `architecture/data-flow.md` y `architecture/contracts.md`.
  - Guías de calibración: validación de simuladores, con el procedimiento de medición de K, y datasets para redes.
- `apps/clarity-backend`: sin cambios, porque ya recibe K en el job y procesa canales silenciosos.
- Sin dependencias nuevas.
