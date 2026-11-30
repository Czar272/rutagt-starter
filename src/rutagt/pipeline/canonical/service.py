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
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence

from rutagt.pipeline.canonical.models import (
    DayType,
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


def reference_windows(
    source: ServiceWindowSource, routes_by_agency: Mapping[str, Sequence[str]]
) -> tuple[list[ServiceWindow], list[ServiceWindowEntry]]:
    """Ventanas de un archivo de referencia y las entradas de rutas desconocidas.

    `routes_by_agency` da los códigos de ruta del dataset por agencia. Una
    entrada «*» cubre las rutas de su agencia sin entrada propia en el archivo.
    """
    specific = {
        (entry.agency_id, entry.route_code, entry.day_type)
        for entry in source.windows
        if entry.route_code != ALL_ROUTES
    }
    explicit_routes = {(a, r) for a, r, _ in specific}
    windows = []
    unknown = []
    for entry in source.windows:
        known = routes_by_agency.get(entry.agency_id, ())
        if entry.route_code == ALL_ROUTES:
            codes = [c for c in known if (entry.agency_id, c) not in explicit_routes]
        elif entry.route_code in known:
            codes = [entry.route_code]
        else:
            unknown.append(entry)
            continue
        windows += [
            window(
                f"{entry.agency_id}:route:{code}",
                entry.day_type,
                entry.start,
                entry.end,
                valid_from=source.valid_from,
                valid_to=source.valid_to,
                quality=source.quality,
                source_id=source.source_id,
            )
            for code in codes
        ]
    return windows, unknown


def best_windows(candidates: Iterable[ServiceWindow]) -> list[ServiceWindow]:
    """Ventanas de la fuente de mayor calidad de cada ruta.

    Lanza `ValueError` si, en ese nivel, un día queda cubierto dos veces: las
    fuentes se contradicen y hay que resolverlo en los archivos de referencia.
    """
    by_route: dict[str, list[ServiceWindow]] = defaultdict(list)
    for candidate in candidates:
        by_route[candidate.route_id].append(candidate)
    chosen = []
    for route_id in sorted(by_route):
        level = min((w.quality for w in by_route[route_id]), key=QUALITY_ORDER.index)
        windows = sorted(
            (w for w in by_route[route_id] if w.quality == level),
            key=lambda w: w.day_type,
        )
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
