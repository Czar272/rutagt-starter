"""Carga idempotente del dataset canónico en PostGIS (ADR-0035).

Usa el dataset construido desde el fixture real de los normalizers sobre una
base temporal con todas las migraciones:

    uv run --env-file .env pytest -m integration tests/db/test_loader.py
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from rutagt.core.settings import PROJECT_ROOT
from rutagt.db import cli
from rutagt.db.loader import LoadSummary, load_dataset
from rutagt.pipeline.canonical.models import (
    CanonicalDataset,
    FareRule,
    Quality,
    Transfer,
)
from rutagt.pipeline.canonical.runner import (
    build_snapshot,
    canonical_sources,
    load_agencies,
    load_fare_sources,
    load_headway_sources,
    load_ruteros,
    load_transfer_sources,
    load_window_sources,
)
from rutagt.pipeline.normalizers.runner import (
    normalize_snapshot,
    select_adapted_sources,
)
from rutagt.pipeline.sources import load_sources

pytestmark = pytest.mark.integration

RAW = PROJECT_ROOT / "tests" / "fixtures" / "normalizers" / "raw"
SNAPSHOT = "20261126T181403Z"
CONFIG = PROJECT_ROOT / "config" / "sources.json"


@pytest.fixture(scope="module")
def normalized(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Raíz normalizada con el dataset del fixture."""
    root = tmp_path_factory.mktemp("capas")
    sources = load_sources(CONFIG)
    normalize_snapshot(
        select_adapted_sources(sources), RAW / SNAPSHOT, root / "staging"
    )
    build_snapshot(
        canonical_sources(sources),
        load_agencies(PROJECT_ROOT / "config" / "agencies.json"),
        RAW / SNAPSHOT,
        root / "staging",
        root / "normalized",
        load_ruteros(PROJECT_ROOT / "data" / "reference" / "ruteros"),
        load_window_sources(PROJECT_ROOT / "data" / "reference" / "service_windows"),
        load_headway_sources(PROJECT_ROOT / "data" / "reference" / "frequencies"),
        load_fare_sources(PROJECT_ROOT / "data" / "reference" / "fares"),
        load_transfer_sources(PROJECT_ROOT / "data" / "reference" / "transfers"),
    )
    return root / "normalized"


@pytest.fixture
def dataset(normalized: Path) -> CanonicalDataset:
    return CanonicalDataset.model_validate_json(
        (normalized / SNAPSHOT / "canonical.json").read_bytes()
    )


@pytest.fixture
def database(
    temporary_database: Callable[[], AbstractContextManager[Engine]],
    alembic: Callable[..., None],
) -> Iterator[Engine]:
    with temporary_database() as engine:
        alembic("head")
        yield engine


def load(engine: Engine, dataset: CanonicalDataset, run_id: str) -> LoadSummary:
    with engine.begin() as conn:
        return load_dataset(conn, dataset, run_id)


def query(engine: Engine, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(sql), params)]


def scalar(engine: Engine, sql: str, **params: Any) -> Any:
    [(value,)] = query(engine, sql, **params)
    return value


AUDIT = """
    SELECT stop_id, updated_at, loaded_by_run FROM transit.stop
    UNION ALL SELECT route_id, updated_at, loaded_by_run FROM transit.route
    UNION ALL SELECT shape_id, updated_at, loaded_by_run FROM transit.shape
    UNION ALL SELECT data_issue_id::text, updated_at, loaded_by_run
      FROM provenance.data_issue
    ORDER BY 1
"""


