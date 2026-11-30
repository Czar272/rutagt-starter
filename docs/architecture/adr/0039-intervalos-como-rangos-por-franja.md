# ADR-0039: Guardar los intervalos entre buses como rangos por franja, con un supuesto declarado mientras faltan los oficiales

| Campo       | Valor      |
| ----------- | ---------- |
| Estado      | Aceptado   |
| Fecha       | 2026-11-30 |
| Decisores   | @Czar272   |
| Tickets     | RGT-46     |
| Reemplaza a | —          |

## Contexto

El tiempo de espera es la mayor fuente de error del itinerario (spike de la ruta 801, RGT-115). Ninguna fuente disponible publica frecuencias: ni las capas municipales, ni el rutero de la 801, y la página de Movilidad Urbana no se descarga de forma automática ([ADR-0007](0007-adquirir-datos-solo-por-canales-legitimos.md)). Cuando lleguen (RGT-49), lo más probable es que sean afirmaciones del tipo «cada 10 a 15 minutos en hora pico», no horarios de salida.

El criterio de RGT-46 es que las frecuencias no se presenten como horarios exactos, y [ADR-0024](0024-confianza-interna-y-estimaciones-como-rangos.md) obliga a mostrar las estimaciones como rangos. `transit.frequency` exige un viaje (`trip`) y un intervalo único (`headway_seconds`); los viajes se crean al exportar GTFS, con el calendario.

## Decisión

1. **Tabla `transit.headway_band`** (migración 0006): una fila por ruta, tipo de día y franja (`start_seconds`–`end_seconds`), con el intervalo como **rango** (`min_headway_seconds`, `max_headway_seconds`), vigencia, calidad y fuente. Una afirmación de un solo valor («cada 15 minutos») tiene mínimo y máximo iguales.
2. **Archivos de referencia** en `data/reference/frequencies/`, con la misma cabecera que las ventanas de servicio ([ADR-0038](0038-ventanas-de-servicio-por-ruta.md)) y el comodín `*` por agencia. Una entrada sin horas cubre toda la ventana de servicio de la ruta en ese tipo de día.
3. **Supuesto del MVP**: 10–20 min en toda la ventana de cada ruta, el intervalo del spike, como fuente `project_assumption` con calidad `estimated`. Cada ruta toma solo las franjas de su fuente de mayor calidad, así que un intervalo oficial desplaza al supuesto.
4. **Validación**: dos franjas de la misma calidad que se superponen en día y hora son un error de configuración. Las incidencias son `frecuencia_supuesta`, `sin_frecuencia`, `frecuencia_sin_ruta`, `frecuencia_sin_ventana` (entrada sin horas en un tipo de día sin ventana) y `frecuencia_fuera_de_ventana`.
5. **Exportación** (sprint 8): `frequencies.txt` con `exact_times = 0`, que en GTFS significa servicio por intervalo y no horarios exactos. El valor de `headway_secs` que se publique dentro del rango se decide en ese momento; el ruteo usa el rango completo.

## Alternativas consideradas

| Alternativa                              | Ventajas             | Desventajas                                | Motivo de descarte                                                      |
| ---------------------------------------- | -------------------- | ------------------------------------------ | ----------------------------------------------------------------------- |
| Usar `transit.frequency`                 | Ya existe y es GTFS  | Exige viajes y un intervalo único          | No hay viajes antes de exportar; un único valor oculta la incertidumbre |
| Guardar un intervalo único (punto medio) | Simple               | Presenta como exacto un valor estimado     | Contradice ADR-0024 y el criterio de RGT-46                             |
| Dejar sin intervalo las rutas sin dato   | Solo datos oficiales | El planificador no puede estimar la espera | El supuesto marcado es más útil sin engañar sobre su origen             |

## Consecuencias

### Positivas

- El ruteo puede estimar la espera como rango en las 15 rutas y saber cuándo es un supuesto.
- Una frecuencia oficial por franja se agrega con un archivo, sin código.
- Ventanas e intervalos comparten modelo de fuente, calidad y prioridad.

### Negativas y riesgos

- El supuesto de 10–20 min puede estar lejos de la realidad, sobre todo en Transmetro en hora pico. Mitigación: calidad `estimated`, incidencia por ruta y prioridad del dato oficial.
- Las franjas dependen de las ventanas de servicio: si cambia una ventana, la franja sin horas la sigue, pero una franja con horas puede quedar fuera (`frecuencia_fuera_de_ventana`).

## Verificación

- Pruebas unitarias de rangos, franjas derivadas de la ventana, comodín, superposición, prioridad por calidad e incidencias.
- Con el fixture real, las 15 rutas tienen franjas de 10–20 min que coinciden con sus ventanas, sin franjas fuera de ventana.
- Pruebas de integración: restricciones de la tabla, carga como rango y recorte de franjas que desaparecen.

## Referencias

- [ADR-0024](0024-confianza-interna-y-estimaciones-como-rangos.md), [ADR-0031](0031-escala-de-calidad-y-reglas-de-vigencia.md), [ADR-0038](0038-ventanas-de-servicio-por-ruta.md).
- [Informe del spike de la ruta 801](../../research/spike-ruta-801.md).
- [GTFS Schedule Reference — frequencies.txt](https://gtfs.org/documentation/schedule/reference/#frequenciestxt).
