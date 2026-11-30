"""Pruebas de la separación de variantes en sentidos (ADR-0037)."""

from typing import Any

import pytest

from rutagt.pipeline.canonical import builder, directions
from rutagt.pipeline.canonical.models import (
    Pattern,
    PatternStop,
    Position,
    Quality,
    RecordRef,
    Rutero,
    RuteroStop,
    Shape,
    Stop,
)
from rutagt.pipeline.normalizers.common import line_length_m

# Circuito: sale hacia el este, sube y regresa por la calle paralela.
LOOP: tuple[Position, ...] = (
    (-90.500, 14.600),
    (-90.490, 14.600),
    (-90.490, 14.601),
    (-90.500, 14.601),
    (-90.500, 14.600),
)
LINE: tuple[Position, ...] = ((-90.500, 14.600), (-90.490, 14.600))
LOCATIONS: dict[str, Position] = {
    "tubus:stop:a": (-90.499, 14.600),
    "tubus:stop:b": (-90.490, 14.6005),
    "tubus:stop:c": (-90.495, 14.601),
}
REF = RecordRef(source_id="rutas", external_id="1")


def shape(coordinates: tuple[Position, ...] = LOOP) -> Shape:
    return Shape(
        shape_id="tubus:shape:801",
        coordinates=coordinates,
        distance_m=round(line_length_m(list(coordinates)), 2),
        quality=Quality.OFFICIAL,
        source_id="rutas",
        source_record=REF,
        records=(REF,),
    )


def pattern(
    code: str = "801",
    terminal: str | None = "tubus:stop:b",
    variant_name: str | None = None,
) -> Pattern:
    attributes: dict[str, Any] = {"circuit": True, "sequence_source": "rutero_801"}
    if terminal is not None:
        attributes["terminal_stop_id"] = terminal
    return Pattern(
        pattern_id=f"tubus:pattern:{code}",
        route_id="tubus:route:801",
        shape_id="tubus:shape:801",
        variant_name=variant_name,
        source_id="rutas",
        records=(REF,),
        attributes=attributes,
    )


def sequence(code: str = "801", stops: str = "abc") -> list[PatternStop]:
    return [
        PatternStop(
            pattern_id=f"tubus:pattern:{code}",
            stop_id=f"tubus:stop:{name}",
            stop_sequence=number,
            shape_dist_traveled_m=None,
            sequence_quality=Quality.OFFICIAL if name != "c" else Quality.PROBABLE,
        )
        for number, name in enumerate(stops, start=1)
    ]


def stop(name: str) -> Stop:
    return Stop(
        stop_id=f"tubus:stop:{name}",
        stop_name=name,
        location_type=0,
        location=LOCATIONS[f"tubus:stop:{name}"],
        location_quality=Quality.OFFICIAL,
        address=None,
        zone=None,
        parent_station_id=None,
        platform_code=None,
        direction_hint=None,
        pattern_ids=("801",),
        source_id="paradas",
        source_record=None,
        records=(),
    )


def rutero(route_name: str = "Parque Los Pinos / Terminal Z.9") -> Rutero:
    return Rutero(
        schema_version=1,
        source_id="rutero_801",
        agency_id="tubus",
        pattern_code="801",
        route_name=route_name,
        terminal_stop_code="b",
        source={},
        stops=(
            RuteroStop(sequence=1, stop_code="a", address="a"),
            RuteroStop(sequence=2, stop_code="b", address="b"),
        ),
    )


@pytest.mark.parametrize(
    ("name", "express"),
    [
        ("Línea 12 (Directo Amate)", True),
        ("Línea 18 Exprés (Directo San Rafael)", True),
        ("Linea 18 Expres", True),
        ("Línea 13 Extensión", False),
        (None, False),
    ],
)
def test_is_express(name: str | None, express: bool) -> None:
    assert directions.is_express(name) is express


@pytest.mark.parametrize(
    ("route_name", "expected"),
    [
        (
            "Parque Los Pinos Z.7 / Terminal 4a avenida Z.9",
            ("Terminal 4a avenida Z.9", "Parque Los Pinos Z.7"),
        ),
        ("Ruta 801", (None, None)),
        ("A / B / C", (None, None)),
    ],
)
def test_headsigns(route_name: str, expected: tuple[str | None, str | None]) -> None:
    assert directions.headsigns(route_name) == expected


def test_cut_line_interpolates_the_ends() -> None:
    total = line_length_m(list(LINE))
    cut = directions.cut_line(LINE, total / 4, total / 2)

    assert cut[0] == pytest.approx((-90.4975, 14.600))
    assert cut[-1] == pytest.approx((-90.495, 14.600))
    assert line_length_m(cut) == pytest.approx(total / 4, rel=1e-3)
    with pytest.raises(ValueError, match="terminar después"):
        directions.cut_line(LINE, 10.0, 10.0)


def test_cut_circuit_wraps_around_the_start() -> None:
    total = line_length_m(list(LOOP))
    cut = directions.cut_circuit(LOOP, total - 100, 100)

    assert cut[0] == pytest.approx((-90.500, 14.600 + 100 / 111_195), abs=1e-6)
    assert cut[-1] == pytest.approx((-90.500 + 100 / 107_600, 14.600), abs=1e-5)
    assert line_length_m(cut) == pytest.approx(200, rel=1e-2)
    assert directions.cut_circuit(LOOP, total, 0.0) == [LOOP[-1], LOOP[0]]


