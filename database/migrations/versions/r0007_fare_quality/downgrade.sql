-- Revierte la migración 0007.

ALTER TABLE transit.fare_rule DROP CONSTRAINT fare_rule_product_route_key;

ALTER TABLE transit.fare_product
  DROP CONSTRAINT fare_product_rider_category_check,
  DROP CONSTRAINT fare_product_payment_media_check,
  DROP COLUMN quality_assessed_at,
  DROP COLUMN quality,
  ALTER COLUMN payment_media TYPE text USING array_to_string(payment_media, ',');  -- reversible con string_to_array

COMMENT ON COLUMN transit.fare_product.payment_media IS NULL;
