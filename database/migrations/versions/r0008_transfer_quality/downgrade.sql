-- Revierte la migración 0008.

ALTER TABLE transit.transfer
  DROP CONSTRAINT transfer_distinct_stops_check,
  DROP CONSTRAINT transfer_distance_method_check,
  DROP CONSTRAINT transfer_max_transfer_seconds_check,
  DROP COLUMN quality_assessed_at,
  DROP COLUMN quality,
  DROP COLUMN distance_method,
  DROP COLUMN max_transfer_seconds;

COMMENT ON COLUMN transit.transfer.walking_distance_m IS NULL;
