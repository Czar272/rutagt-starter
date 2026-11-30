"""Sentidos operativos de cada variante (ADR-0037).

Un `route_pattern` es una variante **en un sentido** (ADR-0008). Las capas
municipales publican cada variante como un circuito: el trazado termina donde
empieza y la secuencia (ADR-0036) recorre la ida y el regreso. La separación
en sentidos usa la parada terminal del rutero oficial:

- **Sentido 0**: del origen del rutero (su primera parada) a la terminal.
- **Sentido 1**: de la terminal de regreso al origen, que se repite como
  última parada para que cada viaje vaya de terminal a terminal.

Cada sentido recibe su tramo del trazado, recortado en la posición de sus
paradas extremas, y distancias medidas desde el inicio de ese tramo. Sin
terminal, en un trazado abierto o con la terminal en un extremo de la
secuencia, la variante no se divide: el sentido no se inventa.
"""

import bisect
import itertools
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from rutagt.pipeline.canonical.models import (
    Pattern,
    PatternStop,
    Position,
    Shape,
)
from rutagt.pipeline.canonical.sequences import is_circuit, project
from rutagt.pipeline.normalizers.common import haversine_m, line_length_m

_EXPRESS = re.compile(r"\b(directo|expr[eé]s)\b", re.IGNORECASE)
_ROUTE_ENDS = re.compile(r"\s+/\s+")


def is_express(variant_name: str | None) -> bool:
    """Una variante «Directo» o «Exprés» no hace todas las paradas de la línea."""
    return bool(variant_name and _EXPRESS.search(variant_name))


def headsigns(route_name: str) -> tuple[str | None, str | None]:
    """Destinos de cada sentido según el nombre «Origen / Terminal» del rutero.

    El sentido 0 va hacia la terminal y el 1 regresa al origen. Si el nombre no
    tiene exactamente dos extremos, no se adivina el destino.
    """
    ends = _ROUTE_ENDS.split(route_name.strip())
    if len(ends) != 2 or not all(ends):
        return None, None
    origin, terminal = ends
    return terminal, origin


def _cumulative(line: Sequence[Position]) -> list[float]:
    distances = [0.0]
    for a, b in itertools.pairwise(line):
        distances.append(distances[-1] + haversine_m(a, b))
    return distances


def _point_at(
    line: Sequence[Position], cumulative: Sequence[float], position_m: float
) -> Position:
    """Punto del trazado a `position_m` metros del inicio, interpolado."""
    if position_m <= 0:
        return line[0]
    if position_m >= cumulative[-1]:
        return line[-1]
    index = bisect.bisect_right(cumulative, position_m) - 1
    segment = cumulative[index + 1] - cumulative[index]
    t = 0.0 if segment == 0 else (position_m - cumulative[index]) / segment
    (lon_a, lat_a), (lon_b, lat_b) = line[index], line[index + 1]
    return (lon_a + t * (lon_b - lon_a), lat_a + t * (lat_b - lat_a))


def cut_line(line: Sequence[Position], start_m: float, end_m: float) -> list[Position]:
    """Tramo de una línea entre dos posiciones medidas desde su inicio."""
    if end_m <= start_m:
        raise ValueError("El tramo debe terminar después de empezar")
    cumulative = _cumulative(line)
    inner = [
        point
        for point, distance in zip(line, cumulative, strict=True)
        if start_m < distance < end_m
    ]
    return [
        _point_at(line, cumulative, start_m),
        *inner,
        _point_at(line, cumulative, end_m),
    ]


def cut_circuit(
    line: Sequence[Position], start_m: float, end_m: float
) -> list[Position]:
    """Tramo de un circuito; si `end_m` no supera a `start_m`, da la vuelta."""
    if end_m > start_m:
        return cut_line(line, start_m, end_m)
    total = _cumulative(line)[-1]
    head = cut_line(line, start_m, total) if start_m < total else [line[-1]]
    tail = cut_line(line, 0.0, end_m) if end_m > 0 else [line[0]]
    return head + tail


