"""Pruebas de integración de las migraciones contra PostgreSQL + PostGIS.

Cada prueba trabaja sobre una base temporal creada en el servidor configurado
con `RUTAGT_DB_*` y eliminada al terminar:

    uv run --env-file .env pytest -m integration
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any, cast

import psycopg
import pytest
from sqlalchemy import Connection, Engine

pytestmark = pytest.mark.integration

TemporaryDatabase = Callable[[], AbstractContextManager[Engine]]
Alembic = Callable[..., None]

SCHEMAS = ["provenance", "transit", "realtime", "community"]
APPEND_ONLY_TABLES = {
    "provenance.source_record",
    "provenance.entity_source_record",
    "transit.feed_version",
    "realtime.vehicle_position",
    "realtime.stop_event",
    "realtime.traffic_observation",
    "realtime.eta_prediction",
}

VALID_NETWORK = """
INSERT INTO provenance.data_source (source_id, name, source_kind)
VALUES ('muniguate_tubus_stops_2025', 'Paradas TuBus', 'official_open_data');
INSERT INTO transit.agency (agency_id, agency_name, source_id)
VALUES ('tubus', 'TuBus', 'muniguate_tubus_stops_2025');
INSERT INTO transit.route (route_id, agency_id, route_short_name, route_color)
VALUES ('tubus:route:801', 'tubus', '801', '00A3E0');
INSERT INTO transit.shape (shape_id, geom)
VALUES ('tubus:shape:801-0',
        ST_GeomFromText('LINESTRING(-90.51 14.60, -90.50 14.61)', 4326));
INSERT INTO transit.route_pattern (pattern_id, route_id, shape_id, direction_id)
VALUES ('tubus:pattern:801-0', 'tubus:route:801', 'tubus:shape:801-0', 0);
INSERT INTO transit.stop (stop_id, stop_name, location) VALUES
  ('tubus:stop:801-094', 'Parada 094', ST_SetSRID(ST_MakePoint(-90.51, 14.60), 4326)),
  ('tubus:stop:801-095', 'Parada 095', ST_SetSRID(ST_MakePoint(-90.50, 14.61), 4326));
INSERT INTO transit.pattern_stop (pattern_id, stop_id, stop_sequence, sequence_quality)
VALUES ('tubus:pattern:801-0', 'tubus:stop:801-094', 1, 'official'),
       ('tubus:pattern:801-0', 'tubus:stop:801-095', 2, 'official');
INSERT INTO transit.service_calendar (service_id, monday, tuesday, wednesday,
  thursday, friday, saturday, sunday, start_date, end_date)
VALUES ('tubus:service:laboral', true, true, true, true, true, false, false,
        '2026-01-01', '2026-12-31');
INSERT INTO transit.trip (trip_id, route_id, pattern_id, service_id)
VALUES ('tubus:trip:801-0-0600', 'tubus:route:801', 'tubus:pattern:801-0',
        'tubus:service:laboral');
INSERT INTO transit.stop_time (trip_id, stop_id, stop_sequence, arrival_seconds,
  departure_seconds)
VALUES ('tubus:trip:801-0-0600', 'tubus:stop:801-094', 1, 21600, 21620);
"""

SERVICE_WINDOW = """
INSERT INTO transit.service_window (route_id, day_type, monday, tuesday,
  wednesday, thursday, friday, saturday, sunday, holidays, start_seconds,
  end_seconds, valid_from, quality, source_id)
VALUES ('tubus:route:801', '{day_type}', true, true, true, true, true, true,
  {sunday}, false, {start}, {end}, '2026-11-30', 'estimated',
  'muniguate_tubus_stops_2025')
