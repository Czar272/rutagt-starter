# ADR-0038: Guardar ventanas de servicio por ruta y tipo de día, con un supuesto declarado mientras falta el horario oficial

| Campo       | Valor      |
| ----------- | ---------- |
| Estado      | Aceptado   |
| Fecha       | 2026-11-30 |
| Decisores   | @Czar272   |
| Tickets     | RGT-45     |
| Reemplaza a | —          |

## Contexto

La unidad de ruteo incluye el calendario ([ADR-0008](0008-unidad-de-ruteo-ruta-variante-sentido-calendario.md)). Lo que se publica hoy no son horarios de salidas, sino **ventanas de servicio**: desde y hasta qué hora opera una ruta en un tipo de día. La única fuente con ese dato es el rutero oficial de la ruta 801 (lunes a sábado 05:30–19:00; domingos y feriados 06:00–18:00, vigente desde marzo de 2025). Las capas de Transmetro y TuBus no tienen campos de horario y la página de Movilidad Urbana no se descarga de forma automática ([ADR-0007](0007-adquirir-datos-solo-por-canales-legitimos.md)).

El esquema no tenía dónde guardarlo: `transit.frequency` exige un intervalo (`headway_seconds`), que no se conoce (RGT-46), y `transit.service_calendar` exige fechas de inicio y fin.

Para el MVP se necesita que todas las rutas tengan horario para que el planificador funcione, sin presentar como oficial lo que no lo es ([ADR-0024](0024-confianza-interna-y-estimaciones-como-rangos.md), [ADR-0031](0031-escala-de-calidad-y-reglas-de-vigencia.md)).

## Decisión

1. **Tabla `transit.service_window`** (migración 0005): una fila por ruta y tipo de día (`monday_friday`, `monday_saturday`, `saturday`, `sunday`, `sunday_holidays`, `holidays`, `daily`), con los días que cubre, la marca de feriados, inicio y fin en segundos desde la medianoche (pueden pasar de 24:00), vigencia (`valid_from`, `valid_to`), calidad y fuente. `calendar.txt`, `calendar_dates.txt` (feriados) y `frequencies.txt` se derivan al exportar GTFS (sprint 8).
2. **Fuentes**:
   - `official`: el horario del rutero oficial (`service_hours`) o un archivo de `data/reference/service_windows/` transcrito a mano de una fuente oficial, con URL, fecha y SHA-256 del documento.
   - `estimated`: un **supuesto declarado del proyecto**, nuevo tipo de fuente `project_assumption`. El supuesto del MVP (`supuesto_mvp.json`) repite el horario de la 801 para toda ruta sin horario oficial.
3. **Prioridad por ruta**: cada ruta toma solo las ventanas de su fuente de mayor calidad; las fuentes no se mezclan. Agregar el horario oficial de una ruta deja de aplicarle el supuesto sin tocarlo. Dos ventanas de la misma calidad que cubren el mismo día son un error de configuración.
4. **Incidencias**: `ventana_supuesta` en cada ruta que usa el supuesto, `sin_ventana_servicio` en la que no tiene ninguna y `ventana_sin_ruta` si un archivo nombra una ruta que no está en el dataset.
5. **Carga**: upsert por (ruta, tipo de día); las ventanas que una ruta deja de tener se borran, como las posiciones de `pattern_stop`.

## Alternativas consideradas

| Alternativa                                    | Ventajas                 | Desventajas                                               | Motivo de descarte                                           |
| ---------------------------------------------- | ------------------------ | --------------------------------------------------------- | ------------------------------------------------------------ |
| Guardar el horario en `route.attributes`       | Sin migración            | No se valida ni se consulta con SQL; sin calidad por fila | No cumple «fuente, vigencia y confianza» por ventana         |
| `frequency` con un intervalo de relleno        | Usa el esquema existente | Inventa un intervalo que se confundiría con uno publicado | RGT-46 exige no presentar frecuencias inventadas             |
| `service_calendar` con un año de vigencia fijo | Directo a GTFS           | Inventa la fecha de fin; no guarda horas                  | Las fechas del feed se deciden al exportar                   |
| Dejar sin horario las rutas sin dato oficial   | Solo datos oficiales     | El MVP no puede planear viajes en 14 de 15 rutas          | El supuesto marcado es más útil, sin engañar sobre su origen |

## Consecuencias

### Positivas

- Todas las rutas tienen horario; la 801 con calidad `official` y el resto marcado como supuesto, visible en incidencias y en la fuente.
- Transcribir un horario oficial es agregar un archivo JSON, sin código.
- Las ventanas guardan vigencia y fuente, como exige el criterio de RGT-45.

### Negativas y riesgos

- El supuesto puede estar equivocado (Transmetro opera con otros horarios). Mitigación: calidad `estimated`, incidencia por ruta y prioridad automática del dato oficial; la interfaz debe mostrarlo como aproximado.
- La lista de feriados no se modela todavía; `holidays` se resuelve al exportar GTFS.
- `project_assumption` no se puede quitar del ENUM sin recrear el tipo; la reversión borra los supuestos y sus incidencias.

## Verificación

- Pruebas unitarias de horas, tipos de día, horario de ruteros, comodín `*`, prioridad por calidad, días repetidos e incidencias.
- Con el fixture real, las 15 rutas tienen ventanas: la 801 `official` y 14 `estimated` con `ventana_supuesta`.
- Pruebas de integración: restricciones de la tabla, horas después de medianoche, carga con fuente y calidad, borrado de ventanas que desaparecen y reversión de la migración 0005.

## Referencias

- [ADR-0008](0008-unidad-de-ruteo-ruta-variante-sentido-calendario.md), [ADR-0024](0024-confianza-interna-y-estimaciones-como-rangos.md), [ADR-0031](0031-escala-de-calidad-y-reglas-de-vigencia.md), [ADR-0036](0036-secuencia-de-paradas-por-variante.md).
- [`data/reference/service_windows/`](../../../data/reference/service_windows/README.md).
- [GTFS Schedule Reference — calendar.txt y frequencies.txt](https://gtfs.org/documentation/schedule/reference/#calendartxt).
