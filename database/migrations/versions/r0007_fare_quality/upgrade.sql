-- Migración 0007: calidad y medios de pago de las tarifas (ADR-0040).
-- `fare_product` guarda el monto de un producto tarifario con su fuente; ahora
-- también su calidad (un supuesto del MVP es `estimated`) y la lista de medios
-- de pago que acepta. `fare_rule` liga cada producto con sus rutas, una vez.

ALTER TABLE transit.fare_product
  ALTER COLUMN payment_media TYPE text[]
    USING string_to_array(payment_media, ','),
  ADD COLUMN quality transit.observation_quality NOT NULL DEFAULT 'unverified',
  ADD COLUMN quality_assessed_at timestamptz NOT NULL DEFAULT now(),
  ADD CONSTRAINT fare_product_payment_media_check CHECK (
    cardinality(payment_media) > 0
    AND payment_media <@ ARRAY['efectivo', 'tarjeta_ciudadana', 'tarjeta_bancaria']
  ),
  ADD CONSTRAINT fare_product_rider_category_check CHECK (
    rider_category IN ('general', 'adulto_mayor', 'estudiante', 'nino', 'discapacidad')
  );

-- Toda tarifa nueva declara su calidad.
ALTER TABLE transit.fare_product ALTER COLUMN quality DROP DEFAULT;

ALTER TABLE transit.fare_rule
  ADD CONSTRAINT fare_rule_product_route_key UNIQUE (fare_product_id, route_id);

COMMENT ON COLUMN transit.fare_product.payment_media
  IS 'Medios de pago que acepta el producto (ADR-0040)';
