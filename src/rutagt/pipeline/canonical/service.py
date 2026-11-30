"""Ventanas de servicio por ruta y tipo de día (ADR-0038).

Una ventana dice desde y hasta qué hora opera una ruta en un tipo de día, con
su vigencia, su calidad y su fuente. No es un horario de salidas: los
intervalos (RGT-46) y el calendario GTFS se derivan después.

Fuentes, de mayor a menor confianza (ADR-0031):

1. `official`: el rutero oficial de la variante (`service_hours`) o un archivo
   de `data/reference/service_windows/` transcrito de una fuente oficial.
2. `estimated`: un supuesto declarado del proyecto (`project_assumption`),
   como el horario del MVP, que se usa solo mientras falta el dato oficial.

Cada ruta toma las ventanas de su fuente de mayor calidad; no se mezclan
fuentes de calidad distinta en una misma ruta.

Los intervalos entre buses (ADR-0039) siguen las mismas reglas: son franjas
con un rango `min`–`max`, nunca horarios de salida, y una franja sin horas
cubre toda la ventana de su tipo de día.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Protocol

from rutagt.pipeline.canonical.models import (
    DayType,
    HeadwayBand,
    HeadwayEntry,
    HeadwaySource,
    Quality,
    Rutero,
    ServiceWindow,
    ServiceWindowEntry,
    ServiceWindowSource,
)

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
HOLIDAYS = "holidays"
"""Pseudodía de los feriados oficiales, que se resuelven al exportar GTFS."""
DAY_ORDER = (*WEEKDAYS, HOLIDAYS)

DAY_TYPES: dict[str, frozenset[str]] = {
    "monday_friday": frozenset(WEEKDAYS[:5]),
    "monday_saturday": frozenset(WEEKDAYS[:6]),
    "saturday": frozenset({"saturday"}),
    "sunday": frozenset({"sunday"}),
    "sunday_holidays": frozenset({"sunday", HOLIDAYS}),
    "holidays": frozenset({HOLIDAYS}),
    "daily": frozenset(WEEKDAYS),
}
"""Días que cubre cada tipo de día; coincide con `DayType`."""

QUALITY_ORDER = (Quality.OFFICIAL, Quality.PROBABLE, Quality.ESTIMATED)
"""Orden de la escala de ADR-0031 para los niveles que usan las ventanas."""

ALL_ROUTES = "*"

_TIME = re.compile(r"^(\d{2}):([0-5]\d)$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")


def seconds(time: str) -> int:
    """Segundos desde la medianoche de una hora «HH:MM» (puede pasar de 24:00)."""
    match = _TIME.match(time)
    if match is None:
        raise ValueError(f"Hora inválida: {time!r}")
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60


def first_day(value: str) -> str:
    """Fecha de inicio de una vigencia: «2025-03» da `2025-03-01`."""
    return f"{value}-01" if _MONTH.match(value) else value


def window(
    route_id: str,
    day_type: str,
    start: str,
    end: str,
    *,
    valid_from: str,
    valid_to: str | None,
    quality: Quality,
    source_id: str,
) -> ServiceWindow:
    """Ventana canónica de una ruta; lanza `ValueError` si el tipo de día no existe."""
    days = DAY_TYPES.get(day_type)
    if days is None:
        raise ValueError(f"Tipo de día desconocido: {day_type!r}")
    return ServiceWindow.model_validate(
        {
            "route_id": route_id,
            "day_type": day_type,
            **{day: day in days for day in WEEKDAYS},
            "holidays": HOLIDAYS in days,
            "start_seconds": seconds(start),
            "end_seconds": seconds(end),
            "valid_from": valid_from,
            "valid_to": valid_to,
            "quality": quality,
            "source_id": source_id,
        },
        strict=False,
    )


def rutero_windows(rutero: Rutero, route_id: str) -> list[ServiceWindow]:
    """Ventanas `official` del horario de servicio de un rutero.

    Lanza `ValueError` si el horario no tiene la forma `{tipo: {start, end}}`
    o si el rutero no declara `source.valid_from`.
    """
    if not rutero.service_hours:
        return []
    valid_from = rutero.source.get("valid_from")
    if not isinstance(valid_from, str):
        raise ValueError("El rutero tiene horario pero no declara source.valid_from")
    result = []
    for day_type, hours in sorted(rutero.service_hours.items()):
        if not isinstance(hours, dict) or not {"start", "end"} <= hours.keys():
            raise ValueError(f"Horario inválido para {day_type!r}: {hours!r}")
        result.append(
            window(
                route_id,
                day_type,
                str(hours["start"]),
                str(hours["end"]),
                valid_from=first_day(valid_from),
                valid_to=None,
                quality=Quality.OFFICIAL,
                source_id=rutero.source_id,
            )
        )
    return result


class _RouteEntry(Protocol):
    @property
    def agency_id(self) -> str: ...
    @property
    def route_code(self) -> str: ...


class _RouteItem(Protocol):
    @property
    def route_id(self) -> str: ...
    @property
    def quality(self) -> Quality: ...


def expand_routes[EntryT: _RouteEntry](
    entries: Sequence[EntryT], routes_by_agency: Mapping[str, Sequence[str]]
) -> tuple[list[tuple[EntryT, str]], list[EntryT]]:
    """Ruta de cada entrada y las entradas de rutas desconocidas.

    `routes_by_agency` da los códigos de ruta del dataset por agencia. Una
    entrada «*» cubre las rutas de su agencia sin entrada propia en el archivo.
    """
    explicit = {
        (entry.agency_id, entry.route_code)
        for entry in entries
        if entry.route_code != ALL_ROUTES
    }
    expanded = []
    unknown = []
    for entry in entries:
        known = routes_by_agency.get(entry.agency_id, ())
        if entry.route_code == ALL_ROUTES:
            codes = [c for c in known if (entry.agency_id, c) not in explicit]
        elif entry.route_code in known:
            codes = [entry.route_code]
        else:
            unknown.append(entry)
            continue
        expanded += [(entry, f"{entry.agency_id}:route:{code}") for code in codes]
    return expanded, unknown


def reference_windows(
    source: ServiceWindowSource, routes_by_agency: Mapping[str, Sequence[str]]
) -> tuple[list[ServiceWindow], list[ServiceWindowEntry]]:
    """Ventanas de un archivo de referencia y las entradas de rutas desconocidas."""
    expanded, unknown = expand_routes(source.windows, routes_by_agency)
    windows = [
        window(
            route_id,
            entry.day_type,
            entry.start,
            entry.end,
            valid_from=source.valid_from,
            valid_to=source.valid_to,
            quality=source.quality,
            source_id=source.source_id,
        )
        for entry, route_id in expanded
    ]
    return windows, unknown


def best_by_route[ItemT: _RouteItem](
    candidates: Iterable[ItemT],
) -> dict[str, list[ItemT]]:
    """Por ruta, los elementos de su fuente de mayor calidad."""
    by_route: dict[str, list[ItemT]] = defaultdict(list)
    for candidate in candidates:
        by_route[candidate.route_id].append(candidate)
    chosen = {}
    for route_id in sorted(by_route):
        level = min((i.quality for i in by_route[route_id]), key=QUALITY_ORDER.index)
        chosen[route_id] = [i for i in by_route[route_id] if i.quality == level]
    return chosen


def best_windows(candidates: Iterable[ServiceWindow]) -> list[ServiceWindow]:
    """Ventanas de la fuente de mayor calidad de cada ruta.

    Lanza `ValueError` si, en ese nivel, un día queda cubierto dos veces: las
    fuentes se contradicen y hay que resolverlo en los archivos de referencia.
    """
    chosen = []
    for route_id, found in best_by_route(candidates).items():
        windows = sorted(found, key=lambda w: w.day_type)
        covered: dict[str, DayType] = {}
        for item in windows:
            for day in (d for d in DAY_ORDER if d in DAY_TYPES[item.day_type]):
                if day in covered:
                    raise ValueError(
                        f"{route_id} tiene dos ventanas para {day}: "
                        f"{covered[day]} y {item.day_type}"
                    )
                covered[day] = item.day_type
        chosen += windows
    return chosen


def reference_headways(
    source: HeadwaySource,
    routes_by_agency: Mapping[str, Sequence[str]],
    windows: Mapping[tuple[str, str], ServiceWindow],
) -> tuple[list[HeadwayBand], list[HeadwayEntry], list[tuple[str, HeadwayEntry]]]:
    """Franjas de un archivo de intervalos.

    Devuelve las franjas, las entradas de rutas desconocidas y las entradas
    sin horas cuya ruta no tiene ventana de ese tipo de día (`windows` va por
    ruta y tipo de día), que no se pueden ubicar.
    """
    expanded, unknown = expand_routes(source.headways, routes_by_agency)
    bands = []
    unplaced = []
    for entry, route_id in expanded:
        if entry.start is not None and entry.end is not None:
            start, end = seconds(entry.start), seconds(entry.end)
        elif (route_id, entry.day_type) in windows:
            service = windows[route_id, entry.day_type]
            start, end = service.start_seconds, service.end_seconds
        else:
            unplaced.append((route_id, entry))
            continue
        bands.append(
            HeadwayBand(
                route_id=route_id,
                day_type=entry.day_type,
                start_seconds=start,
                end_seconds=end,
                min_headway_seconds=entry.min_minutes * 60,
                max_headway_seconds=entry.max_minutes * 60,
                valid_from=source.valid_from,
                valid_to=source.valid_to,
                quality=source.quality,
                source_id=source.source_id,
            )
        )
    return bands, unknown, unplaced


def best_bands(candidates: Iterable[HeadwayBand]) -> list[HeadwayBand]:
    """Franjas de la fuente de mayor calidad de cada ruta.

    Lanza `ValueError` si dos franjas de ese nivel se superponen en un mismo
    día y hora.
    """
    chosen = []
    for route_id, found in best_by_route(candidates).items():
        bands = sorted(found, key=lambda b: (b.day_type, b.start_seconds))
        for i, band in enumerate(bands):
            for other in bands[i + 1 :]:
                shared = DAY_TYPES[band.day_type] & DAY_TYPES[other.day_type]
                if shared and (
                    band.start_seconds < other.end_seconds
                    and other.start_seconds < band.end_seconds
                ):
                    raise ValueError(
                        f"{route_id} tiene franjas superpuestas: {band.day_type} "
                        f"desde {band.start_seconds} s y {other.day_type} "
                        f"desde {other.start_seconds} s"
                    )
        chosen += bands
    return chosen


def within_window(band: HeadwayBand, service: ServiceWindow | None) -> bool:
    """Indica si la franja cae dentro de la ventana de su tipo de día."""
    return (
        service is not None
        and service.start_seconds <= band.start_seconds
        and band.end_seconds <= service.end_seconds
    )