def test_splits_a_circuit_at_the_terminal() -> None:
    outbound, inbound = directions.split_at_terminal(
        pattern(), shape(), sequence(), LOCATIONS, "Los Pinos / Terminal Z.9"
    ) or pytest.fail("La variante debía dividirse")

    assert [p.stop_id[-1] for p in outbound.pattern_stops] == ["a", "b"]
    # El regreso vuelve al origen, que se repite como última parada.
    assert [p.stop_id[-1] for p in inbound.pattern_stops] == ["b", "c", "a"]
    assert [p.stop_sequence for p in inbound.pattern_stops] == [1, 2, 3]
    assert [p.sequence_quality for p in inbound.pattern_stops] == [
        Quality.OFFICIAL,
        Quality.PROBABLE,
        Quality.OFFICIAL,
    ]
    assert (outbound.pattern.pattern_id, outbound.shape.shape_id) == (
        "tubus:pattern:801.0",
        "tubus:shape:801.0",
    )
    assert [d.pattern.direction_id for d in (outbound, inbound)] == [0, 1]
    assert [d.pattern.headsign for d in (outbound, inbound)] == [
        "Terminal Z.9",
        "Los Pinos",
    ]
    assert inbound.pattern.attributes["variant_pattern_id"] == "tubus:pattern:801"
    assert inbound.pattern.attributes["circuit"] is False
    for direction in (outbound, inbound):
        distances = [p.shape_dist_traveled_m for p in direction.pattern_stops]
        assert distances[0] == 0.0
        assert distances == sorted(d for d in distances if d is not None)
        assert distances[-1] == pytest.approx(direction.shape.distance_m, abs=1)
        assert direction.pattern_stops[-1].pattern_id == direction.pattern.pattern_id
    # Entre los dos sentidos cubren el circuito completo.
    assert outbound.shape.distance_m + inbound.shape.distance_m == pytest.approx(
        shape().distance_m, abs=1
    )


def test_split_keeps_overlapping_positions_without_distances() -> None:
    # En el regreso «b» queda antes que «c» sobre el trazado: no avanza.
    _, inbound = directions.split_at_terminal(
        pattern(terminal="tubus:stop:c"),
        shape(),
        sequence(stops="acb"),
        LOCATIONS,
        "x",
    ) or pytest.fail("La variante debía dividirse")

    assert [p.stop_id[-1] for p in inbound.pattern_stops] == ["c", "b", "a"]
    assert {p.shape_dist_traveled_m for p in inbound.pattern_stops} == {None}
    assert inbound.pattern.headsign is None


@pytest.mark.parametrize(
    ("variant", "coordinates", "reason"),
    [
        (pattern(terminal=None), LOOP, "sin_terminal"),
        (pattern(), LINE, "trazado_abierto"),
        (pattern(terminal="tubus:stop:c"), LOOP, "terminal_en_extremo"),
        (pattern(terminal="tubus:stop:a"), LOOP, "terminal_en_extremo"),
    ],
)
def test_does_not_guess_the_direction(
    variant: Pattern, coordinates: tuple[Position, ...], reason: str
) -> None:
    line = shape(coordinates)

    assert (
        directions.split_at_terminal(variant, line, sequence(), LOCATIONS, "x") is None
    )
    assert directions.split_reason(variant, line) == reason


# ---------------------------------------------------------------------------
# Integración con el constructor
# ---------------------------------------------------------------------------


def split(*patterns: Pattern, ruteros: tuple[Rutero, ...] = ()) -> Any:
    issues = builder._Issues()
    sequenced = builder._Sequenced(
        patterns=list(patterns),
        stops=[stop(name) for name in "abc"],
        pattern_stops=[
            s for p in patterns for s in sequence(p.pattern_id.rsplit(":", 1)[1])
        ],
    )
    return builder.split_directions(sequenced, [shape()], ruteros, issues), issues


def test_builder_replaces_the_variant_by_its_directions() -> None:
    directed, issues = split(pattern(), ruteros=(rutero(),))

    assert [p.pattern_id for p in directed.patterns] == [
        "tubus:pattern:801.0",
        "tubus:pattern:801.1",
    ]
    assert [p.headsign for p in directed.patterns] == [
        "Terminal Z.9",
        "Parque Los Pinos",
    ]
    # El trazado completo se conserva: es el registro publicado por la fuente.
    assert [s.shape_id for s in directed.shapes] == [
        "tubus:shape:801",
        "tubus:shape:801.0",
        "tubus:shape:801.1",
    ]
    assert {p.pattern_id for p in directed.pattern_stops} == {
        "tubus:pattern:801.0",
        "tubus:pattern:801.1",
    }
    assert issues.items == []


def test_builder_flags_undivided_and_indistinguishable_variants() -> None:
    directed, issues = split(
        pattern("801", terminal=None, variant_name="Ruta 801"),
        pattern("801001", terminal=None, variant_name="Ruta 801 (Directo)"),
    )
    found = sorted(
        (i.issue_type, i.entity_id, i.evidence.get("motivo")) for i in issues.items
    )

    assert [(p.direction_id, p.is_express) for p in directed.patterns] == [
        (None, False),
        (None, True),
    ]
    assert found == [
        ("sentido_sin_dividir", "tubus:pattern:801", "sin_terminal"),
        ("sentido_sin_dividir", "tubus:pattern:801001", "sin_terminal"),
        ("variante_igual", "tubus:pattern:801001", None),
    ]
    same = next(i for i in issues.items if i.issue_type == "variante_igual")
    assert same.evidence["igual_a"] == "tubus:pattern:801"


def test_builder_skips_variants_without_sequence() -> None:
    issues = builder._Issues()
    sequenced = builder._Sequenced(patterns=[pattern()], stops=[], pattern_stops=[])
    directed = builder.split_directions(sequenced, [shape()], (), issues)

    assert [p.pattern_id for p in directed.patterns] == ["tubus:pattern:801"]
    assert issues.items == []
