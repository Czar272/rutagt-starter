-- Migración 0006: intervalos entre buses por ruta y franja (ADR-0039).
-- Guarda cada cuánto pasa una ruta como un rango (mínimo y máximo), nunca
-- como horario de salidas (ADR-0024). `transit.frequency` exige viajes
-- (`trip`) y un intervalo único; `frequencies.txt` se deriva al exportar GTFS
-- con `exact_times = 0`.

CREATE TABLE transit.headway_band (
  route_id               text NOT NULL REFERENCES transit.route ON DELETE CASCADE,
  -- Mismos tipos de día que transit.service_window.
  day_type               text NOT NULL CHECK (day_type ~ '^[a-z]+(_[a-z]+)*$'),
  start_seconds          integer NOT NULL CHECK (start_seconds >= 0),
  end_seconds            integer NOT NULL,
  min_headway_seconds    integer NOT NULL CHECK (min_headway_seconds > 0),
  max_headway_seconds    integer NOT NULL,
  valid_from             date NOT NULL,
  valid_to               date,
  quality                transit.observation_quality NOT NULL,
  quality_assessed_at    timestamptz NOT NULL DEFAULT now(),
  source_id              text NOT NULL REFERENCES provenance.data_source ON DELETE RESTRICT,
  loaded_by_run          text,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (route_id, day_type, start_seconds),
  CHECK (end_seconds > start_seconds),
  CHECK (max_headway_seconds >= min_headway_seconds),
  CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

CREATE INDEX headway_band_source_id_idx ON transit.headway_band (source_id);

CREATE TRIGGER set_updated_at BEFORE UPDATE ON transit.headway_band
  FOR EACH ROW EXECUTE FUNCTION public.rutagt_set_updated_at();

COMMENT ON TABLE transit.headway_band
  IS 'Intervalo entre buses (rango mínimo–máximo) por ruta, tipo de día y franja (ADR-0039)';
