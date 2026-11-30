# Intervalos entre buses

Cada cuánto pasa una ruta, por tipo de día y franja horaria, como un **rango** (mínimo y máximo) y nunca como horario de salidas ([ADR-0039](../../../docs/architecture/adr/0039-intervalos-como-rangos-por-franja.md), [ADR-0024](../../../docs/architecture/adr/0024-confianza-interna-y-estimaciones-como-rangos.md)). El constructor canónico (`rutagt-canonical`) elige, para cada ruta, las franjas de la fuente de mayor calidad.

| Archivo | Fuente | Calidad | Cubre |
| --- | --- | --- | --- |
| `supuesto_mvp.json` | Supuesto del proyecto (no oficial) | `estimated` | Toda ruta de Transmetro y TuBus sin intervalo oficial: 10–20 min en toda su ventana de servicio |

## Supuesto del MVP

`supuesto_mvp.json` existe solo para que el MVP estime la espera mientras faltan las frecuencias oficiales (RGT-49). Usa el intervalo de 10–20 min del spike de la ruta 801. Cada ruta que lo usa queda con la incidencia `frecuencia_supuesta` y calidad `estimated`. Al agregar el archivo oficial de una ruta, el supuesto deja de aplicarle. Cuando todas las rutas tengan intervalos oficiales, se borra.

## Formato

La cabecera es igual a la de [`../service_windows/`](../service_windows/README.md) (`source_id`, `name`, `source_kind`, `source`, `recorded_at`, `valid_from`, `valid_to`). Cada entrada de `headways` tiene:

- `agency_id` y `route_code` (código oficial, o `*` para las rutas de la agencia sin entrada propia en el archivo);
- `day_type`: los mismos tipos de día que las ventanas de servicio;
- `start` y `end` (`HH:MM`, opcionales y juntos): la franja. Sin ellos, la franja es toda la ventana de servicio de la ruta en ese tipo de día;
- `min_minutes` y `max_minutes`: el rango del intervalo. Si la fuente da un solo valor («cada 15 minutos»), ambos son iguales.

En una ruta, dos franjas de la misma calidad no pueden superponerse en el mismo día y hora. Una franja fuera de la ventana de servicio queda con la incidencia `frecuencia_fuera_de_ventana`.

## Agregar intervalos oficiales

1. Copiar los intervalos por franja de la fuente oficial (página de Movilidad Urbana, respuesta a una solicitud, operador) sin evadir bloqueos (ADR-0007), anotando quién lo afirma y su fecha.
2. Crear un archivo por fuente con `source_kind` oficial y la URL o el documento.
3. Ejecutar `uv run rutagt-canonical` y revisar que la ruta ya no tenga `frecuencia_supuesta`.

Los datos oficiales son de uso público con atribución a la Municipalidad de Guatemala, Dirección de Movilidad Urbana.
