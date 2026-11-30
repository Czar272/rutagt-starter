-- Revierte la migración 0005. PostgreSQL no permite quitar valores de un ENUM:
-- se recrea `provenance.source_kind` sin `project_assumption`. Los supuestos no
-- tienen equivalente en la escala anterior: se borran sus fuentes y las
-- incidencias que generaron. Si otra tabla los referencia, la reversión falla
-- por la llave foránea en vez de perder datos en silencio.

DROP TABLE transit.service_window;

DELETE FROM provenance.data_issue
WHERE source_id IN (
  SELECT source_id FROM provenance.data_source WHERE source_kind = 'project_assumption'
);
DELETE FROM provenance.data_source WHERE source_kind = 'project_assumption';

ALTER TYPE provenance.source_kind RENAME TO source_kind_0005;
CREATE TYPE provenance.source_kind AS ENUM (
  'official_open_data', 'official_request', 'operator_partnership',
  'commercial_api', 'openstreetmap', 'field_survey', 'community_report'
);
ALTER TABLE provenance.data_source
  ALTER COLUMN source_kind TYPE provenance.source_kind
    USING source_kind::text::provenance.source_kind;
DROP TYPE provenance.source_kind_0005;