def test_first_load_writes_the_network_with_provenance(
    database: Engine, dataset: CanonicalDataset
) -> None:
    summary = load(database, dataset, "run-1")

    assert summary.tables["transit.stop"].inserted == len(dataset.stops) == 81
    assert summary.tables["provenance.source_record"].inserted == 78
    assert summary.tables["transit.pattern_stop"].inserted == len(dataset.pattern_stops)
    assert summary.tables["provenance.data_issue"].inserted == len(dataset.issues)
    assert (
        scalar(
            database,
            "SELECT count(*) FROM transit.stop WHERE location_type = 1 "
            "AND location_quality = 'probable'",
        )
        == 12
    )
    # Cada andén y cada parada tienen al menos un registro de origen.
    assert (
        scalar(
            database,
            "SELECT count(*) FROM transit.stop s WHERE location_type = 0 "
            "AND NOT EXISTS "
            "(SELECT 1 FROM provenance.entity_source_record e "
            "WHERE e.entity_type = 'stop' AND e.entity_id = s.stop_id)",
        )
        == 0
    )
    assert query(
        database,
        "SELECT r.external_id FROM provenance.entity_source_record e "
        "JOIN provenance.source_record r USING (source_record_id) "
        "WHERE e.entity_id = 'transmetro:shape:18001' ORDER BY 1",
    ) == [("12",), ("9",)]
    assert query(
        database,
        "SELECT parent_station_id, platform_code, ST_AsText(location) "
        "FROM transit.stop WHERE stop_id = 'transmetro:stop:paraiso-i.1'",
    )[0][:2] == ("transmetro:stop:paraiso-i", "1")
    # La longitud esférica del dataset difiere menos de 0,5 % del elipsoide.
    [(stored, ellipsoidal)] = query(
        database,
        "SELECT distance_m, ST_Length(geom::geography) FROM transit.shape "
        "WHERE shape_id = 'transmetro:shape:18000'",
    )
    assert float(stored) == pytest.approx(ellipsoidal, rel=0.005)


def test_reloading_changes_nothing(database: Engine, dataset: CanonicalDataset) -> None:
    load(database, dataset, "run-1")
    before = query(database, AUDIT)
    counts = query(
        database,
        "SELECT (SELECT count(*) FROM provenance.source_record), "
        "(SELECT count(*) FROM provenance.entity_source_record), "
        "(SELECT count(*) FROM provenance.data_issue)",
    )

    summary = load(database, dataset, "run-2")

    assert not summary.changed
    assert query(database, AUDIT) == before
    assert (
        query(
            database,
            "SELECT (SELECT count(*) FROM provenance.source_record), "
            "(SELECT count(*) FROM provenance.entity_source_record), "
            "(SELECT count(*) FROM provenance.data_issue)",
        )
        == counts
    )


def test_changes_update_retire_and_resolve(
    database: Engine, dataset: CanonicalDataset
) -> None:
    load(database, dataset, "run-1")
    renamed = dataset.stops[0].model_copy(update={"stop_name": "Atlántida (nueva)"})
    dropped = "tubus:stop:matamoros"
    changed = dataset.model_copy(
        update={
            "stops": (
                renamed,
                *(s for s in dataset.stops[1:] if s.stop_id != dropped),
            ),
            "issues": dataset.issues[1:],
        }
    )

    summary = load(database, changed, "run-2")

    assert summary.tables["transit.stop"].updated == 1
    assert summary.tables["transit.stop"].retired == 1
    assert summary.tables["provenance.data_issue"].retired == 1
    assert query(
        database,
        "SELECT stop_name, loaded_by_run FROM transit.stop WHERE stop_id = :id",
        id=renamed.stop_id,
    ) == [("Atlántida (nueva)", "run-2")]
    assert (
        scalar(
            database,
            "SELECT status::text FROM transit.stop WHERE stop_id = :id",
            id=dropped,
        )
        == "retired"
    )
    assert (
        scalar(
            database,
            "SELECT status::text FROM provenance.data_issue WHERE issue_key = :key",
            key=dataset.issues[0].issue_key,
        )
        == "resolved"
    )

    # Al volver a publicarse, la parada se reactiva y la incidencia se reabre.
    load(database, dataset, "run-3")
    assert (
        scalar(
            database,
            "SELECT status::text FROM transit.stop WHERE stop_id = :id",
            id=dropped,
        )
        == "active"
    )
    assert query(
        database,
        "SELECT status::text, resolved_at FROM provenance.data_issue "
        "WHERE issue_key = :key",
        key=dataset.issues[0].issue_key,
    ) == [("open", None)]


