# ADR-0041: Modelar los transbordos a pie con tiempo como rango, del rutero oficial y por cercanía mientras faltan otras fuentes

| Campo       | Valor      |
| ----------- | ---------- |
| Estado      | Aceptado   |
| Fecha       | 2026-11-30 |
| Decisores   | @Czar272   |
| Tickets     | RGT-48     |
| Reemplaza a | —          |

## Contexto

El criterio de RGT-48 es que los transbordos piloto tengan distancia, tiempo y evidencia. La única fuente es la página 3 del rutero oficial de la 801 ([informe del spike](../../research/spike-ruta-801.md)). Su tabla «Cercanía con Transmetro/TuBus a minutos caminando» da 11 caminatas: 10 a estaciones de la Línea 7 y del Trébol, Santa Cecilia, Industria y Seis 26, y 1 a la ruta 305 de TuBus. El tiempo es aproximado («± 4 min», «± 5 a 7 min»). Las otras 14 rutas no tienen fuente, y la red peatonal de OpenStreetMap llega en RGT-57.

`transit.transfer` ya existe (paradas de origen y destino, `min_transfer_seconds`, `walking_distance_m`, notas y fuente), pero no guarda calidad, rango de tiempo ni cómo se midió la distancia.

## Decisión

1. **Migración 0008** sobre `transit.transfer`:
   - agrega `max_transfer_seconds`, `distance_method` (`straight_line` o `network`), `quality` y `quality_assessed_at`;
   - rechaza transbordos a la misma parada.
2. **Transcripción del rutero** en `data/reference/transfers/tubus_801.json` (`official_open_data`, con la huella del PDF):
   - cada caminata une dos paradas físicas canónicas, con su tiempo en minutos como rango y el texto original;
   - vale en ambos sentidos;
   - las paradas se ubican con el `layer_external_id` del rutero, porque la numeración de la capa está corrida;
   - «sentido sur» de la Línea 7 es el andén hacia USAC Periférico y «sentido norte», el andén hacia La Merced (`direction_hint`), lo que coincide con la distancia de cada andén;
   - «ruta 305» es su parada más cercana a la terminal, a 339 m.
3. **Supuesto por cercanía** (`supuesto_mvp.json`, `project_assumption`, `estimated`):
   - entre paradas físicas a 300 m o menos en línea recta, cuando la de llegada ofrece una ruta que la de salida no tiene;
   - el tiempo va de la línea recta a 1.4 m/s hasta un rodeo del 50 % a 1.0 m/s;
   - los parámetros viven en el archivo, no en el código.
4. **Prioridad y validación**:
   - por par de paradas gana la fuente de mayor calidad, así que el rutero desplaza al supuesto;
   - es error de configuración que dos fuentes del mismo nivel den el mismo par;
   - las incidencias son `transbordo_sin_parada`, `sin_transbordo` y `transbordo_estimado`.
5. **Distancia en línea recta** hasta tener la red peatonal: `distance_method` lo declara, y el tiempo del rutero ya incluye pasarelas y rodeos.
6. **Carga**: un transbordo que deja de existir desde una parada del dataset se borra, como las ventanas y franjas.
7. **Tarifa**: el costo sigue siendo una tarifa por abordaje ([ADR-0040](0040-tarifas-por-ruta-con-calidad-y-medios-de-pago.md)). Si hay transbordo integrado sin pago nuevo es una pregunta abierta para la Municipalidad (RGT-49).

## Alternativas consideradas

| Alternativa                               | Ventajas                          | Desventajas                                              | Motivo de descarte                                                           |
| ----------------------------------------- | --------------------------------- | -------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Solo los 11 transbordos de la 801         | Solo datos oficiales              | El resto de la red no combina rutas                      | El supuesto marcado es más útil y se reemplaza por pares                     |
| Transbordo a la estación y no al andén    | No interpreta «sentido sur/norte» | Pierde qué andén queda al lado; el tiempo sería falso    | El `direction_hint` de la capa resuelve el sentido y cuadra con la distancia |
| Agregar la cercanía al archivo del rutero | Un archivo por documento          | Mezcla secuencia y transbordos; no sirve a otras fuentes | Un formato propio admite ruteros, supuestos y futuras fuentes                |
| Calcular caminatas sobre OpenStreetMap ya | Distancias reales                 | Requiere la red peatonal (RGT-57)                        | Fuera del alcance de este ticket                                             |

## Consecuencias

### Positivas

- Las 15 rutas tienen transbordos, y el planificador sabe cuáles son oficiales.
- Un rutero nuevo o una fuente de caminatas se agrega con un archivo, sin código.
- La distancia y el tiempo quedan como datos separados, listos para reemplazarse con la red peatonal.

### Negativas y riesgos

- El supuesto ignora pasarelas, barrancos y vías rápidas: en el Trébol, el rutero dice 9 min para 193 m en línea recta. Mitigación: calidad `estimated`, rango amplio, `transbordo_estimado` y RGT-57.
- La transcripción depende de los identificadores de las paradas canónicas: si la capa cambia la numeración, aparece `transbordo_sin_parada`.
- La interpretación de «sentido sur/norte» y de la parada de la ruta 305 es del proyecto. Se documenta en la fuente y se pregunta a la Municipalidad.

## Verificación

- Pruebas unitarias del formato, de ambos sentidos, de la cercanía que agrega rutas, del radio, de la prioridad por calidad, de los pares repetidos y de las incidencias.
- Con el fixture real, cada caminata transcrita sale de la parada que numera el rutero.
- Con el snapshot vigente: 24 transbordos oficiales y 423 estimados; ninguna ruta sin transbordo.
- Pruebas de integración de las restricciones nuevas, de la carga y del recorte.

## Referencias

- [ADR-0024](0024-confianza-interna-y-estimaciones-como-rangos.md), [ADR-0031](0031-escala-de-calidad-y-reglas-de-vigencia.md), [ADR-0036](0036-secuencia-de-paradas-por-variante.md).
- [Rutero oficial de la ruta 801, versión 4](https://www.muniguate.com/movilidadurbana/wp-content/uploads/sites/33/2025/06/V4-Mapa-y-Rutero-individual-Ruta-801-c.pdf), página 3.
- [GTFS Schedule Reference — transfers.txt](https://gtfs.org/documentation/schedule/reference/#transferstxt).
