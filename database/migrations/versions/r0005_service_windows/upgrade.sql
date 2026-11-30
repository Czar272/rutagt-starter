-- Migración 0005: ventanas de servicio por ruta y tipo de día (ADR-0038).
-- Guarda el inicio y el fin de operación publicados (o supuestos) sin
-- inventar intervalos: `transit.frequency` exige `headway_seconds` y
-- `transit.service_calendar` exige fechas de inicio y fin. Al exportar GTFS se
-- derivan `calendar.txt` y `frequencies.txt` de estas ventanas.

-- Supuestos declarados por el proyecto (p. ej., el horario del MVP mientras
-- no hay dato oficial). Su calidad nunca supera `estimated` (ADR-0031).
-- El valor nuevo no se usa en esta migración: puede ir en la misma transacción.
ALTER TYPE provenance.source_kind ADD VALUE 'project_assumption';

CREATE TABLE transit.service_window (
  route_id               text NOT NULL REFERENCES transit.route ON DELETE CASCADE,
  -- Tipo de día de la fuente: monday_friday, monday_saturday, saturday,
  -- sunday, sunday_holidays, holidays o daily.
  day_type               text NOT NULL CHECK (day_type ~ '^[a-z]+(_[a-z]+)*$'),
  monday                 boolean NOT NULL,
  tuesday                boolean NOT NULL,
  wednesday              boolean NOT NULL,
  thursday               boolean NOT NULL,
  friday                 boolean NOT NULL,
  saturday               boolean NOT NULL,
  sunday                 boolean NOT NULL,
  -- La ventana aplica en los feriados oficiales; su lista se resuelve al exportar.
  holidays               boolean NOT NULL,
  -- Segundos desde la medianoche; pueden pasar de 24:00 como en GTFS.
  start_seconds          integer NOT NULL CHECK (start_seconds >= 0),
  end_seconds            integer NOT NULL,
  valid_from             date NOT NULL,
  valid_to               date,
  quality                transit.observation_quality NOT NULL,
  quality_assessed_at    timestamptz NOT NULL DEFAULT now(),
  source_id              text NOT NULL REFERENCES provenance.data_source ON DELETE RESTRICT,
  loaded_by_run          text,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (route_id, day_type),
  CHECK (end_seconds > start_seconds),
  CHECK (valid_to IS NULL OR valid_to >= valid_from),
  CHECK (monday OR tuesday OR wednesday OR thursday OR friday OR saturday OR sunday OR holidays)
);

CREATE INDEX service_window_source_id_idx ON transit.service_window (source_id);

CREATE TRIGGER set_updated_at BEFORE UPDATE ON transit.service_window
  FOR EACH ROW EXECUTE FUNCTION public.rutagt_set_updated_at();

COMMENT ON TABLE transit.service_window
  IS 'Inicio y fin de operación por ruta y tipo de día, con vigencia, calidad y fuente (ADR-0038)';