def test_loads_the_official_sequence_of_route_801(
    database: Engine, dataset: CanonicalDataset
) -> None:
    load(database, dataset, "run-1")

    rows = query(
        database,
        "SELECT ps.pattern_id, s.stop_code, ps.sequence_quality::text "
        "FROM transit.pattern_stop ps JOIN transit.stop s USING (stop_id) "
        "WHERE ps.pattern_id LIKE 'tubus:pattern:801.%' "
        "ORDER BY ps.pattern_id, ps.stop_sequence",
    )
    codes = [code for _, code, _ in rows]
    # Ida 063 → 087 y regreso 087 → 109 → 063 (ADR-0037).
    assert codes == [
        *(f"{n:03d}" for n in range(63, 88)),
        *(f"{n:03d}" for n in range(87, 110)),
        "063",
    ]
    assert {quality for _, _, quality in rows} == {"official"}
    assert query(
        database,
        "SELECT p.pattern_id, p.direction_id, p.headsign, p.is_express, "
        "p.attributes ->> 'terminal_stop_id', s.distance_m > 9000 "
        "FROM transit.route_pattern p JOIN transit.shape s USING (shape_id) "
        "WHERE p.route_id = 'tubus:route:801' ORDER BY 1",
    ) == [
        (
            "tubus:pattern:801.0",
            0,
            "Terminal 4a avenida y 4a calle Z.9",
            False,
            "tubus:stop:parada-087",
            True,
        ),
        (
            "tubus:pattern:801.1",
            1,
            "Parque Los Pinos Z.7",
            False,
            "tubus:stop:parada-087",
            True,
        ),
    ]


def test_the_undivided_variant_is_retired_when_split(
    database: Engine, dataset: CanonicalDataset
) -> None:
    outbound = next(p for p in dataset.patterns if p.pattern_id.endswith("801.0"))
    undivided = outbound.model_copy(
        update={"pattern_id": "tubus:pattern:801", "direction_id": None}
    )
    load(
        database,
        dataset.model_copy(update={"patterns": (*dataset.patterns, undivided)}),
        "run-1",
    )

    summary = load(database, dataset, "run-2")

    assert summary.tables["transit.route_pattern"].retired == 1
    assert (
        scalar(
            database,
            "SELECT status::text FROM transit.route_pattern "
            "WHERE pattern_id = 'tubus:pattern:801'",
        )
        == "retired"
    )


def test_a_shorter_sequence_drops_the_extra_positions(
    database: Engine, dataset: CanonicalDataset
) -> None:
    load(database, dataset, "run-1")
    shorter = dataset.model_copy(
        update={
            "pattern_stops": tuple(
                p
                for p in dataset.pattern_stops
                if p.pattern_id != "tubus:pattern:801.1" or p.stop_sequence <= 20
            )
        }
    )

    summary = load(database, shorter, "run-2")

    assert summary.tables["transit.pattern_stop"].retired == 4
    assert (
        scalar(
            database,
            "SELECT max(stop_sequence) FROM transit.pattern_stop "
            "WHERE pattern_id = 'tubus:pattern:801.1'",
        )
        == 20
    )
    assert not load(database, shorter, "run-3").changed


def test_loads_service_windows_with_source_and_quality(
    database: Engine, dataset: CanonicalDataset
) -> None:
    load(database, dataset, "run-1")

    assert query(
        database,
        "SELECT w.day_type, w.start_seconds, w.end_seconds, w.sunday, w.holidays, "
        "w.valid_from::text, w.quality::text, s.source_kind::text "
        "FROM transit.service_window w JOIN provenance.data_source s USING (source_id) "
        "WHERE w.route_id = 'tubus:route:801' ORDER BY 1",
    ) == [
        (
            "monday_saturday",
            19800,
            68400,
            False,
            False,
            "2025-03-01",
            "official",
            "official_open_data",
        ),
        (
            "sunday_holidays",
            21600,
            64800,
            True,
            True,
            "2025-03-01",
            "official",
            "official_open_data",
        ),
    ]
    assert query(
        database,
        "SELECT DISTINCT w.quality::text, s.source_kind::text "
        "FROM transit.service_window w JOIN provenance.data_source s USING (source_id) "
        "WHERE w.route_id <> 'tubus:route:801'",
    ) == [("estimated", "project_assumption")]


