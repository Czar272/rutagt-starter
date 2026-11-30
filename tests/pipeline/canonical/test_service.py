"""Pruebas de las ventanas de servicio por ruta (ADR-0038)."""

from typing import Any

import pytest
from pydantic import ValidationError

from rutagt.core.errors import ConfigurationError
from rutagt.pipeline.canonical import builder, service
from rutagt.pipeline.canonical.models import (
    Pattern,
    Quality,
    RecordRef,
    Route,
    Rutero,
    RuteroStop,
    ServiceWindow,
    ServiceWindowEntry,
    ServiceWindowSource,
)

REF = RecordRef(source_id="rutas", external_id="1")
HOURS = {
    "monday_saturday": {"start": "05:30", "end": "19:00"},
    "sunday_holidays": {"start": "06:00", "end": "18:00"},
}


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


def pattern(code: str) -> Pattern:
    return Pattern(
        pattern_id=f"tubus:pattern:{code}",
        route_id=f"tubus:route:{code}",
        shape_id=None,
        variant_name=None,
        source_id="rutas",
        records=(REF,),
    )


def rutero(
    service_hours: dict[str, Any] | None = None, valid_from: str | None = "2025-03"
) -> Rutero:
    source: dict[str, Any] = {
        "document_sha256": "0" * 64,
        "validation": {"validated_at": "2026-11-25"},
    }
    if valid_from is not None:
        source["valid_from"] = valid_from
    return Rutero(
        schema_version=1,
        source_id="rutero_801",
        agency_id="tubus",
        pattern_code="801",
        route_name="Ruta 801",
        source=source,
        service_hours=HOURS if service_hours is None else service_hours,
        stops=(
            RuteroStop(sequence=1, stop_code="a", address="a"),
            RuteroStop(sequence=2, stop_code="b", address="b"),
        ),
    )


def entry(
    route_code: str = "*",
    day_type: str = "daily",
    start: str = "06:00",
    end: str = "20:00",
    agency: str = "tubus",
) -> ServiceWindowEntry:
    return ServiceWindowEntry.model_validate(
        {
            "agency_id": agency,
            "route_code": route_code,
            "day_type": day_type,
            "start": start,
            "end": end,
        }
    )


def windows_file(
    *entries: ServiceWindowEntry,
    kind: str = "project_assumption",
    source: dict[str, Any] | None = None,
    source_id: str = "supuesto",
) -> ServiceWindowSource:
    return ServiceWindowSource.model_validate(
        {
            "schema_version": 1,
            "source_id": source_id,
            "name": "Horarios",
            "source_kind": kind,
            "source": source or {},
            "recorded_at": "2026-11-30",
            "valid_from": "2026-11-30",
            "windows": entries,
        }
    )


def window(
    route_id: str = "tubus:route:801",
    day_type: str = "daily",
    quality: Quality = Quality.OFFICIAL,
) -> ServiceWindow:
    return service.window(
        route_id,
        day_type,
        "06:00",
        "20:00",
        valid_from="2026-11-30",
        valid_to=None,
        quality=quality,
        source_id="fuente",
    )


@pytest.mark.parametrize(
    ("time", "seconds"), [("05:30", 19800), ("00:00", 0), ("25:15", 90900)]
)
def test_seconds_since_midnight(time: str, seconds: int) -> None:
    assert service.seconds(time) == seconds


@pytest.mark.parametrize("time", ["5:30", "05:60", "mediodía"])
def test_rejects_invalid_times(time: str) -> None:
    with pytest.raises(ValueError, match="Hora inválida"):
        service.seconds(time)


def test_first_day_of_a_month_validity() -> None:
    assert service.first_day("2025-03") == "2025-03-01"
    assert service.first_day("2025-03-15") == "2025-03-15"


def test_window_expands_the_day_type() -> None:
    sunday = window(day_type="sunday_holidays")

    assert (sunday.sunday, sunday.holidays, sunday.monday) == (True, True, False)
    assert window(day_type="daily").holidays is False
    assert set(service.DAY_TYPES) == {
        "monday_friday",
        "monday_saturday",
        "saturday",
        "sunday",
        "sunday_holidays",
        "holidays",
        "daily",
    }
    with pytest.raises(ValueError, match="Tipo de día desconocido"):
        window(day_type="weekend")


def test_window_must_end_after_it_starts() -> None:
    with pytest.raises(ValidationError, match="terminar después"):
        service.window(
            "tubus:route:801",
            "daily",
            "20:00",
            "06:00",
            valid_from="2026-11-30",
            valid_to=None,
            quality=Quality.OFFICIAL,
            source_id="fuente",
        )


def test_assumptions_are_never_official() -> None:
    assert windows_file(entry()).quality == Quality.ESTIMATED
    assert windows_file(entry(), kind="official_request").quality == Quality.OFFICIAL


