-- Migración 0008: calidad y tiempo como rango de los transbordos (ADR-0041).
-- Un transbordo a pie entre dos paradas guarda su tiempo como rango
-- (mínimo y máximo, ADR-0024), su calidad y cómo se midió la distancia:
-- en línea recta hasta tener la red peatonal (RGT-57).

ALTER TABLE transit.transfer
  ADD COLUMN max_transfer_seconds integer,
  ADD COLUMN distance_method text,
  ADD COLUMN quality transit.observation_quality NOT NULL DEFAULT 'unverified',
  ADD COLUMN quality_assessed_at timestamptz NOT NULL DEFAULT now(),
  ADD CONSTRAINT transfer_max_transfer_seconds_check
    CHECK (max_transfer_seconds >= min_transfer_seconds),
  ADD CONSTRAINT transfer_distance_method_check
    CHECK (distance_method IN ('straight_line', 'network')),
  ADD CONSTRAINT transfer_distinct_stops_check CHECK (from_stop_id <> to_stop_id);

-- Todo transbordo nuevo declara su calidad.
ALTER TABLE transit.transfer ALTER COLUMN quality DROP DEFAULT;

COMMENT ON COLUMN transit.transfer.walking_distance_m
  IS 'Distancia de la caminata; distance_method dice si es en línea recta o por la red peatonal';