def test_windows_that_a_route_no_longer_has_are_removed(
    database: Engine, dataset: CanonicalDataset
) -> None:
    load(database, dataset, "run-1")
    daily = dataset.service_windows[0].model_copy(
        update={"day_type": "daily", "sunday": True}
    )
    replaced = dataset.model_copy(
        update={
            "service_windows": (
                daily,
                *(w for w in dataset.service_windows if w.route_id != daily.route_id),
            )
        }
    )

    summary = load(database, replaced, "run-2")

    assert summary.tables["transit.service_window"].inserted == 1
    assert summary.tables["transit.service_window"].retired == 2
    assert query(
        database,
        "SELECT day_type FROM transit.service_window WHERE route_id = :route",
        route=daily.route_id,
    ) == [("daily",)]
    assert not load(database, replaced, "run-3").changed


def test_loads_headways_as_ranges_and_trims_old_bands(
    database: Engine, dataset: CanonicalDataset
) -> None:
    load(database, dataset, "run-1")
    assert query(
        database,
        "SELECT DISTINCT min_headway_seconds, max_headway_seconds, quality::text "
        "FROM transit.headway_band",
    ) == [(600, 1200, "estimated")]

    first = dataset.headway_bands[0]
    peak = first.model_copy(update={"end_seconds": first.start_seconds + 3600})
    rest = first.model_copy(update={"start_seconds": first.start_seconds + 3600})
    split = dataset.model_copy(
        update={"headway_bands": (peak, rest, *dataset.headway_bands[1:])}
    )

    summary = load(database, split, "run-2")

    assert summary.tables["transit.headway_band"].inserted == 1
    assert summary.tables["transit.headway_band"].updated == 1
    assert query(
        database,
        "SELECT start_seconds, end_seconds FROM transit.headway_band "
        "WHERE route_id = :route AND day_type = :day ORDER BY 1",
        route=first.route_id,
        day=first.day_type,
    ) == [
        (first.start_seconds, first.start_seconds + 3600),
        (first.start_seconds + 3600, first.end_seconds),
    ]
    assert load(database, dataset, "run-3").tables["transit.headway_band"].retired == 1


def test_loads_fares_and_drops_the_ones_a_route_no_longer_uses(
    database: Engine, dataset: CanonicalDataset
) -> None:
    load(database, dataset, "run-1")
    assert query(
        database,
        "SELECT fare_product_id, amount::text, payment_media, quality::text, "
        "count(r.route_id) FROM transit.fare_product "
        "JOIN transit.fare_rule r USING (fare_product_id) GROUP BY 1, 2, 3, 4 "
        "ORDER BY 1",
    ) == [
        (
            "transmetro:fare:general",
            "1.00",
            ["tarjeta_ciudadana", "tarjeta_bancaria"],
            "estimated",
            sum(r.agency_id == "transmetro" for r in dataset.routes),
        ),
        (
            "tubus:fare:general",
            "5.00",
            ["tarjeta_ciudadana", "tarjeta_bancaria"],
            "estimated",
            sum(r.agency_id == "tubus" for r in dataset.routes),
        ),
    ]

    tubus = next(p for p in dataset.fare_products if p.agency_id == "tubus")
    official = tubus.model_copy(
        update={
            "fare_product_id": "tubus:fare:oficial",
            "amount": "4.50",
            "quality": Quality.OFFICIAL,
        }
    )
    route_id = next(
        r.route_id
        for r in dataset.fare_rules
        if r.fare_product_id == tubus.fare_product_id
    )
    replaced = dataset.model_copy(
        update={
            "fare_products": (*dataset.fare_products, official),
            "fare_rules": (
                *(r for r in dataset.fare_rules if r.route_id != route_id),
                FareRule(fare_product_id=official.fare_product_id, route_id=route_id),
            ),
        }
    )

    summary = load(database, replaced, "run-2")

    assert summary.tables["transit.fare_product"].inserted == 1
    assert summary.tables["transit.fare_rule"].inserted == 1
    assert summary.tables["transit.fare_rule"].retired == 1
    assert query(
        database,
        "SELECT fare_product_id FROM transit.fare_rule WHERE route_id = :route",
        route=route_id,
    ) == [("tubus:fare:oficial",)]

    back = load(database, dataset, "run-3")
    assert back.tables["transit.fare_rule"].retired == 1
    assert back.tables["transit.fare_product"].retired == 1
    assert not load(database, dataset, "run-4").changed


