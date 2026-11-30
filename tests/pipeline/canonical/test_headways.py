"""Pruebas de los intervalos entre buses por franja (ADR-0039)."""

from typing import Any

import pytest
from pydantic import ValidationError

from rutagt.core.errors import ConfigurationError
from rutagt.pipeline.canonical import builder, service
from rutagt.pipeline.canonical.models import (
    HeadwayBand,
    HeadwayEntry,
    HeadwaySource,
    Quality,
    RecordRef,
    Route,
    ServiceWindow,
)

REF = RecordRef(source_id="rutas", external_id="1")


def route(code: str, agency: str = "tubus") -> Route:
    return Route(
        route_id=f"{agency}:route:{code}",
        agency_id=agency,
        official_code=code,
        route_short_name=code,
        route_long_name=None,
        route_type=3,
        source_id="rutas",
        source_record=REF,
        records=(REF,),
    )


def window(
    route_id: str = "tubus:route:801", day_type: str = "monday_saturday"
) -> ServiceWindow:
    return service.window(
        route_id,
        day_type,
        "05:30",
        "19:00",
        valid_from="2025-03-01",
        valid_to=None,
        quality=Quality.OFFICIAL,
        source_id="rutero_801",
    )


def entry(
    route_code: str = "*",
    day_type: str = "monday_saturday",
    start: str | None = None,
    end: str | None = None,
    minutes: tuple[int, int] = (10, 20),
    agency: str = "tubus",
) -> HeadwayEntry:
    return HeadwayEntry.model_validate(
        {
            "agency_id": agency,
            "route_code": route_code,
            "day_type": day_type,
            "start": start,
            "end": end,
            "min_minutes": minutes[0],
            "max_minutes": minutes[1],
        }
    )


def headways_file(
    *entries: HeadwayEntry,
    kind: str = "project_assumption",
    source_id: str = "supuesto",
) -> HeadwaySource:
    return HeadwaySource.model_validate(
        {
            "schema_version": 1,
            "source_id": source_id,
            "name": "Intervalos",
            "source_kind": kind,
            "source": {},
            "recorded_at": "2026-11-30",
            "valid_from": "2026-11-30",
            "headways": entries,
        }
    )


def band(
    day_type: str = "monday_saturday",
    start: int = 19800,
    end: int = 68400,
    quality: Quality = Quality.OFFICIAL,
    route_id: str = "tubus:route:801",
) -> HeadwayBand:
    return HeadwayBand(
        route_id=route_id,
        day_type=day_type,  # type: ignore[arg-type]
        start_seconds=start,
        end_seconds=end,
        min_headway_seconds=600,
        max_headway_seconds=1200,
        valid_from="2026-11-30",
        valid_to=None,
        quality=quality,
        source_id="fuente",
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"start": "06:00"}, "inicio y fin"),
        ({"min_minutes": 20, "max_minutes": 10}, "máximo"),
        ({"min_minutes": 0}, "greater than 0"),
    ],
)
def test_entries_are_consistent_ranges(changes: dict[str, Any], message: str) -> None:
    data = {**entry().model_dump(), **changes}

    with pytest.raises(ValidationError, match=message):
        HeadwayEntry.model_validate(data)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"end_seconds": 100}, "terminar después"),
        ({"max_headway_seconds": 300}, "máximo"),
    ],
)
def test_bands_are_consistent_ranges(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        HeadwayBand.model_validate({**band().model_dump(), **changes})


def test_reference_headways_fill_the_service_window() -> None:
    source = headways_file(
        entry("*", "monday_saturday"),
        entry("*", "sunday"),
        entry("802", "monday_saturday", "06:00", "09:00", (5, 8)),
        entry("999", "daily"),
    )
    bands, unknown, unplaced = service.reference_headways(
        source,
        {"tubus": ["801", "802"]},
        {("tubus:route:801", "monday_saturday"): window()},
    )

    assert [
        (b.route_id, b.day_type, b.start_seconds, b.end_seconds, b.max_headway_seconds)
        for b in bands
    ] == [
        ("tubus:route:801", "monday_saturday", 19800, 68400, 1200),
        ("tubus:route:802", "monday_saturday", 21600, 32400, 480),
    ]
    assert {b.quality for b in bands} == {Quality.ESTIMATED}
    assert [e.route_code for e in unknown] == ["999"]
    # Sin horas y sin ventana del mismo tipo de día, la franja no se ubica.
    assert [(route_id, e.day_type) for route_id, e in unplaced] == [
        ("tubus:route:801", "sunday")
    ]


def test_best_bands_prefer_quality_and_reject_overlaps() -> None:
    chosen = service.best_bands(
        [
            band(quality=Quality.ESTIMATED),
            band("monday_friday", 21600, 32400),
            band("monday_friday", 32400, 61200),
            band("sunday", 21600, 64800),
        ]
    )

    assert [(b.day_type, b.start_seconds) for b in chosen] == [
        ("monday_friday", 21600),
        ("monday_friday", 32400),
        ("sunday", 21600),
    ]
    with pytest.raises(ValueError, match="franjas superpuestas"):
        service.best_bands([band("monday_friday"), band("daily", 60000, 70000)])


def test_within_window() -> None:
    assert service.within_window(band(), window())
    assert not service.within_window(band(start=18000), window())
    assert not service.within_window(band(), None)


# ---------------------------------------------------------------------------
# Integración con el constructor
# ---------------------------------------------------------------------------


def build_bands(
    *sources: HeadwaySource, windows: tuple[ServiceWindow, ...] = ()
) -> tuple[list[HeadwayBand], dict[str, list[Any]]]:
    issues = builder._Issues()
    bands = builder.headway_bands(
        [route("801"), route("802")], list(windows), sources, issues
    )
    found: dict[str, list[Any]] = {}
    for issue in issues.items:
        found.setdefault(issue.issue_type, []).append(issue)
    return bands, found


def test_builder_marks_assumed_and_missing_headways() -> None:
    bands, issues = build_bands(
        headways_file(entry("801"), entry("999")),
        windows=(window(),),
    )

    assert [(b.route_id, b.quality) for b in bands] == [
        ("tubus:route:801", Quality.ESTIMATED)
    ]
    assert [i.entity_id for i in issues["frecuencia_supuesta"]] == ["tubus:route:801"]
    assert [i.entity_id for i in issues["sin_frecuencia"]] == ["tubus:route:802"]
    assert issues["frecuencia_sin_ruta"][0].evidence["route"] == "999"


def test_builder_reports_bands_outside_or_without_windows() -> None:
    official = headways_file(
        entry("801", "monday_saturday", "04:00", "06:00", (15, 15)),
        entry("802", "monday_saturday"),
        kind="official_request",
        source_id="oficial",
    )
    bands, issues = build_bands(official, windows=(window(),))

    assert [b.route_id for b in bands] == ["tubus:route:801"]
    assert "frecuencia_supuesta" not in issues
    outside = issues["frecuencia_fuera_de_ventana"][0]
    assert (outside.entity_id, outside.evidence["inicio"]) == ("tubus:route:801", 14400)
    assert issues["frecuencia_sin_ventana"][0].entity_id == "tubus:route:802"


def test_builder_rejects_overlapping_bands() -> None:
    overlapping = headways_file(
        entry("801", "monday_friday", "06:00", "09:00"),
        entry("801", "monday_saturday", "08:00", "10:00"),
    )

    with pytest.raises(ConfigurationError, match="Intervalos inválidos"):
        build_bands(overlapping)
