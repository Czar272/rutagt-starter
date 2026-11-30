# ADR-0037: Separar cada variante en sus sentidos en la parada terminal del rutero y no deducir el sentido sin ella

| Campo       | Valor      |
| ----------- | ---------- |
| Estado      | Aceptado   |
| Fecha       | 2026-11-30 |
| Decisores   | @Czar272   |
| Tickets     | RGT-44     |
| Reemplaza a | —          |

## Contexto

La unidad de ruteo es ruta + variante + sentido + calendario ([ADR-0008](0008-unidad-de-ruteo-ruta-variante-sentido-calendario.md)): un `route_pattern` es una variante **en un sentido**, con `direction_id`, `headsign`, trazado y secuencia. El calendario queda para las ventanas de servicio (RGT-45).

En el snapshot vigente (`20261126T181403Z`), las 20 variantes de Transmetro y TuBus se publican como circuitos: el trazado termina donde empieza y la secuencia de [ADR-0036](0036-secuencia-de-paradas-por-variante.md) recorre la ida y el regreso. Las capas no dicen dónde cambia el sentido. Solo el rutero oficial lo dice: declara la parada terminal (en la ruta 801, la 087, posición 25 de 47, a 9,9 km de un circuito de 19,9 km) y su nombre tiene la forma «Origen / Terminal».

Además, las variantes «Directo» y «Exprés» de Transmetro (12001, 12002 y 18002) tienen el mismo trazado y las mismas paradas que otra variante de su línea: la capa no dice qué paradas omiten.

## Decisión

El constructor canónico ([ADR-0035](0035-constructor-canonico-y-carga-idempotente.md)) separa los sentidos después de secuenciar:

1. **Con terminal**: si la variante tiene `terminal_stop_id` (del rutero), su trazado es un circuito y la terminal no es la primera ni la última parada, se reemplaza por dos patrones:
   - `<variante>.0` (`direction_id` 0): del origen del rutero a la terminal.
   - `<variante>.1` (`direction_id` 1): de la terminal de regreso al origen, que se repite como última parada para que cada viaje vaya de terminal a terminal.
2. **Trazado por sentido**: cada sentido recibe `<agencia>:shape:<variante>.<sentido>`, el tramo del circuito entre la posición de su primera y su última parada, con la calidad del trazado original. Las distancias (`shape_dist_traveled_m`) se miden desde el inicio del tramo; si no crecen, quedan vacías como en ADR-0036. El trazado completo se conserva: es el registro publicado.
3. **Destino** (`headsign`): del nombre del rutero; el sentido 0 va hacia la terminal y el 1 hacia el origen. Si el nombre no tiene exactamente dos extremos, queda vacío.
4. **Sin terminal**: la variante queda entera, con `direction_id` vacío y la incidencia `sentido_sin_dividir` (warning), con el motivo `sin_terminal`, `trazado_abierto` o `terminal_en_extremo`. El sentido no se deduce del trazado.
5. **Variantes**: `is_express` se marca en las variantes «Directo» o «Exprés» según su nombre oficial. Las variantes de una ruta con las mismas paradas en el mismo orden quedan con `variante_igual` (warning), apuntando a la primera.

`attributes.variant_pattern_id` de cada sentido apunta a la variante completa (`tubus:pattern:801`), que en la base pasa a `retired` al dejar de estar en el dataset. Las incidencias de secuencia (ADR-0036) siguen refiriéndose a la variante completa.

## Alternativas consideradas

| Alternativa                                          | Ventajas                  | Desventajas                                                      | Motivo de descarte                                                   |
| ---------------------------------------------------- | ------------------------- | ---------------------------------------------------------------- | -------------------------------------------------------------------- |
| Deducir la terminal como la parada más lejana        | Divide las 20 variantes   | Se equivoca en circuitos reales (Línea 1 en el Centro Histórico) | Un sentido equivocado manda al usuario al andén contrario (ADR-0008) |
| Dividir solo las paradas y compartir el trazado      | Más simple                | Cada viaje en GTFS dibujaría el circuito entero                  | El trazado de un viaje debe ser su recorrido                         |
| Mantener la variante entera con `direction_id` 0     | No cambia identificadores | Declara un sentido que no se conoce                              | `direction_id` vacío dice la verdad                                  |
| Identificar los sentidos como `801-ida`/`801-vuelta` | Legible                   | Atado al idioma y a que haya exactamente «ida» y «vuelta»        | `.0`/`.1` coincide con `direction_id`, como los andenes `.1`, `.2`   |

## Consecuencias

### Positivas

- La ruta 801 queda con dos patrones `official` inequívocos, terminal a terminal, listos para `trips.txt` y `stop_times.txt`.
- Agregar el rutero de otra variante, con su terminal, la divide sin cambiar código.
- Las variantes sin sentido conocido y las que no se distinguen por sus paradas quedan visibles como incidencias.

### Negativas y riesgos

- 19 de 20 variantes siguen sin sentido hasta recibir sus ruteros (RGT-49). El ruteo puede usarlas como circuito, pero sin `headsign`.
- Los identificadores de la 801 cambian (`tubus:pattern:801` → `.0` y `.1`). Lo que guarde el identificador anterior debe seguir `variant_pattern_id`.
- `is_express` depende del nombre publicado; un nombre sin «Directo» ni «Exprés» no se marca.

## Verificación

- Pruebas unitarias de recorte de trazados (incluido el cruce del inicio del circuito), destinos, división, distancias y motivos para no dividir.
- Con el fixture real, la ida (25 paradas) y el regreso (24) de la 801 reproducen juntos la revisión de RGT-127 47 de 47, con distancias desde 0 y la terminal 087 en ambos.
- Pruebas de integración: `direction_id`, `headsign` e `is_express` se cargan, y la variante entera pasa a `retired` al dividirse.

## Referencias

- [ADR-0008](0008-unidad-de-ruteo-ruta-variante-sentido-calendario.md), [ADR-0035](0035-constructor-canonico-y-carga-idempotente.md), [ADR-0036](0036-secuencia-de-paradas-por-variante.md).
- [GTFS Schedule Reference — trips.txt](https://gtfs.org/documentation/schedule/reference/#tripstxt) (`direction_id`, `trip_headsign`, `shape_id`).
