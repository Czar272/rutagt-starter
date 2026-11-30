# Tarifas y medios de pago

Cuánto cuesta abordar cada ruta y con qué medios se paga, por categoría de pasajero ([ADR-0040](../../../docs/architecture/adr/0040-tarifas-por-ruta-con-calidad-y-medios-de-pago.md)). El constructor canónico (`rutagt-canonical`) elige, para cada ruta y categoría, los productos de la fuente de mayor calidad.

| Archivo | Fuente | Calidad | Cubre |
| --- | --- | --- | --- |
| `supuesto_mvp.json` | Supuesto del proyecto basado en prensa (no oficial) | `estimated` | Tarifa general de toda ruta de Transmetro (Q1) y TuBus (Q5), con Tarjeta Ciudadana o tarjeta bancaria |

## Supuesto del MVP

`supuesto_mvp.json` existe solo para que el MVP calcule el costo mientras falta la tarifa oficial (RGT-49). Toma los montos y medios de pago que reportan la prensa y las guías públicas; las notas quedan en `source.evidence`. Cada ruta que lo usa queda con la incidencia `tarifa_supuesta` y calidad `estimated`. Cuando una ruta tenga su tarifa oficial, el supuesto deja de aplicarle, y cuando todas la tengan, se borra.

## Formato

La cabecera es igual a la de [`../service_windows/`](../service_windows/README.md) (`source_id`, `name`, `source_kind`, `source`, `recorded_at`, `valid_from`, `valid_to`).

Cada entrada de `products` tiene:

- `product_code` y `agency_id`: el producto es `<agency_id>:fare:<product_code>`;
- `name`;
- `amount`: monto en quetzales con dos decimales, como texto («5.00»);
- `payment_media`: lista de `efectivo`, `tarjeta_ciudadana` o `tarjeta_bancaria`;
- `rider_category` (opcional, `general` por defecto): `general`, `adulto_mayor`, `estudiante`, `nino` o `discapacidad`.

Cada entrada de `rules` tiene `agency_id`, `product_code` y `route_code`: el código oficial de la ruta, o `*` para las rutas de la agencia sin regla propia en el archivo para la misma categoría de pasajero.

En una ruta y categoría, dos productos de la misma calidad no pueden aceptar el mismo medio de pago. Toda ruta necesita una tarifa `general`; si no, queda con la incidencia `sin_tarifa`.

## Agregar tarifas oficiales

1. Copiar la tarifa autorizada de la fuente oficial (acuerdo municipal, respuesta a una solicitud, operador) sin evadir bloqueos (ADR-0007), anotando el documento y su fecha.
2. Crear un archivo por fuente con `source_kind` oficial y la URL o el documento.
3. Ejecutar `uv run rutagt-canonical` y revisar que la ruta ya no tenga `tarifa_supuesta`.

Los datos oficiales son de uso público con atribución a la Municipalidad de Guatemala, Dirección de Movilidad Urbana.
