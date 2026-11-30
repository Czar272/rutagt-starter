"""Pruebas de los transbordos a pie entre paradas (ADR-0041)."""

from typing import Any

import pytest
from pydantic import ValidationError

from rutagt.core.errors import ConfigurationError
from rutagt.pipeline.canonical import builder, transfers
from rutagt.pipeline.canonical.models import (
    Pattern,
    PatternStop,
    Quality,
    RecordRef,
    Route,
    Stop,
    Transfer,
    TransferSource,
)

REF = RecordRef(source_id="paradas", external_id="1")
LAT = 14.6
METERS_PER_DEGREE = 111_195


def stop(stop_id: str, north_m: float = 0, location_type: int = 0) -> Stop:
    return Stop(
        stop_id=stop_id,
        stop_name=stop_id,
        location_type=location_type,
        location=(-90.5, LAT + north_m / METERS_PER_DEGREE),
        location_quality=Quality.OFFICIAL,
        address=None,
        zone=None,
        parent_station_id=None,
        platform_code=None,
        direction_hint=None,
        pattern_ids=(),
        source_id="paradas",
        source_record=REF,
        records=(REF,),
    )


def entry(
    origin: str = "tubus:stop:a",
    target: str = "transmetro:stop:b.1",
    minutes: tuple[int, int] = (5, 7),
) -> dict[str, Any]:
    return {
        "from_stop_id": origin,
        "to_stop_id": target,
        "min_minutes": minutes[0],
        "max_minutes": minutes[1],
        "label": "± 5 a 7 min",
    }


PROXIMITY = {
    "radius_m": 300,
    "fast_speed_mps": 1.4,
    "slow_speed_mps": 1.0,
    "detour_factor": 1.5,
}


def transfers_file(
    *entries: dict[str, Any],
    proximity: dict[str, Any] | None = None,
    kind: str = "official_open_data",
    source_id: str = "rutero",
) -> TransferSource:
    return TransferSource.model_validate(
        {
            "schema_version": 1,
            "source_id": source_id,
            "name": "Transbordos",
            "source_kind": kind,
            "source": {},
            "recorded_at": "2026-11-30",
            "valid_from": "2025-03-01",
            "transfers": entries,
            "proximity": proximity,
        },
        strict=False,
    )


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"transfers": (entry(minutes=(7, 5)),)}, "máximo"),
        ({"transfers": (entry(target="tubus:stop:a"),)}, "distintas"),
        ({"transfers": (entry(), entry())}, "repetidos"),
        ({"transfers": ()}, "transfers o proximity"),
        ({"proximity": {**PROXIMITY, "slow_speed_mps": 2}}, "lenta"),
    ],
)
def test_transfer_files_are_consistent(data: dict[str, Any], message: str) -> None:
    base = {
        "schema_version": 1,
        "source_id": "x",
        "name": "x",
        "source_kind": "official_open_data",
        "source": {},
        "recorded_at": "2026-11-30",
        "valid_from": "2026-11-30",
    }
    with pytest.raises(ValidationError, match=message):
        TransferSource.model_validate({**base, **data}, strict=False)


def test_reference_transfers_go_both_ways_with_distance() -> None:
    stops = {
        s.stop_id: s for s in (stop("tubus:stop:a"), stop("transmetro:stop:b.1", 200))
    }
    source = transfers_file(entry(), entry(target="transmetro:stop:z.1"))

    found, unknown = transfers.reference_transfers(source, stops)

    assert [
        (t.from_stop_id, t.to_stop_id, t.min_transfer_seconds, t.max_transfer_seconds)
        for t in found
    ] == [
        ("tubus:stop:a", "transmetro:stop:b.1", 300, 420),
        ("transmetro:stop:b.1", "tubus:stop:a", 300, 420),
    ]
    assert {round(t.walking_distance_m) for t in found} == {200}
    assert {(t.quality, t.distance_method, t.notes) for t in found} == {
        (Quality.OFFICIAL, "straight_line", "± 5 a 7 min")
    }
    assert [e.to_stop_id for e in unknown] == ["transmetro:stop:z.1"]


def test_proximity_transfers_only_join_close_stops_that_add_a_route() -> None:
    stops = [
        stop("tubus:stop:a"),
        stop("tubus:stop:b", 140),
        stop("tubus:stop:c", 280),
        stop("tubus:stop:medio", -450),
        stop("tubus:stop:lejos", 1000),
        stop("tubus:stop:sin-rutas", 10),
    ]
    routes_of = {
        "tubus:stop:a": frozenset({"r1"}),
        "tubus:stop:b": frozenset({"r1", "r2"}),
        "tubus:stop:c": frozenset({"r2"}),
        "tubus:stop:medio": frozenset({"r4"}),
        "tubus:stop:lejos": frozenset({"r3"}),
    }
    source = transfers_file(proximity=PROXIMITY, kind="project_assumption")

    found = transfers.proximity_transfers(source, stops, routes_of)

    # Desde b no hace falta caminar: b ya ofrece r1 y r2.
    assert sorted((t.from_stop_id, t.to_stop_id) for t in found) == [
        ("tubus:stop:a", "tubus:stop:b"),
        ("tubus:stop:a", "tubus:stop:c"),
        ("tubus:stop:c", "tubus:stop:a"),
        ("tubus:stop:c", "tubus:stop:b"),
    ]
    ab = next(t for t in found if t.to_stop_id == "tubus:stop:b")
    assert (ab.min_transfer_seconds, ab.max_transfer_seconds) == (100, 210)
    assert ab.quality == Quality.ESTIMATED
    assert (
        transfers.proximity_transfers(transfers_file(entry()), stops, routes_of) == []
    )