def test_loads_transfers_as_ranges_and_trims_the_dropped_ones(
    database: Engine, dataset: CanonicalDataset
) -> None:
    a, b, c = [s.stop_id for s in dataset.stops if s.location_type == 0][:3]
    walks = tuple(
        Transfer(
            from_stop_id=origin,
            to_stop_id=target,
            min_transfer_seconds=60,
            max_transfer_seconds=300,
            walking_distance_m=120.0,
            distance_method="straight_line",
            quality=quality,
            source_id=dataset.data_sources[0].source_id,
        )
        for origin, target, quality in (
            (a, b, Quality.OFFICIAL),
            (a, c, Quality.ESTIMATED),
        )
    )
    with_walks = dataset.model_copy(update={"transfers": walks})
    load(database, with_walks, "run-1")
    assert query(
        database,
        "SELECT to_stop_id, min_transfer_seconds, max_transfer_seconds, "
        "distance_method, quality::text FROM transit.transfer ORDER BY 1",
    ) == sorted(
        [
            (b, 60, 300, "straight_line", "official"),
            (c, 60, 300, "straight_line", "estimated"),
        ]
    )

    slower = walks[0].model_copy(update={"max_transfer_seconds": 900})
    summary = load(
        database, with_walks.model_copy(update={"transfers": (slower,)}), "run-2"
    )

    assert summary.tables["transit.transfer"].updated == 1
    assert summary.tables["transit.transfer"].retired == 1
    assert query(database, "SELECT max_transfer_seconds FROM transit.transfer") == [
        (900,)
    ]
    assert not load(
        database, with_walks.model_copy(update={"transfers": (slower,)}), "run-3"
    ).changed


def test_curation_status_is_preserved(
    database: Engine, dataset: CanonicalDataset
) -> None:
    load(database, dataset, "run-1")
    key = dataset.issues[0].issue_key
    with database.begin() as conn:
        conn.execute(
            text(
                "UPDATE provenance.data_issue SET status = 'dismissed' "
                "WHERE issue_key = :key"
            ),
            {"key": key},
        )

    load(database, dataset, "run-2")
    load(database, dataset.model_copy(update={"issues": ()}), "run-3")

    assert (
        scalar(
            database,
            "SELECT status::text FROM provenance.data_issue WHERE issue_key = :key",
            key=key,
        )
        == "dismissed"
    )


def test_a_failed_load_changes_nothing(
    database: Engine, dataset: CanonicalDataset
) -> None:
    broken = dataset.model_copy(
        update={
            "stops": (
                *dataset.stops,
                dataset.stops[-1].model_copy(
                    update={
                        "stop_id": "tubus:stop:huerfana",
                        "parent_station_id": "tubus:stop:no-existe",
                    }
                ),
            )
        }
    )

    with pytest.raises(Exception, match=r"parent_station_id|foreign key"):
        load(database, broken, "run-1")

    assert scalar(database, "SELECT count(*) FROM transit.stop") == 0
    assert scalar(database, "SELECT count(*) FROM provenance.source_record") == 0


def test_cli_loads_the_snapshot(database: Engine, normalized: Path) -> None:
    arguments = ["--snapshot", SNAPSHOT, "--normalized", str(normalized)]

    assert cli.main(arguments) == cli.EXIT_OK
    assert cli.main(arguments) == cli.EXIT_OK
    assert scalar(database, "SELECT count(*) FROM transit.route") == 5