def test_rutero_hours_are_official_windows() -> None:
    weekdays, sundays = service.rutero_windows(rutero(), "tubus:route:801")

    assert (weekdays.day_type, weekdays.start_seconds, weekdays.end_seconds) == (
        "monday_saturday",
        19800,
        68400,
    )
    assert (sundays.sunday, sundays.holidays) == (True, True)
    assert {w.valid_from for w in (weekdays, sundays)} == {"2025-03-01"}
    assert {w.quality for w in (weekdays, sundays)} == {Quality.OFFICIAL}
    assert service.rutero_windows(rutero({}), "tubus:route:801") == []


@pytest.mark.parametrize(
    ("hours", "valid_from", "message"),
    [
        ({"daily": "05:30-19:00"}, "2025-03", "Horario inválido"),
        ({"daily": {"start": "05:30"}}, "2025-03", "Horario inválido"),
        (HOURS, None, "valid_from"),
    ],
)
def test_rejects_invalid_rutero_hours(
    hours: dict[str, Any], valid_from: str | None, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        service.rutero_windows(rutero(hours, valid_from), "tubus:route:801")


def test_reference_wildcard_covers_routes_without_their_own_entry() -> None:
    source = windows_file(
        entry("*", "daily"),
        entry("802", "monday_friday", "05:00", "22:00"),
        entry("999", "daily"),
        entry("*", "daily", agency="transmetro"),
    )
    found, unknown = service.reference_windows(
        source, {"tubus": ["801", "802"], "transmetro": ["1"]}
    )

    assert sorted((w.route_id, w.day_type) for w in found) == [
        ("transmetro:route:1", "daily"),
        ("tubus:route:801", "daily"),
        ("tubus:route:802", "monday_friday"),
    ]
    assert {w.quality for w in found} == {Quality.ESTIMATED}
    assert [e.route_code for e in unknown] == ["999"]


def test_best_windows_prefer_the_most_reliable_source() -> None:
    chosen = service.best_windows(
        [
            window("tubus:route:801", "daily", Quality.ESTIMATED),
            window("tubus:route:801", "monday_saturday", Quality.OFFICIAL),
            window("tubus:route:802", "daily", Quality.ESTIMATED),
        ]
    )

    assert [(w.route_id, w.day_type) for w in chosen] == [
        ("tubus:route:801", "monday_saturday"),
        ("tubus:route:802", "daily"),
    ]


def test_best_windows_reject_days_covered_twice() -> None:
    with pytest.raises(ValueError, match="dos ventanas para monday"):
        service.best_windows(
            [window(day_type="monday_friday"), window(day_type="monday_saturday")]
        )


# ---------------------------------------------------------------------------
# Integración con el constructor
# ---------------------------------------------------------------------------


def build_windows(
    *sources: ServiceWindowSource, ruteros: tuple[Rutero, ...] = ()
) -> tuple[list[ServiceWindow], dict[str, list[Any]]]:
    issues = builder._Issues()
    windows = builder.service_windows(
        [route("801"), route("802")],
        [pattern("801"), pattern("802")],
        ruteros,
        sources,
        issues,
    )
    found: dict[str, list[Any]] = {}
    for issue in issues.items:
        found.setdefault(issue.issue_type, []).append(issue)
    return windows, found


def test_builder_uses_the_rutero_and_the_assumption_for_the_rest() -> None:
    windows, issues = build_windows(
        windows_file(entry("*", "daily"), entry("999", "daily")),
        ruteros=(rutero(),),
    )

    assert [(w.route_id, w.quality) for w in windows] == [
        ("tubus:route:801", Quality.OFFICIAL),
        ("tubus:route:801", Quality.OFFICIAL),
        ("tubus:route:802", Quality.ESTIMATED),
    ]
    assert [i.entity_id for i in issues["ventana_supuesta"]] == ["tubus:route:802"]
    assert issues["ventana_supuesta"][0].evidence["tipos_de_dia"] == ["daily"]
    assert issues["ventana_sin_ruta"][0].evidence["route"] == "999"
    assert "sin_ventana_servicio" not in issues


def test_builder_reports_routes_without_windows() -> None:
    windows, issues = build_windows(ruteros=(rutero(),))

    assert {w.route_id for w in windows} == {"tubus:route:801"}
    assert [i.entity_id for i in issues["sin_ventana_servicio"]] == ["tubus:route:802"]


def test_builder_rejects_contradictory_windows() -> None:
    official = windows_file(
        entry("801", "monday_friday"), kind="official_request", source_id="oficial"
    )

    with pytest.raises(ConfigurationError, match="dos ventanas"):
        build_windows(official, ruteros=(rutero(),))


def test_window_sources_become_data_sources() -> None:
    assumption = builder.reference_source(windows_file(entry()))
    official = builder.reference_source(
        windows_file(
            entry(),
            kind="official_request",
            source={"url": "https://example.gt/horarios", "document_sha256": "a" * 64},
        )
    )

    assert assumption.source_kind == "project_assumption"
    assert assumption.sha256 == builder.checksum(
        windows_file(entry()).model_dump(mode="json")
    )
    assert assumption.metadata == {"valid_from": "2026-11-30", "valid_to": None}
    assert (official.sha256, official.source_url) == (
        "a" * 64,
        "https://example.gt/horarios",
    )
    assert "document_sha256" not in official.metadata
