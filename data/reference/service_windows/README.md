# Ventanas de servicio

Inicio y fin de operación por ruta y tipo de día ([ADR-0038](../../../docs/architecture/adr/0038-ventanas-de-servicio-por-ruta.md)). El constructor canónico (`rutagt-canonical`) las combina con el horario de los ruteros oficiales (`service_hours` en `../ruteros/`) y elige, para cada ruta, las ventanas de la fuente de mayor calidad.

| Archivo             | Fuente                         | Calidad     | Cubre                                         |
| ------------------- | ------------------------------ | ----------- | --------------------------------------------- |
| `supuesto_mvp.json` | Supuesto del proyecto (no oficial) | `estimated` | Toda ruta de Transmetro y TuBus sin horario oficial |

El horario de la ruta 801 sale de su rutero oficial (`official`) y tiene prioridad sobre el supuesto.

## Supuesto del MVP

`supuesto_mvp.json` existe solo para que el MVP funcione mientras faltan los horarios oficiales (RGT-49). Repite el horario del rutero de la 801 para todas las rutas. Cada ruta que lo usa queda con la incidencia `ventana_supuesta` y calidad `estimated`, y nunca se presenta como horario oficial (ADR-0024, ADR-0031). Al llegar el horario oficial de una ruta, basta con agregar su archivo: el supuesto deja de aplicarse a esa ruta sin tocarlo. Cuando todas las rutas tengan horario oficial, se borra.

## Formato

- `source_id`: identificador de la fuente en `provenance.data_source` (minúsculas y guiones bajos).
- `source_kind`: `official_open_data`, `official_request` u `operator_partnership` para datos oficiales (calidad `official`); `project_assumption` para un supuesto (calidad `estimated`).
- `source`: documento, URL, autoridad y validación de la transcripción. Si hay un archivo oficial (PDF, imagen), `document_sha256` es su SHA-256.
- `recorded_at`: fecha de la transcripción o del supuesto. `valid_from` y `valid_to` (opcional): vigencia de los horarios, `AAAA-MM-DD`.
- `windows`: una entrada por ruta y tipo de día:
  - `agency_id` y `route_code` (código oficial de la ruta, o `*` para todas las rutas de la agencia sin entrada propia en el archivo);
  - `day_type`: `monday_friday`, `monday_saturday`, `saturday`, `sunday`, `sunday_holidays`, `holidays` o `daily`;
  - `start` y `end`: `HH:MM`; pueden pasar de `24:00` si el servicio cruza la medianoche.

En una ruta, los tipos de día de una misma calidad no pueden cubrir dos veces el mismo día.

## Agregar horarios oficiales

1. Copiar el horario de la fuente oficial (página de Movilidad Urbana, rutero PDF o respuesta a una solicitud) sin evadir bloqueos (ADR-0007).
2. Crear un archivo por fuente, por ejemplo `muniguate_horarios_transmetro_2026.json`, con `source_kind` oficial, URL, fecha de consulta y `document_sha256` si hay documento.
3. Ejecutar `uv run rutagt-canonical` y revisar que la ruta ya no tenga `ventana_supuesta`.

Los horarios oficiales son de uso público con atribución a la Municipalidad de Guatemala, Dirección de Movilidad Urbana.
