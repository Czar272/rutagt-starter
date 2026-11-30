# Transbordos a pie

Cuánto se camina de una parada a otra para cambiar de ruta, como un **rango** de tiempo, con la distancia y cómo se midió ([ADR-0041](../../../docs/architecture/adr/0041-transbordos-a-pie-con-tiempo-como-rango.md)). El constructor canónico (`rutagt-canonical`) elige, para cada par de paradas, el transbordo de la fuente de mayor calidad.

| Archivo | Fuente | Calidad | Cubre |
| --- | --- | --- | --- |
| `tubus_801.json` | Rutero oficial de la 801, v4, página 3 | `official` | 12 caminatas de la tabla «Cercanía con Transmetro/TuBus», en ambos sentidos |
| `supuesto_mvp.json` | Supuesto del proyecto (no oficial) | `estimated` | Paradas a 300 m o menos en línea recta que agregan una ruta |

## Transcripción del rutero de la 801

- La parada de origen se ubica con el `layer_external_id` del [rutero](../ruteros/tubus_801.json), no con el número de la capa, que está corrido. Una prueba lo verifica.
- «Sentido sur» de la Línea 7 es el andén hacia USAC Periférico y «sentido norte», el andén hacia La Merced (`direction_hint` de la capa). La distancia de cada andén lo confirma: ± 0 min queda a menos de 50 m.
- «± 5 a 7 min Estaciones Industria y Seis 26» se transcribe como dos caminatas con el mismo rango.
- «± 4 min Ruta 305» une la terminal con la parada más cercana de la 305 (`parada-144`, a 339 m).

## Supuesto del MVP

`supuesto_mvp.json` existe solo para que el MVP combine rutas mientras faltan los ruteros oficiales (RGT-49) y la red peatonal de OpenStreetMap (RGT-57). El tiempo va de la línea recta a 1.4 m/s hasta un rodeo del 50 % a 1.0 m/s. Las rutas que solo tienen transbordos supuestos quedan con la incidencia `transbordo_estimado`.

## Formato

La cabecera es igual a la de [`../service_windows/`](../service_windows/README.md). El archivo trae `transfers`, `proximity` o ambos.

Cada entrada de `transfers` tiene:

- `from_stop_id` y `to_stop_id`: paradas físicas canónicas (`location_type` 0), nunca una estación;
- `min_minutes` y `max_minutes`: el rango; si la fuente da un solo valor, ambos son iguales;
- `label`: el texto de la fuente.

Cada entrada vale en ambos sentidos, así que no hay que repetir el par al revés. `proximity` tiene `radius_m`, `fast_speed_mps`, `slow_speed_mps` y `detour_factor`.

Dos fuentes de la misma calidad no pueden dar el mismo par de paradas. Una parada que no existe en el dataset queda con la incidencia `transbordo_sin_parada`.

## Agregar transbordos oficiales

1. Transcribir la tabla de cercanía del rutero o la respuesta oficial, sin evadir bloqueos (ADR-0007), con el documento y su huella.
2. Crear un archivo por fuente con `source_kind` oficial.
3. Ejecutar `uv run rutagt-canonical` y revisar que no aparezca `transbordo_sin_parada`.

Los datos oficiales son de uso público con atribución a la Municipalidad de Guatemala, Dirección de Movilidad Urbana.