def walk(quality: Quality, source_id: str) -> Transfer:
    return Transfer(
        from_stop_id="tubus:stop:a",
        to_stop_id="tubus:stop:b",
        min_transfer_seconds=60,
        max_transfer_seconds=120,
        walking_distance_m=80.0,
        distance_method="straight_line",
        quality=quality,
        source_id=source_id,
    )


def test_best_transfers_prefer_quality_and_reject_duplicates() -> None:
    chosen = transfers.best_transfers(
        [walk(Quality.ESTIMATED, "supuesto"), walk(Quality.OFFICIAL, "rutero")]
    )

    assert [t.source_id for t in chosen] == ["rutero"]
    with pytest.raises(ValueError, match="varias fuentes"):
        transfers.best_transfers(
            [walk(Quality.OFFICIAL, "rutero"), walk(Quality.OFFICIAL, "otro")]
        )
    with pytest.raises(ValidationError, match="máximo"):
        Transfer.model_validate(
            {**walk(Quality.OFFICIAL, "x").model_dump(), "max_transfer_seconds": 0}
        )


# ---------------------------------------------------------------------------
# Integración con el constructor
# ---------------------------------------------------------------------------


def route(route_id: str) -> Route:
    agency, _, code = route_id.split(":")
    return Route(
        route_id=route_id,
        agency_id=agency,
        official_code=code,
        route_short_name=code,
        route_long_name=None,
        route_type=3,
        source_id="rutas",
        source_record=REF,
        records=(REF,),
    )


def pattern(pattern_id: str, route_id: str) -> Pattern:
    return Pattern.model_validate(
        {
            "pattern_id": pattern_id,
            "route_id": route_id,
            "shape_id": None,
            "variant_name": None,
            "source_id": "rutas",
            "records": (REF,),
        },
        strict=False,
    )


def test_routes_of_stops_uses_patterns_and_sequences() -> None:
    a = stop("tubus:stop:a").model_copy(update={"pattern_ids": ("tubus:pattern:1",)})
    patterns = [
        pattern("tubus:pattern:1", "tubus:route:1"),
        pattern("tubus:pattern:2.0", "tubus:route:2"),
    ]
    sequence = [
        PatternStop.model_validate(
            {
                "pattern_id": "tubus:pattern:2.0",
                "stop_id": "tubus:stop:a",
                "stop_sequence": 1,
                "shape_dist_traveled_m": None,
                "sequence_quality": Quality.OFFICIAL,
            },
            strict=False,
        )
    ]

    assert builder.routes_of_stops([a], patterns, sequence) == {
        "tubus:stop:a": frozenset({"tubus:route:1", "tubus:route:2"})
    }


def build_transfers(
    *sources: TransferSource,
) -> tuple[list[Transfer], dict[str, list[Any]]]:
    issues = builder._Issues()
    stops = [
        stop("tubus:stop:a"),
        stop("transmetro:stop:b.1", 100),
        stop("transmetro:stop:b", 100, location_type=1),
        stop("tubus:stop:c", 5000),
    ]
    routes_of = {
        "tubus:stop:a": frozenset({"tubus:route:801"}),
        "transmetro:stop:b.1": frozenset({"transmetro:route:7"}),
        "tubus:stop:c": frozenset({"tubus:route:5"}),
    }
    routes = [
        route("tubus:route:801"),
        route("transmetro:route:7"),
        route("tubus:route:5"),
    ]
    found = builder.transfers(routes, stops, routes_of, sources, issues)
    by_type: dict[str, list[Any]] = {}
    for issue in issues.items:
        by_type.setdefault(issue.issue_type, []).append(issue)
    return found, by_type


def test_builder_prefers_official_transfers_and_reports_gaps() -> None:
    official = transfers_file(entry(), entry(target="transmetro:stop:b"))
    assumed = transfers_file(
        proximity=PROXIMITY, kind="project_assumption", source_id="supuesto"
    )

    found, issues = build_transfers(official, assumed)

    assert {(t.from_stop_id, t.source_id) for t in found} == {
        ("tubus:stop:a", "rutero"),
        ("transmetro:stop:b.1", "rutero"),
    }
    # La estación no es una parada física: el transbordo no se puede caminar.
    assert issues["transbordo_sin_parada"][0].evidence["hasta"] == "transmetro:stop:b"
    assert [i.entity_id for i in issues["sin_transbordo"]] == ["tubus:route:5"]
    assert "transbordo_estimado" not in issues

    _, only_assumed = build_transfers(assumed)
    assert sorted(i.entity_id for i in only_assumed["transbordo_estimado"]) == [
        "transmetro:route:7",
        "tubus:route:801",
    ]


def test_builder_rejects_the_same_pair_from_two_official_sources() -> None:
    with pytest.raises(ConfigurationError, match="Transbordos inválidos"):
        build_transfers(
            transfers_file(entry()), transfers_file(entry(), source_id="otro")
        )