@dataclass(frozen=True)
class Direction:
    """Variante en un sentido, con su tramo de trazado y su secuencia."""

    pattern: Pattern
    shape: Shape
    pattern_stops: list[PatternStop]


def _positions(
    shape: Shape, sequence: Sequence[PatternStop], locations: Mapping[str, Position]
) -> list[float]:
    """Posición de cada parada sobre el trazado completo, como en ADR-0036."""
    return [
        project(locations[p.stop_id], shape.coordinates).position_m for p in sequence
    ]


def _direction(
    pattern: Pattern,
    shape: Shape,
    direction_id: int,
    headsign: str | None,
    members: Sequence[tuple[PatternStop, float]],
) -> Direction:
    code = pattern.pattern_id.rsplit(":", 1)[1]
    agency = pattern.pattern_id.split(":", 1)[0]
    start, end = members[0][1], members[-1][1]
    coordinates = cut_circuit(shape.coordinates, start, end)
    total = _cumulative(shape.coordinates)[-1]
    # El cierre del circuito agrega el tramo entre el final y el inicio del
    # trazado, que en un circuito mide como mucho `CLOSED_SHAPE_M`.
    closing = haversine_m(shape.coordinates[-1], shape.coordinates[0])
    distances: list[float] = []
    for _, position in members:
        travelled = position - start
        if travelled < 0 or (travelled == 0 and distances):
            travelled += total + closing
        distances.append(round(travelled, 2))
    keep = all(a <= b for a, b in itertools.pairwise(distances))
    new_shape = shape.model_copy(
        update={
            "shape_id": f"{agency}:shape:{code}.{direction_id}",
            "coordinates": tuple(coordinates),
            "distance_m": round(line_length_m(coordinates), 2),
        }
    )
    pattern_id = f"{pattern.pattern_id}.{direction_id}"
    return Direction(
        pattern=pattern.model_copy(
            update={
                "pattern_id": pattern_id,
                "shape_id": new_shape.shape_id,
                "direction_id": direction_id,
                "headsign": headsign,
                "attributes": {
                    **pattern.attributes,
                    "circuit": is_circuit(new_shape),
                    "variant_pattern_id": pattern.pattern_id,
                },
            }
        ),
        shape=new_shape,
        pattern_stops=[
            stop.model_copy(
                update={
                    "pattern_id": pattern_id,
                    "stop_sequence": number,
                    "shape_dist_traveled_m": (
                        min(distance, new_shape.distance_m) if keep else None
                    ),
                }
            )
            for number, ((stop, _), distance) in enumerate(
                zip(members, distances, strict=True), start=1
            )
        ],
    )


def split_at_terminal(
    pattern: Pattern,
    shape: Shape,
    sequence: Sequence[PatternStop],
    locations: Mapping[str, Position],
    route_name: str,
) -> list[Direction] | None:
    """Divide un circuito en sus dos sentidos en la parada terminal.

    Devuelve `None` si la variante no tiene terminal en su secuencia, si el
    trazado no es un circuito o si la terminal es la primera o la última
    parada: en esos casos el sentido no se puede deducir.
    """
    terminal = pattern.attributes.get("terminal_stop_id")
    stop_ids = [p.stop_id for p in sequence]
    if terminal not in stop_ids or not is_circuit(shape):
        return None
    index = stop_ids.index(terminal)
    if index in (0, len(sequence) - 1):
        return None
    members = list(zip(sequence, _positions(shape, sequence, locations), strict=True))
    to_terminal, to_origin = headsigns(route_name)
    return [
        _direction(pattern, shape, 0, to_terminal, members[: index + 1]),
        _direction(pattern, shape, 1, to_origin, [*members[index:], members[0]]),
    ]


def split_reason(pattern: Pattern, shape: Shape | None) -> str:
    """Motivo por el que una variante con secuencia no se dividió."""
    if "terminal_stop_id" not in pattern.attributes:
        return "sin_terminal"
    if shape is None or not is_circuit(shape):
        return "trazado_abierto"
    return "terminal_en_extremo"