"""

FARE_PRODUCT = (
    "INSERT INTO transit.fare_product (fare_product_id, agency_id, name, amount, "
    "payment_media, rider_category, quality, source_id) VALUES "
    "('tubus:fare:general', 'tubus', 'Pasaje', 5, {media}, {category}, "
    "'estimated', 'muniguate_tubus_stops_2025')"
)

TRANSFER = (
    "INSERT INTO transit.transfer (from_stop_id, to_stop_id, "
    "min_transfer_seconds, max_transfer_seconds, distance_method, quality) "
    "VALUES ('tubus:stop:801-094', {target}, {times}, {method}, 'estimated')"
)

INVALID_STATEMENTS = {
    "identificador sin formato": (
        "INSERT INTO transit.stop (stop_id, stop_name, location) VALUES "
        "('801-094', 'x', ST_SetSRID(ST_MakePoint(-90.51, 14.60), 4326))"
    ),
    "tipo equivocado en el identificador": (
        "INSERT INTO transit.stop (stop_id, stop_name, location) VALUES "
        "('tubus:route:801-094', 'x', ST_SetSRID(ST_MakePoint(-90.51, 14.60), 4326))"
    ),
    "color de ruta inválido": (
        "INSERT INTO transit.route (route_id, agency_id, route_color) "
        "VALUES ('tubus:route:802', 'tubus', 'zzzzzz')"
    ),
    "tipo de ruta fuera de GTFS": (
        "INSERT INTO transit.route (route_id, agency_id, route_type) "
        "VALUES ('tubus:route:802', 'tubus', 99)"
    ),
    "parada sin ubicación": (
        "INSERT INTO transit.stop (stop_id, stop_name) VALUES ('tubus:stop:x', 'x')"
    ),
    "estación con estación padre": (
        "INSERT INTO transit.stop (stop_id, stop_name, location, location_type, "
        "parent_station_id) VALUES ('tubus:stop:e1', 'x', "
        "ST_SetSRID(ST_MakePoint(-90.51, 14.60), 4326), 1, 'tubus:stop:801-094')"
    ),
    "entrada sin estación padre": (
        "INSERT INTO transit.stop (stop_id, stop_name, location, location_type) "
        "VALUES ('tubus:stop:e2', 'x', "
        "ST_SetSRID(ST_MakePoint(-90.51, 14.60), 4326), 2)"
    ),
    "trazado MultiLineString": (
        "INSERT INTO transit.shape (shape_id, geom) VALUES ('tubus:shape:m', "
        "ST_GeomFromText('MULTILINESTRING((-90.51 14.60, -90.50 14.61))', 4326))"
    ),
    "salida antes de la llegada": (
        "INSERT INTO transit.stop_time (trip_id, stop_id, stop_sequence, "
        "arrival_seconds, departure_seconds) VALUES ('tubus:trip:801-0-0600', "
        "'tubus:stop:801-095', 2, 22000, 21900)"
    ),
    "calendario sin días": (
        "INSERT INTO transit.service_calendar VALUES ('tubus:service:nunca', "
        "false, false, false, false, false, false, false, '2026-01-01', '2026-12-31')"
    ),
    "vigencia invertida": (
        "INSERT INTO provenance.data_source (source_id, name, source_kind, "
        "valid_from, valid_to) VALUES ('fuente_x', 'x', 'field_survey', "
        "'2026-12-01', '2026-01-01')"
    ),
    "identificador de fuente sin snake_case": (
        "INSERT INTO provenance.data_source (source_id, name, source_kind) "
        "VALUES ('Fuente-X', 'x', 'field_survey')"
    ),
    "tipo de transbordo fuera de GTFS": (
        "INSERT INTO transit.transfer (from_stop_id, to_stop_id, transfer_type) "
        "VALUES ('tubus:stop:801-094', 'tubus:stop:801-095', 9)"
    ),
    "distancias de tarifa invertidas": (
        "INSERT INTO transit.fare_product (fare_product_id, name, amount) "
        "VALUES ('tubus:fare:general', 'General', 1);"
        "INSERT INTO transit.fare_rule (fare_product_id, min_distance_m, "
        "max_distance_m) VALUES ('tubus:fare:general', 500, 100)"
    ),
    "borrar una parada usada en un patrón": (
        "DELETE FROM transit.stop WHERE stop_id = 'tubus:stop:801-095'"
    ),
    "clave de incidencia sin formato": (
        "INSERT INTO provenance.data_issue (entity_type, entity_id, issue_type, "
        "description, source_id, issue_key) VALUES ('stop', 'x', 't', 'd', "
        "'muniguate_tubus_stops_2025', 'abc')"
    ),
    "incidencia del pipeline repetida": (
        "INSERT INTO provenance.data_issue (entity_type, entity_id, issue_type, "
        "description, source_id, issue_key) SELECT 'stop', 'x', 't', 'd', "
        "'muniguate_tubus_stops_2025', repeat('a', 64) FROM generate_series(1, 2)"
    ),
    "procedencia de una entidad de tipo desconocido": (
        "INSERT INTO provenance.source_record (source_id, external_id, entity_type, "
        "fetched_at, raw_payload) VALUES ('muniguate_tubus_stops_2025', '1', 'stop', "
        "now(), '{}');"
        "INSERT INTO provenance.entity_source_record (entity_type, entity_id, "
        "source_record_id) SELECT 'trip', 'x', max(source_record_id) "
        "FROM provenance.source_record"
    ),
    "ventana que termina antes de empezar": SERVICE_WINDOW.format(
        day_type="daily", sunday="true", start=68400, end=19800
    ),
    "ventana sin días": SERVICE_WINDOW.format(
        day_type="daily", sunday="false", start=19800, end=68400
    ).replace(
        "true, true, true, true, true, true", "false, false, false, false, false, false"
    ),
    "ventana con tipo de día sin formato": SERVICE_WINDOW.format(
        day_type="Lunes a viernes", sunday="false", start=19800, end=68400
    ),
    "intervalo máximo menor que el mínimo": (
        "INSERT INTO transit.headway_band (route_id, day_type, start_seconds, "
        "end_seconds, min_headway_seconds, max_headway_seconds, valid_from, "
        "quality, source_id) VALUES ('tubus:route:801', 'daily', 19800, 68400, "
        "1200, 600, '2026-11-30', 'estimated', 'muniguate_tubus_stops_2025')"
    ),
    "franja que termina antes de empezar": (
        "INSERT INTO transit.headway_band (route_id, day_type, start_seconds, "
        "end_seconds, min_headway_seconds, max_headway_seconds, valid_from, "
        "quality, source_id) VALUES ('tubus:route:801', 'daily', 68400, 19800, "
        "600, 1200, '2026-11-30', 'estimated', 'muniguate_tubus_stops_2025')"
    ),
    "tarifa con un medio de pago desconocido": FARE_PRODUCT.format(
        media="ARRAY['cheque']", category="'general'"
    ),
    "tarifa sin medios de pago": FARE_PRODUCT.format(
        media="ARRAY[]::text[]", category="'general'"
    ),
    "tarifa con categoría desconocida": FARE_PRODUCT.format(
        media="ARRAY['efectivo']", category="'vip'"
    ),
    "regla de tarifa repetida": ";".join(
        (
            FARE_PRODUCT.format(media="ARRAY['efectivo']", category="'general'"),
            "INSERT INTO transit.fare_rule (fare_product_id, route_id) VALUES "
            "('tubus:fare:general', 'tubus:route:801'), "
            "('tubus:fare:general', 'tubus:route:801')",
        )
    ),
    "transbordo con máximo menor que el mínimo": TRANSFER.format(
        target="'tubus:stop:801-095'", times="300, 60", method="'straight_line'"
    ),
    "transbordo a la misma parada": TRANSFER.format(
        target="'tubus:stop:801-094'", times="60, 300", method="'straight_line'"
    ),
    "transbordo con método de distancia desconocido": TRANSFER.format(
        target="'tubus:stop:801-095'", times="60, 300", method="'a_ojo'"
    ),
    "regla de calidad que asciende de nivel": (
        "UPDATE provenance.quality_rule SET degrades_to = 'official' "
        "WHERE quality = 'verified'"
    ),
    "regla de calidad que vence sin nivel de degradación": (
        "UPDATE provenance.quality_rule SET max_age = interval '1 day' "
        "WHERE quality = 'probable'"
    ),
}


def rows(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> list[tuple[Any, ...]]:
    """Ejecuta SQL en el controlador; sin parámetros admite varias sentencias."""
    driver = cast(
        "psycopg.Connection[tuple[Any, ...]]", conn.connection.driver_connection
    )
    cursor = driver.execute(sql.encode(), params)
    return cursor.fetchall() if cursor.description else []


def names(conn: Connection, sql: str) -> set[str]:
    """Primera columna de una consulta filtrada por los esquemas del proyecto."""
    return {str(r[0]) for r in rows(conn, sql, {"schemas": SCHEMAS})}


def test_creates_the_four_schemas(migrated: Engine) -> None:
    with migrated.connect() as conn:
        found = names(
            conn, "SELECT nspname FROM pg_namespace WHERE nspname = ANY(%(schemas)s)"
        )

    assert found == set(SCHEMAS)


def test_every_foreign_key_is_covered_by_an_index(migrated: Engine) -> None:
    foreign_keys = """
        SELECT c.conrelid::regclass::text || '.' || c.conname
        FROM pg_constraint c
        WHERE c.contype = 'f'
          AND c.connamespace::regnamespace::text = ANY(%(schemas)s)
    """
    uncovered = """
          AND NOT EXISTS (
            SELECT 1 FROM pg_index i
            WHERE i.indrelid = c.conrelid
              AND (string_to_array(i.indkey::text, ' ')::int2[])
                  [1:array_length(c.conkey, 1)] = c.conkey
          )
    """
    with migrated.connect() as conn:
        total = names(conn, foreign_keys)
        unindexed = names(conn, foreign_keys + uncovered)

    assert len(total) >= 50
    assert unindexed == set()


def test_audit_columns_and_updated_at_triggers(migrated: Engine) -> None:
    columns = """
        SELECT table_schema || '.' || table_name FROM information_schema.columns
        WHERE table_schema = ANY(%(schemas)s) AND is_nullable = 'NO'
          AND column_name = """
    with migrated.connect() as conn:
        tables = names(
            conn,
            "SELECT table_schema || '.' || table_name FROM information_schema.tables "
            "WHERE table_schema = ANY(%(schemas)s) AND table_type = 'BASE TABLE'",
        )
        created = names(conn, columns + "'created_at'")
        updated = names(conn, columns + "'updated_at'")
        triggered = names(
            conn,
            """
            SELECT t.tgrelid::regclass::text
            FROM pg_trigger t
            JOIN pg_class c ON c.oid = t.tgrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE t.tgname = 'set_updated_at' AND NOT t.tgisinternal
              AND n.nspname = ANY(%(schemas)s)
            """,
        )

    # 23 tablas originales + data_issue (D22), feed_version (D17), quality_rule,
    # entity_source_record (ADR-0035), service_window (ADR-0038) y
    # headway_band (ADR-0039); 0007 y 0008 solo cambian tarifas y transbordos.
    assert len(tables) == 29
    assert created == tables
    assert tables - updated == APPEND_ONLY_TABLES
    assert triggered == updated


def test_updated_at_changes_on_update(migrated: Engine) -> None:
    with migrated.begin() as conn:
        rows(
            conn,
            "INSERT INTO provenance.data_source (source_id, name, source_kind) "
            "VALUES ('fuente_auditoria', 'x', 'field_survey')",
        )
    with migrated.begin() as conn:
        rows(
            conn,
            "UPDATE provenance.data_source SET name = 'y' "
            "WHERE source_id = 'fuente_auditoria'",
        )
    with migrated.begin() as conn:
        [(created, updated)] = rows(
            conn,
            "DELETE FROM provenance.data_source WHERE source_id = 'fuente_auditoria' "
            "RETURNING created_at, updated_at",
        )

    assert updated > created


def test_geometries_use_wgs84(migrated: Engine) -> None:
    with migrated.connect() as conn:
        found = rows(
            conn,
            "SELECT f_table_schema || '.' || f_table_name || '.' || f_geometry_column,"
            " type, srid FROM geometry_columns WHERE f_table_schema = ANY(%(schemas)s)",
            {"schemas": SCHEMAS},
        )

    assert {r[2] for r in found} == {4326}
    assert ("transit.shape.geom", "LINESTRING", 4326) in found


def test_valid_network_is_accepted_and_distance_helper_works(
    migrated: Engine,
) -> None:
    with migrated.connect() as conn, conn.begin() as tx:
        rows(conn, VALID_NETWORK)
        [(distance,)] = rows(
            conn,
            "SELECT public.rutagt_distance_m(a.location, b.location) "
            "FROM transit.stop a, transit.stop b "
            "WHERE a.stop_id = 'tubus:stop:801-094' "
            "AND b.stop_id = 'tubus:stop:801-095'",
        )
        tx.rollback()

    assert 1400 < distance < 1700


def test_deleting_a_pattern_cascades_to_its_stops(migrated: Engine) -> None:
    with migrated.connect() as conn, conn.begin() as tx:
        rows(conn, VALID_NETWORK)
        rows(
            conn,
            "DELETE FROM transit.stop_time; DELETE FROM transit.trip; "
            "DELETE FROM transit.route_pattern",
        )
        [(remaining,)] = rows(conn, "SELECT count(*) FROM transit.pattern_stop")
        tx.rollback()

    assert remaining == 0


@pytest.mark.parametrize(
    "statement", INVALID_STATEMENTS.values(), ids=INVALID_STATEMENTS.keys()
)
def test_constraints_reject_invalid_data(migrated: Engine, statement: str) -> None:
    with migrated.connect() as conn, conn.begin() as tx:
        rows(conn, VALID_NETWORK)
        with pytest.raises((psycopg.errors.IntegrityError, psycopg.errors.DataError)):
            rows(conn, statement)
        tx.rollback()


def test_downgrade_removes_everything_and_upgrade_is_repeatable(
    temporary_database: TemporaryDatabase, alembic: Alembic, head_revision: str
) -> None:
    with temporary_database() as engine:
        alembic("head")
        alembic("base", downgrade=True)
        with engine.connect() as conn:
            leftover = names(
                conn,
                "SELECT nspname FROM pg_namespace WHERE nspname = ANY(%(schemas)s) "
                "UNION ALL SELECT proname FROM pg_proc "
                "WHERE starts_with(proname, 'rutagt_')",
            )
        alembic("head")
        with engine.connect() as conn:
            version = rows(conn, "SELECT version_num FROM public.alembic_version")

    assert leftover == set()
    assert version == [(head_revision,)]


# ---------------------------------------------------------------------------
# Escala de calidad y reglas de vigencia (ADR-0031)
# ---------------------------------------------------------------------------


def test_quality_scale_is_ordered_from_most_to_least_reliable(
    migrated: Engine,
) -> None:
    with migrated.connect() as conn:
        [(levels,)] = rows(
            conn, "SELECT enum_range(NULL::transit.observation_quality)::text[]"
        )
        [(rules,)] = rows(conn, "SELECT count(*) FROM provenance.quality_rule")
        [(weakest,)] = rows(
            conn,
            "SELECT max(q)::text FROM (VALUES "
            "('official'::transit.observation_quality), ('estimated'), ('verified'))"
            " AS t(q)",
        )

    assert levels == [
        "official",
        "verified",
        "probable",
        "estimated",
        "community",
        "unverified",
    ]
    assert rules == len(levels)
    assert weakest == "estimated"


@pytest.mark.parametrize(
    ("level", "age", "source_valid_to", "expected"),
    [
        ("verified", "100 days", None, "verified"),
        ("verified", "400 days", None, "probable"),
        ("community", "5 days", None, "community"),
        ("community", "31 days", None, "unverified"),
        ("official", "10 years", None, "official"),
        ("official", "1 day", "yesterday", "probable"),
        ("estimated", "10 years", None, "estimated"),
    ],
)
def test_effective_quality_degrades_when_expired(
    migrated: Engine,
    level: str,
    age: str,
    source_valid_to: str | None,
    expected: str,
) -> None:
    with migrated.connect() as conn:
        [(effective,)] = rows(
            conn,
            "SELECT public.rutagt_effective_quality(%(level)s::transit"
            ".observation_quality, now() - %(age)s::interval, "
            "%(valid_to)s::timestamptz)::text",
            {"level": level, "age": age, "valid_to": source_valid_to},
        )

    assert effective == expected


def test_downgrading_the_scale_maps_new_levels_to_old_ones(
    temporary_database: TemporaryDatabase, alembic: Alembic
) -> None:
    with temporary_database() as engine:
        alembic("head")
        with engine.begin() as conn:
            rows(conn, VALID_NETWORK)
            rows(
                conn,
                "UPDATE transit.stop SET location_quality = 'estimated' "
                "WHERE stop_id = 'tubus:stop:801-094';"
                "UPDATE transit.stop SET location_quality = 'community' "
                "WHERE stop_id = 'tubus:stop:801-095'",
            )
        alembic("0001", downgrade=True)
        with engine.connect() as conn:
            found = rows(
                conn,
                "SELECT stop_id, location_quality::text FROM transit.stop "
                "ORDER BY stop_id",
            )

    assert found == [
        ("tubus:stop:801-094", "probable"),
        ("tubus:stop:801-095", "unverified"),
    ]


# ---------------------------------------------------------------------------
# Ventanas de servicio (ADR-0038)
# ---------------------------------------------------------------------------


def test_service_windows_accept_assumptions_and_hours_past_midnight(
    migrated: Engine,
) -> None:
    with migrated.begin() as conn:
        rows(conn, VALID_NETWORK)
        rows(
            conn,
            "INSERT INTO provenance.data_source (source_id, name, source_kind) "
            "VALUES ('supuesto', 'Supuesto', 'project_assumption')",
        )
        rows(
            conn,
            SERVICE_WINDOW.format(
                day_type="monday_saturday", sunday="false", start=19800, end=90000
            ).replace("'muniguate_tubus_stops_2025'", "'supuesto'"),
        )
        found = rows(
            conn,
            "SELECT day_type, end_seconds, quality::text FROM transit.service_window",
        )

    assert found == [("monday_saturday", 90000, "estimated")]


def test_downgrading_removes_assumptions_and_their_source_kind(
    temporary_database: TemporaryDatabase, alembic: Alembic
) -> None:
    with temporary_database() as engine:
        alembic("head")
        with engine.begin() as conn:
            rows(conn, VALID_NETWORK)
            rows(
                conn,
                "INSERT INTO provenance.data_source (source_id, name, source_kind) "
                "VALUES ('supuesto', 'Supuesto', 'project_assumption');"
                "INSERT INTO provenance.data_issue (entity_type, entity_id, "
                "issue_type, description, source_id) VALUES ('route', "
                "'tubus:route:801', 'ventana_supuesta', 'd', 'supuesto')",
            )
            rows(
                conn,
                SERVICE_WINDOW.format(
                    day_type="daily", sunday="true", start=19800, end=68400
                ).replace("'muniguate_tubus_stops_2025'", "'supuesto'"),
            )
        alembic("0004", downgrade=True)
        with engine.connect() as conn:
            sources = rows(
                conn, "SELECT source_id FROM provenance.data_source ORDER BY 1"
            )
            [(kinds,)] = rows(
                conn, "SELECT enum_range(NULL::provenance.source_kind)::text[]"
            )
            [(table,)] = rows(
                conn, "SELECT to_regclass('transit.service_window')::text"
            )

    assert sources == [("muniguate_tubus_stops_2025",)]
    assert "project_assumption" not in kinds
    assert table is None


def test_downgrading_fares_keeps_the_payment_media_as_text(
    temporary_database: TemporaryDatabase, alembic: Alembic
) -> None:
    with temporary_database() as engine:
        alembic("head")
        with engine.begin() as conn:
            rows(conn, VALID_NETWORK)
            rows(
                conn,
                FARE_PRODUCT.format(
                    media="ARRAY['tarjeta_ciudadana', 'tarjeta_bancaria']",
                    category="'general'",
                ),
            )
        alembic("0006", downgrade=True)
        with engine.connect() as conn:
            media = rows(conn, "SELECT payment_media FROM transit.fare_product")
            columns = rows(
                conn,
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'fare_product' AND column_name LIKE 'quality%'",
            )
        alembic("head")

    assert media == [("tarjeta_ciudadana,tarjeta_bancaria",)]
    assert columns == []
