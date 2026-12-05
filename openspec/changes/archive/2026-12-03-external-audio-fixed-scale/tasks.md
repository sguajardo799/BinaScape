# Tasks

## 1. Orquestador: validación

- [x] 1.1 En `config/external_audio.py::validate_external_audio_config`, dejar de rechazar `mode: fixed_scale`, mantener el rechazo de un bloque `calibration` ausente y cambiar su mensaje para que nombre los dos modos aceptados. Verificar que las reglas internas de cada modo siguen viniendo de `_validate_hearing_processors`.
- [x] 1.2 Actualizar `tests/test_external_audio_config.py` y verificar con pytest. `test_fixed_scale_is_rejected` pasa a llamarse `test_fixed_scale_is_accepted` y verifica `digital_rms1_spl_db: 96.5`. Agregar:
  - `fixed_scale` sin `digital_rms1_spl_db` → error que nombra `hearing_degradation.calibration.digital_rms1_spl_db`;
  - `fixed_scale` con `presentation_level_db_spl` → error;
  - el mensaje de calibración ausente nombra ambos modos.
- [x] 1.3 En `tests/test_external_audio.py::test_cli_rejects_invalid_config_with_nonzero_exit`, reemplazar la configuración inválida (hoy `fixed_scale`) por una sin bloque `calibration`, y verificar que el exit code sigue siendo 2.

## 2. Orquestador: planificación con escala fija

- [x] 2.1 Agregar tests en `tests/test_external_audio.py` que fijen el comportamiento con `fixed_scale`, y corregir `pipeline/external_audio.py` solo si alguno falla:
  - dos archivos con 20 dB de diferencia digital → ambos con K = 96.5 y Leq por canal que difiere 20 dB;
  - un archivo silencioso → jobs planificados con K definido, sin `calibration_undefined_silent_input`;
  - la `processing_signature` registra `fixed_scale` y `digital_rms1_spl_db`;
  - con `presentation_level`, un archivo silencioso sigue omitido.
- [x] 2.2 Agregar un test de reanudación: una ejecución completada con `presentation_level` y repetida con `fixed_scale` no reutiliza ningún job (backend simulado, como en los tests existentes).

## 3. Documentación

- [x] 3.1 En `apps/orchestrator/README.md`, sección `degrade-directory`:
  - la calibración es obligatoria con dos modos y una guía de cuándo usar cada uno;
  - cómo fijar K con `fixed_scale` midiendo la cadena (`digital_rms1_spl_db = k_play_db`, con enlace a la guía);
  - el tratamiento de archivos silenciosos según el modo, en la tabla de motivos.

  Actualizar los comentarios de `examples/example_config_external_audio.yml` con la alternativa `fixed_scale`, sin cambiar sus valores. Verificar que `test_readme_documents_the_example_config_verbatim` sigue pasando.
- [x] 3.2 En `docs/guides/calibration-simulator-validation.md`:
  - §2: para audífonos circumaurales, acoplador IEC 60318-1 o simulador de cabeza (IEC 60318-4 es para inserción), ponderación Z y Leq, y promedio de canales si difieren ≤ 1 dB, o corregir la cadena si difieren más;
  - §4: cuándo usar `fixed_scale` en lugar de `presentation_level`;
  - la nota sobre `degrade-directory`: con estímulos ya mezclados a escala común, `fixed_scale` con `digital_rms1_spl_db = k_play_db` permite reproducir las salidas sin ganancia y no requiere aplicar `K − k_play_db` a mano.

  Verificar que los enlaces relativos resuelven.
- [x] 3.3 Actualizar las referencias al modo obligatorio en:
  - `docs/architecture/data-flow.md` §3b;
  - `docs/architecture/contracts.md` (jobs de audio externo);
  - `docs/guides/calibration-nn-dataset.md` §6b;
  - `apps/orchestrator/ARCHITECTURE.md` y `AGENTS.md`;
  - `README.md` raíz.

  Verificar que `grep` de "presentation_level" en esos archivos no deja ninguna afirmación de que es el único modo, y que los tests de documentación pasan.

## 4. Verificación integrada

- [x] 4.1 Ejecutar por separado `apps/orchestrator/tests` y `apps/clarity-backend/tests` y verificar que no aparecen fallas nuevas. `test_circuit_reset.py` es inestable desde antes; si falla, comparar contra `develop`. Ejecutar además mypy sobre `apps/orchestrator/src` y verificar que no agrega errores respecto de la línea base.
- [x] 4.2 Prueba real: ejecutar `degrade-directory --submit` sobre `C:\Tesis\PruebasAuditivas\output` con `fixed_scale` y un K provisional (por ejemplo, el que deja la voz a 65 dB SPL), en un `output_dir` nuevo. Verificar con un script que, dentro de cada procesador, la diferencia de Leq de entrada entre condiciones de SNR se conserva en el K común (Leq por canal de los sidecars). La degradación definitiva queda pendiente del K medido por el usuario.
- [x] 4.3 Ejecutar `openspec validate external-audio-fixed-scale --strict` y verificar que no hay errores.

## Workflow follow-up

- Archivar primero `external-audio-degradation` y después este cambio: sus deltas `RENAMED`/`MODIFIED` requieren la capacidad en `openspec/specs/`.
- Volver a degradar los estímulos con el K medido de la cadena HD600 cuando esté disponible.
