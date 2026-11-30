# ADR-0040: Cargar las tarifas por ruta con calidad y medios de pago, con un supuesto declarado mientras faltan las oficiales

| Campo       | Valor      |
| ----------- | ---------- |
| Estado      | Aceptado   |
| Fecha       | 2026-11-30 |
| Decisores   | @Czar272   |
| Tickets     | RGT-47     |
| Reemplaza a | —          |

## Contexto

El criterio de RGT-47 es que cada ruta piloto calcule costo y medio de pago. Ninguna fuente oficial estructurada publica tarifas ([inventario de cobertura](../../data/inventario-cobertura.md)), y los catálogos de muniguate.com no se descargan de forma automática ([ADR-0007](0007-adquirir-datos-solo-por-canales-legitimos.md)). La prensa y las guías públicas coinciden en Transmetro a Q1 y TuBus a Q5, pagados con Tarjeta Ciudadana o con tarjeta bancaria sin contacto, sin efectivo. Esas notas no son la tarifa autorizada.

El esquema ya tiene `transit.fare_product` (monto, medio de pago, categoría de pasajero, vigencia y fuente) y `transit.fare_rule` (producto por ruta), definidos en la revisión del esquema (D19). Les faltan la calidad ([ADR-0031](0031-escala-de-calidad-y-reglas-de-vigencia.md)) y la posibilidad de declarar varios medios de pago.

## Decisión

1. **Reusar `fare_product` y `fare_rule`** (migración 0007):
   - `payment_media` pasa a ser una lista (`efectivo`, `tarjeta_ciudadana`, `tarjeta_bancaria`);
   - se agregan `quality` y `quality_assessed_at`;
   - `rider_category` se limita a `general`, `adulto_mayor`, `estudiante`, `nino` y `discapacidad`;
   - una regla es única por producto y ruta.
2. **Archivos de referencia** en `data/reference/fares/`, con la misma cabecera que las ventanas y los intervalos ([ADR-0038](0038-ventanas-de-servicio-por-ruta.md), [ADR-0039](0039-intervalos-como-rangos-por-franja.md)):
   - `products` con monto en GTQ como texto con dos decimales, medios de pago y categoría;
   - `rules` que ligan un producto con una ruta o, con `*`, con las rutas de su agencia sin regla propia en la misma categoría.
3. **Supuesto del MVP basado en prensa**: Transmetro Q1 y TuBus Q5, con Tarjeta Ciudadana o tarjeta bancaria. Es una fuente `project_assumption` con calidad `estimated`, y las notas de prensa quedan como evidencia en la procedencia. Por ruta y categoría gana la fuente de mayor calidad, así que una tarifa oficial desplaza al supuesto.
4. **Validación e incidencias**:
   - es error de configuración que dos productos del mismo nivel acepten el mismo medio en la misma ruta y categoría, o que un mismo identificador de producto tenga valores distintos en dos fuentes;
   - las incidencias son `tarifa_supuesta`, `sin_tarifa` (sin tarifa general) y `tarifa_sin_ruta`.
5. **Costo de un itinerario** (`fares.quote`): suma una tarifa por abordaje y da una cotización por cada medio de pago que aceptan todos los tramos, con la peor calidad de las tarifas usadas. Los transbordos integrados se definen en RGT-48.
6. **Carga**: una regla que una ruta deja de usar se borra, y también el producto que queda sin reglas, como las ventanas y franjas que desaparecen.
7. **Exportación** (RGT-51): la correspondencia con GTFS Fares v2 se define al implementar el exportador (D19).

## Alternativas consideradas

| Alternativa                           | Ventajas                           | Desventajas                                  | Motivo de descarte                                                   |
| ------------------------------------- | ---------------------------------- | -------------------------------------------- | -------------------------------------------------------------------- |
| Tabla nueva `route_fare`              | Una fila por ruta y medio          | Duplica `fare_product`/`fare_rule`           | Habría que mapearla a Fares v2 igual; el esquema ya lo resuelve      |
| Supuesto genérico sin apoyo en prensa | No depende de fuentes no oficiales | Se aleja de lo que el usuario paga realmente | El dato de prensa, marcado como supuesto, es más útil sin engañar    |
| Esperar la tarifa oficial             | Solo datos oficiales               | El itinerario no tiene costo hasta RGT-49    | El supuesto marcado cumple el criterio y se reemplaza con un archivo |

## Consecuencias

### Positivas

- Las 15 rutas tienen costo y medios de pago, y el planificador sabe cuándo es un supuesto.
- Una tarifa oficial, una categoría con descuento o un medio de pago nuevo se agregan con un archivo, sin código.
- Ventanas, intervalos y tarifas comparten cabecera, calidad y prioridad por fuente.

### Negativas y riesgos

- La prensa puede estar desactualizada: en 2026 se anunciaron tarifas para rutas nuevas de TuBus. Mitigación: calidad `estimated`, `tarifa_supuesta` por ruta y la pregunta a la Municipalidad en RGT-49.
- Las categorías con descuento (adulto mayor con viajes de cortesía, persona con discapacidad) no están en el supuesto: sus reglas, como los límites diarios, no caben todavía en el modelo.
- Sin transbordos integrados, el costo de un itinerario con varios abordajes puede quedar sobrestimado hasta RGT-48.

## Verificación

- Pruebas unitarias del formato, del comodín por categoría, de la prioridad por calidad, de los medios ambiguos, de las cotizaciones y de las incidencias.
- Con el fixture real, cada ruta cotiza con Tarjeta Ciudadana y con tarjeta bancaria.
- Pruebas de integración de las restricciones nuevas, de la reversión de la migración, de la carga y del reemplazo de un producto.

## Referencias

- [ADR-0031](0031-escala-de-calidad-y-reglas-de-vigencia.md), [ADR-0038](0038-ventanas-de-servicio-por-ruta.md), [ADR-0039](0039-intervalos-como-rangos-por-franja.md).
- [Revisión del esquema canónico](../canonical-schema-review.md) (D19).
- [Plan de producto y datos, §4.6 Tarifas y pagos](../../data/plan-producto-y-datos.md).
- [GTFS Schedule Reference — Fares v2](https://gtfs.org/documentation/schedule/reference/#fare_productstxt).
