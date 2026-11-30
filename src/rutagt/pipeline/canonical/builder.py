"""Constructor canónico: combina los lotes de staging de un snapshot (ADR-0035).

Función pura: recibe los lotes ya leídos y la configuración, y devuelve un
`CanonicalDataset`. Reglas:

- **Rutas y variantes**: una `Route` por código de ruta y un `Pattern` por
  variante (o por ruta si la fuente no tiene variantes).
- **Trazados**: las variantes con coordenadas idénticas comparten un `Shape`,
  con el código menor del grupo. Un trazado unido desde varios tramos
  (`tramos_unidos`) queda `probable`; el resto, `official` (ADR-0031).
- **Paradas físicas**: los registros con el mismo nombre a menos de
  `SAME_PLACE_M` son una sola parada (la fuente repite el andén por variante).
- **Estaciones** (`group_stations`): las paradas con el mismo nombre forman una
  estación (`location_type = 1`) en el centroide de sus andenes, que quedan
  como hijos (`parent_station_id`) numerados `1, 2, …` por su primer registro.
- **Problemas**: los de staging pasan a `data_issue` sobre la entidad de su
  registro; el constructor añade `estacion_dispersa`, `nombres_unificados` y
  `sentido_contradictorio`.
- **Sentidos** (ADR-0037): una variante con secuencia de rutero se divide en
  sus dos sentidos en la parada terminal; sin terminal queda entera, sin
  `direction_id`, con `sentido_sin_dividir`. Las variantes de una ruta con las
  mismas paradas en el mismo orden quedan con `variante_igual`.
- **Ventanas de servicio** (ADR-0038): cada ruta toma las de su fuente de mayor
  calidad (rutero o archivo de referencia oficial, y si no, el supuesto del
  MVP con `ventana_supuesta`); sin ninguna queda `sin_ventana_servicio`.
- **Intervalos** (ADR-0039): franjas con un rango de intervalo entre buses,
  con las mismas reglas de calidad (`frecuencia_supuesta`, `sin_frecuencia`);
  una franja fuera de la ventana de servicio queda con
  `frecuencia_fuera_de_ventana`.

No fusiona paradas distintas por cercanía ni resuelve duplicados posibles
(`numero_repetido`, `sentido_duplicado`): quedan como incidencias abiertas
para curación con evidencia.
"""

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from rutagt.core.errors import ConfigurationError, SourceError
from rutagt.pipeline.canonical.directions import (
    is_express,
    split_at_terminal,
    split_reason,
)
from rutagt.pipeline.canonical.fares import GENERAL, best_fares, reference_fares
from rutagt.pipeline.canonical.identifiers import (
    code_order,
    entity_id,
    place_key,
)
from rutagt.pipeline.canonical.models import (
    Agency,
    CanonicalDataset,
    DataIssue,
    DataSource,
    FareProduct,
    FareRule,
    FareSource,
    HeadwayBand,
    HeadwaySource,
    Pattern,
    PatternStop,
    Quality,
    RecordRef,
    ReferenceSource,
    Route,
    Rutero,
    ServiceWindow,
    ServiceWindowSource,
    Shape,
    SourceRecord,
    Stop,
    Transfer,
    TransferSource,
)
from rutagt.pipeline.canonical.sequences import (
    SequenceResult,
    is_circuit,
    sequence_with_rutero,
    sequence_without_rutero,
)
from rutagt.pipeline.canonical.service import (
    best_bands,
    best_windows,
    reference_headways,
    reference_windows,
    rutero_windows,
    within_window,
)
from rutagt.pipeline.canonical.transfers import (
    best_transfers,
    proximity_transfers,
    reference_transfers,
)
from rutagt.pipeline.normalizers.common import haversine_m
from rutagt.pipeline.normalizers.models import (
    Severity,
    StagedRoute,
    StagedShape,
    StagedStop,
    StagingBatch,
)

Source = dict[str, Any]
"""Entrada de `config/sources.json`."""

SAME_PLACE_M = 1.0
"""Distancia hasta la que dos registros con el mismo nombre son la misma parada.

En 2025 los andenes repetidos por variante tienen coordenadas idénticas.
"""

STATION_RADIUS_M = 300.0
"""Distancia máxima de un andén al centro de su estación; la mayor de 2025 es 101 m."""


def _order(ref: RecordRef) -> tuple[str, tuple[int, int, str]]:
    return ref.source_id, code_order(ref.external_id)


def ref_of(record: StagedStop | StagedRoute | StagedShape) -> RecordRef:
    """Referencia al registro de origen de un registro de staging."""
    return RecordRef(
        source_id=record.source.source_id, external_id=record.source.external_id
    )


def checksum(value: Any) -> str:
    """SHA-256 del JSON canónico de un valor (claves ordenadas, sin espacios)."""
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


@dataclass
class _Issues:
    """Acumula problemas y los convierte en `DataIssue` con su clave estable."""

    items: list[DataIssue] = field(default_factory=list)

    def add(
        self,
        *,
        source_id: str,
        entity_type: str,
        entity_id: str,
        issue_type: str,
        description: str,
        severity: Severity,
        evidence: Mapping[str, Any],
    ) -> None:
        full_evidence = {"severity": str(severity), **evidence}
        key = checksum([source_id, entity_type, entity_id, issue_type, full_evidence])
        self.items.append(
            DataIssue(
                issue_key=key,
                entity_type=entity_type,
                entity_id=entity_id,
                issue_type=issue_type,
                description=description,
                source_id=source_id,
                evidence=full_evidence,
            )
        )

    def from_staging(
        self, batch: StagingBatch, entity_of: Mapping[str, tuple[str, str]]
    ) -> None:
        """Problemas de un lote sobre la entidad de su registro, o sobre la fuente."""
        for issue in batch.issues:
            entity_type, entity = entity_of.get(
                issue.external_id or "", ("data_source", batch.source_id)
            )
            evidence = dict(issue.evidence)
            if issue.external_id is not None:
                evidence["external_id"] = issue.external_id
            self.add(
                source_id=batch.source_id,
                entity_type=entity_type,
                entity_id=entity,
                issue_type=issue.code,
                description=issue.message,
                severity=issue.severity,
                evidence=evidence,
            )


def _refs(
    records: Iterable[StagedStop | StagedRoute | StagedShape],
) -> tuple[RecordRef, ...]:
    return tuple(sorted({ref_of(record) for record in records}, key=_order))


def _has_issue(batch: StagingBatch, code: str) -> set[str]:
    return {
        issue.external_id
        for issue in batch.issues
        if issue.code == code and issue.external_id is not None
    }


# ---------------------------------------------------------------------------
# Rutas, variantes y trazados
# ---------------------------------------------------------------------------


def pattern_code(record: StagedRoute | StagedShape) -> str:
    """Código de la variante, o de la ruta si la fuente no tiene variantes."""
    return record.variant_code or record.route_code


@dataclass
class _RouteNetwork:
    routes: list[Route]
    shapes: list[Shape]
    patterns: list[Pattern]
    entity_of: dict[str, tuple[str, str]]


def build_routes(batch: StagingBatch, agency_id: str) -> _RouteNetwork:
    """Rutas, variantes y trazados de un lote de rutas."""
    staged_routes = [r for r in batch.records if isinstance(r, StagedRoute)]
    staged_shapes = [r for r in batch.records if isinstance(r, StagedShape)]
    joined = _has_issue(batch, "tramos_unidos")

    by_route: dict[str, list[StagedRoute]] = defaultdict(list)
    for route in staged_routes:
        by_route[route.route_code].append(route)
    routes = []
    for code in sorted(by_route, key=code_order):
        variants = sorted(by_route[code], key=lambda r: code_order(pattern_code(r)))
        base = variants[0]
        routes.append(
            Route(
                route_id=entity_id(agency_id, "route", code),
                agency_id=agency_id,
                official_code=code,
                route_short_name=base.short_name,
                route_long_name=base.long_name,
                route_type=base.route_type,
                source_id=batch.source_id,
                source_record=ref_of(base),
                records=_refs(variants),
            )
        )

    by_geometry: dict[tuple[tuple[float, float], ...], list[StagedShape]] = defaultdict(
        list
    )
    for shape in staged_shapes:
        by_geometry[shape.coordinates].append(shape)
    shapes = []
    shape_of: dict[str, str] = {}
    for group in by_geometry.values():
        group.sort(key=lambda s: code_order(pattern_code(s)))
        first = group[0]
        shape_id = entity_id(agency_id, "shape", pattern_code(first))
        shape_of.update((pattern_code(s), shape_id) for s in group)
        shapes.append(
            Shape(
                shape_id=shape_id,
                coordinates=first.coordinates,
                distance_m=round(first.length_m, 2),
                quality=(
                    Quality.PROBABLE
                    if any(s.source.external_id in joined for s in group)
                    else Quality.OFFICIAL
                ),
                source_id=batch.source_id,
                source_record=ref_of(first),
                records=_refs(group),
            )
        )
    shapes.sort(key=lambda s: code_order(s.shape_id.rsplit(":", 1)[1]))

    patterns = []
    entity_of: dict[str, tuple[str, str]] = {}
    for route in sorted(staged_routes, key=lambda r: code_order(pattern_code(r))):
        code = pattern_code(route)
        pattern_id = entity_id(agency_id, "pattern", code)
        entity_of[route.source.external_id] = ("route_pattern", pattern_id)
        patterns.append(
            Pattern(
                pattern_id=pattern_id,
                route_id=entity_id(agency_id, "route", route.route_code),
                shape_id=shape_of.get(code),
                variant_name=route.long_name,
                source_id=batch.source_id,
                records=(ref_of(route),),
            )
        )
    return _RouteNetwork(routes, shapes, patterns, entity_of)


# ---------------------------------------------------------------------------
# Paradas, andenes y estaciones
# ---------------------------------------------------------------------------


def _record_order(record: StagedStop) -> tuple[int, int, str]:
    return code_order(record.source.external_id)


def _common_name(records: list[StagedStop]) -> str:
    """Nombre más frecuente; en empate, el del primer registro."""
    counts = Counter(record.name for record in records)
    top = max(counts.values())
    return next(record.name for record in records if counts[record.name] == top)


def physical_stops(records: list[StagedStop]) -> list[list[StagedStop]]:
    """Agrupa los registros de un mismo nombre que están en el mismo lugar."""
    clusters: list[list[StagedStop]] = []
    for record in sorted(records, key=_record_order):
        for cluster in clusters:
            if haversine_m(cluster[0].position, record.position) <= SAME_PLACE_M:
                cluster.append(record)
                break
        else:
            clusters.append([record])
    return clusters


def centroid(positions: Iterable[tuple[float, float]]) -> tuple[float, float]:
    """Centroide simple de posiciones cercanas (escala de una estación)."""
    points = list(positions)
    return (
        round(sum(p[0] for p in points) / len(points), 9),
        round(sum(p[1] for p in points) / len(points), 9),
    )


@dataclass
class _StopContext:
    agency_id: str
    source_id: str
    patterns: set[str]
    issues: _Issues
    entity_of: dict[str, tuple[str, str]] = field(default_factory=dict)


def _stop(
    ctx: _StopContext,
    stop_id: str,
    cluster: list[StagedStop],
    *,
    parent: str | None = None,
    platform_code: str | None = None,
) -> Stop:
    first = cluster[0]
    hints = sorted({r.direction_hint for r in cluster if r.direction_hint})
    if len(hints) > 1:
        ctx.issues.add(
            source_id=ctx.source_id,
            entity_type="stop",
            entity_id=stop_id,
            issue_type="sentido_contradictorio",
            description=f"{first.name} tiene registros con sentidos distintos",
            severity=Severity.WARNING,
            evidence={"sentidos": hints},
        )
    pattern_ids = sorted(
        {
            entity_id(ctx.agency_id, "pattern", code)
            for record in cluster
            for code in record.route_codes
            if code in ctx.patterns
        },
        key=lambda p: code_order(p.rsplit(":", 1)[1]),
    )
    for record in cluster:
        ctx.entity_of[record.source.external_id] = ("stop", stop_id)
    return Stop(
        stop_id=stop_id,
        stop_name=_common_name(cluster),
        location_type=0,
        location=first.position,
        location_quality=Quality.OFFICIAL,
        address=first.address,
        zone=first.zone,
        parent_station_id=parent,
        platform_code=platform_code,
        direction_hint=hints[0] if len(hints) == 1 else None,
        pattern_ids=tuple(pattern_ids),
        source_id=ctx.source_id,
        source_record=ref_of(first),
        records=_refs(cluster),
    )


def _station(ctx: _StopContext, key: str, platforms: list[Stop]) -> Stop:
    station_id = entity_id(ctx.agency_id, "stop", key)
    center = centroid(p.location for p in platforms)
    radius = max(haversine_m(center, p.location) for p in platforms)
    names = sorted({p.stop_name for p in platforms})
    first = platforms[0]
    if radius > STATION_RADIUS_M:
        ctx.issues.add(
            source_id=ctx.source_id,
            entity_type="stop",
            entity_id=station_id,
            issue_type="estacion_dispersa",
            description=(
                f"Un andén de {first.stop_name} está a {radius:.0f} m del centro "
                "de la estación"
            ),
            severity=Severity.WARNING,
            evidence={"radio_m": round(radius, 1)},
        )
    if len(names) > 1:
        ctx.issues.add(
            source_id=ctx.source_id,
            entity_type="stop",
            entity_id=station_id,
            issue_type="nombres_unificados",
            description=f"Andenes con nombres distintos unidos en {key}",
            severity=Severity.INFO,
            evidence={"nombres": names},
        )
    return Stop(
        stop_id=station_id,
        stop_name=Counter(p.stop_name for p in platforms).most_common(1)[0][0],
        location_type=1,
        location=center,
        location_quality=Quality.PROBABLE,
        address=first.address,
        zone=first.zone,
        parent_station_id=None,
        platform_code=None,
        direction_hint=None,
        pattern_ids=tuple(
            sorted(
                {p for platform in platforms for p in platform.pattern_ids},
                key=lambda p: code_order(p.rsplit(":", 1)[1]),
            )
        ),
        source_id=ctx.source_id,
        source_record=None,
        records=(),
    )


def build_stops(
    batch: StagingBatch,
    agency_id: str,
    patterns: Iterable[Pattern],
    *,
    group_stations: bool,
    issues: _Issues,
) -> tuple[list[Stop], dict[str, tuple[str, str]]]:
    """Paradas de un lote; con `group_stations`, estaciones y sus andenes."""
    ctx = _StopContext(
        agency_id=agency_id,
        source_id=batch.source_id,
        patterns={p.pattern_id.rsplit(":", 1)[1] for p in patterns},
        issues=issues,
    )
    by_place: dict[str, list[StagedStop]] = defaultdict(list)
    for record in batch.records:
        if isinstance(record, StagedStop):
            by_place[place_key(record.name)].append(record)

    stops: list[Stop] = []
    for key in sorted(by_place):
        clusters = physical_stops(by_place[key])
        if group_stations:
            station_id = entity_id(agency_id, "stop", key)
            platforms = [
                _stop(
                    ctx,
                    entity_id(agency_id, "stop", f"{key}.{number}"),
                    cluster,
                    parent=station_id,
                    platform_code=str(number),
                )
                for number, cluster in enumerate(clusters, start=1)
            ]
            stops.append(_station(ctx, key, platforms))
            stops.extend(platforms)
        elif len(clusters) == 1:
            stops.append(_stop(ctx, entity_id(agency_id, "stop", key), clusters[0]))
        else:
            stops.extend(
                _stop(ctx, entity_id(agency_id, "stop", f"{key}.{number}"), cluster)
                for number, cluster in enumerate(clusters, start=1)
            )
    return stops, ctx.entity_of


# ---------------------------------------------------------------------------
# Secuencias (ADR-0036)
# ---------------------------------------------------------------------------


@dataclass
class _Sequenced:
    patterns: list[Pattern]
    stops: list[Stop]
    pattern_stops: list[PatternStop]


def _ruteros_by_pattern(
    ruteros: Sequence[Rutero], patterns: Iterable[Pattern], issues: _Issues
) -> dict[str, Rutero]:
    known = {pattern.pattern_id for pattern in patterns}
    found: dict[str, Rutero] = {}
    for rutero in ruteros:
        pattern_id = entity_id(rutero.agency_id, "pattern", rutero.pattern_code)
        if pattern_id not in known:
            # La fuente dejó de publicar la variante o el dataset es parcial.
            issues.add(
                source_id=rutero.source_id,
                entity_type="data_source",
                entity_id=rutero.source_id,
                issue_type="rutero_sin_variante",
                description=f"El rutero es de {pattern_id}, que no está en el dataset",
                severity=Severity.WARNING,
                evidence={"pattern_id": pattern_id},
            )
            continue
        if pattern_id in found:
            raise ConfigurationError(f"Hay dos ruteros para {pattern_id}")
        found[pattern_id] = rutero
    return found


def _with_rutero(
    pattern: Pattern,
    shape: Shape,
    served: list[Stop],
    rutero: Rutero,
    issues: _Issues,
    codes: dict[str, set[str]],
) -> tuple[SequenceResult, dict[str, Any]]:
    result = sequence_with_rutero(pattern.pattern_id, shape, served, rutero)
    attributes: dict[str, Any] = {"sequence_source": rutero.source_id}
    for assignment in result.assignments:
        stop = assignment.stop
        if assignment.stop_code == rutero.terminal_stop_code:
            attributes["terminal_stop_id"] = stop.stop_id
        if assignment.confirmed:
            codes[stop.stop_id].add(assignment.stop_code)
            continue
        reviewed = assignment.reviewed is not None
        issues.add(
            source_id=rutero.source_id,
            entity_type="stop",
            entity_id=stop.stop_id,
            issue_type=(
                "asignacion_contradice_revision" if reviewed else "parada_por_revisar"
            ),
            description=(
                f"La parada {assignment.stop_code} del rutero se asignó a "
                f"{stop.stop_name}, "
                + (
                    f"pero la revisión manual eligió el registro {assignment.reviewed}"
                    if reviewed
                    else "con una dirección poco parecida"
                )
            ),
            severity=Severity.WARNING,
            evidence={
                "pattern_id": pattern.pattern_id,
                "secuencia": assignment.sequence,
                "codigo": assignment.stop_code,
                "puntaje": assignment.score,
                "registros": [r.external_id for r in stop.records],
                "revision": assignment.reviewed,
            },
        )
    excluded = {r.external_id: r.reason for r in rutero.excluded_layer_records}
    for stop in result.unassigned:
        reasons = [
            excluded[r.external_id] for r in stop.records if r.external_id in excluded
        ]
        issues.add(
            source_id=rutero.source_id,
            entity_type="stop",
            entity_id=stop.stop_id,
            issue_type="parada_fuera_de_rutero",
            description=(
                f"{stop.stop_name} sirve a {pattern.pattern_id} según la capa, "
                "pero no está en su rutero"
            ),
            severity=Severity.WARNING,
            evidence={
                "pattern_id": pattern.pattern_id,
                "registros": [r.external_id for r in stop.records],
                "motivo_revision": reasons[0] if reasons else None,
            },
        )
    return result, attributes


def _official_codes(
    stops: list[Stop], codes: Mapping[str, set[str]], issues: _Issues
) -> list[Stop]:
    """Asigna a cada parada el código del rutero que la identificó."""
    result = []
    for stop in stops:
        found = sorted(codes.get(stop.stop_id, set()))
        if len(found) > 1:
            issues.add(
                source_id=stop.source_id,
                entity_type="stop",
                entity_id=stop.stop_id,
                issue_type="codigo_contradictorio",
                description=f"{stop.stop_name} tiene códigos distintos en los ruteros",
                severity=Severity.WARNING,
                evidence={"codigos": found},
            )
        result.append(
            stop.model_copy(update={"stop_code": found[0]}) if len(found) == 1 else stop
        )
    return result


def sequence_patterns(
    patterns: list[Pattern],
    shapes: list[Shape],
    stops: list[Stop],
    ruteros: Sequence[Rutero],
    issues: _Issues,
) -> _Sequenced:
    """Secuencia de cada variante con trazado: del rutero o por proyección."""
    shape_by_id = {shape.shape_id: shape for shape in shapes}
    by_rutero = _ruteros_by_pattern(ruteros, patterns, issues)
    served: dict[str, list[Stop]] = defaultdict(list)
    for stop in stops:
        if stop.location_type == 0:
            for pattern_id in stop.pattern_ids:
                served[pattern_id].append(stop)

    codes: dict[str, set[str]] = defaultdict(set)
    result_patterns = []
    pattern_stops: list[PatternStop] = []
    for pattern in patterns:
        shape = shape_by_id.get(pattern.shape_id or "")
        members = served.get(pattern.pattern_id, [])
        if shape is None or not members:
            result_patterns.append(pattern)
            continue
        attributes: dict[str, Any] = {"circuit": is_circuit(shape)}
        result: SequenceResult | None = None
        rutero = by_rutero.get(pattern.pattern_id)
        if rutero is not None:
            try:
                result, extra = _with_rutero(
                    pattern, shape, members, rutero, issues, codes
                )
                attributes.update(extra)
            except ValueError:
                issues.add(
                    source_id=rutero.source_id,
                    entity_type="route_pattern",
                    entity_id=pattern.pattern_id,
                    issue_type="rutero_incompleto",
                    description=(
                        f"La capa tiene menos paradas de {pattern.pattern_id} "
                        "que el rutero"
                    ),
                    severity=Severity.WARNING,
                    evidence={"rutero": len(rutero.stops), "capa": len(members)},
                )
        if result is None:
            result = sequence_without_rutero(pattern.pattern_id, shape, members)
            attributes["sequence_source"] = "trazado"
            issues.add(
                source_id=pattern.source_id,
                entity_type="route_pattern",
                entity_id=pattern.pattern_id,
                issue_type="secuencia_sin_rutero",
                description=(
                    f"La secuencia de {pattern.pattern_id} sale del orden sobre "
                    "el trazado; falta el rutero oficial"
                ),
                severity=Severity.WARNING,
                evidence={"paradas": len(members)},
            )
        pattern_stops += result.pattern_stops
        result_patterns.append(pattern.model_copy(update={"attributes": attributes}))
    return _Sequenced(
        result_patterns, _official_codes(stops, codes, issues), pattern_stops
    )


# ---------------------------------------------------------------------------
# Sentidos y variantes (ADR-0037)
# ---------------------------------------------------------------------------


@dataclass
class _Directed:
    patterns: list[Pattern]
    shapes: list[Shape]
    pattern_stops: list[PatternStop]


def _same_stops(
    patterns: list[Pattern], pattern_stops: list[PatternStop], issues: _Issues
) -> None:
    """Señala las variantes de una ruta que no se distinguen por sus paradas."""
    sequences: dict[str, list[str]] = defaultdict(list)
    for pattern_stop in pattern_stops:
        sequences[pattern_stop.pattern_id].append(pattern_stop.stop_id)
    first: dict[tuple[str, tuple[str, ...]], Pattern] = {}
    for pattern in patterns:
        stop_ids = tuple(sequences.get(pattern.pattern_id, ()))
        if not stop_ids:
            continue
        key = (pattern.route_id, stop_ids)
        if key not in first:
            first[key] = pattern
            continue
        issues.add(
            source_id=pattern.source_id,
            entity_type="route_pattern",
            entity_id=pattern.pattern_id,
            issue_type="variante_igual",
            description=(
                f"{pattern.pattern_id} tiene las mismas paradas, en el mismo "
                f"orden, que {first[key].pattern_id}"
            ),
            severity=Severity.WARNING,
            evidence={"igual_a": first[key].pattern_id, "paradas": len(stop_ids)},
        )


def split_directions(
    sequenced: _Sequenced,
    shapes: list[Shape],
    ruteros: Sequence[Rutero],
    issues: _Issues,
) -> _Directed:
    """Divide cada variante en sus sentidos cuando su rutero da la terminal."""
    shape_by_id = {shape.shape_id: shape for shape in shapes}
    route_names = {
        entity_id(r.agency_id, "pattern", r.pattern_code): r.route_name for r in ruteros
    }
    locations = {stop.stop_id: stop.location for stop in sequenced.stops}
    by_pattern: dict[str, list[PatternStop]] = defaultdict(list)
    for pattern_stop in sequenced.pattern_stops:
        by_pattern[pattern_stop.pattern_id].append(pattern_stop)

    result = _Directed(patterns=[], shapes=list(shapes), pattern_stops=[])
    for variant in sequenced.patterns:
        pattern = variant.model_copy(
            update={"is_express": is_express(variant.variant_name)}
        )
        sequence = by_pattern.get(pattern.pattern_id, [])
        shape = shape_by_id.get(pattern.shape_id or "")
        directions = (
            split_at_terminal(
                pattern,
                shape,
                sequence,
                locations,
                route_names.get(pattern.pattern_id, ""),
            )
            if sequence and shape is not None
            else None
        )
        if directions is None:
            result.patterns.append(pattern)
            result.pattern_stops += sequence
            if sequence:
                reason = split_reason(pattern, shape)
                issues.add(
                    source_id=pattern.source_id,
                    entity_type="route_pattern",
                    entity_id=pattern.pattern_id,
                    issue_type="sentido_sin_dividir",
                    description=(
                        f"No se conoce el sentido de {pattern.pattern_id}: "
                        + {
                            "sin_terminal": "falta la parada terminal de su rutero",
                            "trazado_abierto": "su trazado no es un circuito",
                            "terminal_en_extremo": (
                                "la terminal es la primera o la última parada"
                            ),
                        }[reason]
                    ),
                    severity=Severity.WARNING,
                    evidence={"motivo": reason},
                )
            continue
        for direction in directions:
            result.patterns.append(direction.pattern)
            result.shapes.append(direction.shape)
            result.pattern_stops += direction.pattern_stops
    _same_stops(result.patterns, result.pattern_stops, issues)
    return result


# ---------------------------------------------------------------------------
# Ventanas de servicio (ADR-0038)
# ---------------------------------------------------------------------------


def service_windows(
    routes: Sequence[Route],
    patterns: Sequence[Pattern],
    ruteros: Sequence[Rutero],
    window_sources: Sequence[ServiceWindowSource],
    issues: _Issues,
) -> list[ServiceWindow]:
    """Ventanas de cada ruta, de su fuente de mayor calidad."""
    route_of = {pattern.pattern_id: pattern.route_id for pattern in patterns}
    routes_by_agency = _routes_by_agency(routes)

    candidates: list[ServiceWindow] = []
    try:
        for rutero in ruteros:
            route_id = route_of.get(
                entity_id(rutero.agency_id, "pattern", rutero.pattern_code)
            )
            if route_id is not None:
                candidates += rutero_windows(rutero, route_id)
        for source in window_sources:
            found, unknown = reference_windows(source, routes_by_agency)
            candidates += found
            for entry in unknown:
                issues.add(
                    source_id=source.source_id,
                    entity_type="data_source",
                    entity_id=source.source_id,
                    issue_type="ventana_sin_ruta",
                    description=(
                        f"La ventana es de la ruta {entry.route_code} de "
                        f"{entry.agency_id}, que no está en el dataset"
                    ),
                    severity=Severity.WARNING,
                    evidence={"agency_id": entry.agency_id, "route": entry.route_code},
                )
        chosen = best_windows(candidates)
    except ValueError as exc:
        raise ConfigurationError(f"Ventanas de servicio inválidas: {exc}") from exc

    by_route: dict[str, list[ServiceWindow]] = defaultdict(list)
    for item in chosen:
        by_route[item.route_id].append(item)
    for route in routes:
        windows = by_route.get(route.route_id)
        if not windows:
            issues.add(
                source_id=route.source_id,
                entity_type="route",
                entity_id=route.route_id,
                issue_type="sin_ventana_servicio",
                description=f"No hay horario de servicio para {route.route_id}",
                severity=Severity.WARNING,
                evidence={},
            )
        elif windows[0].quality == Quality.ESTIMATED:
            issues.add(
                source_id=windows[0].source_id,
                entity_type="route",
                entity_id=route.route_id,
                issue_type="ventana_supuesta",
                description=(
                    f"El horario de {route.route_id} es un supuesto del MVP; "
                    "falta la fuente oficial"
                ),
                severity=Severity.WARNING,
                evidence={"tipos_de_dia": sorted(w.day_type for w in windows)},
            )
    return chosen


def _routes_by_agency(routes: Sequence[Route]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = defaultdict(list)
    for route in routes:
        found[route.agency_id].append(route.official_code)
    return found


def headway_bands(
    routes: Sequence[Route],
    windows: Sequence[ServiceWindow],
    headway_sources: Sequence[HeadwaySource],
    issues: _Issues,
) -> list[HeadwayBand]:
    """Franjas de intervalo de cada ruta, de su fuente de mayor calidad."""
    window_of: dict[tuple[str, str], ServiceWindow] = {
        (w.route_id, w.day_type): w for w in windows
    }
    candidates: list[HeadwayBand] = []
    try:
        for source in headway_sources:
            found, unknown, unplaced = reference_headways(
                source, _routes_by_agency(routes), window_of
            )
            candidates += found
            for entry in unknown:
                issues.add(
                    source_id=source.source_id,
                    entity_type="data_source",
                    entity_id=source.source_id,
                    issue_type="frecuencia_sin_ruta",
                    description=(
                        f"El intervalo es de la ruta {entry.route_code} de "
                        f"{entry.agency_id}, que no está en el dataset"
                    ),
                    severity=Severity.WARNING,
                    evidence={"agency_id": entry.agency_id, "route": entry.route_code},
                )
            for route_id, entry in unplaced:
                issues.add(
                    source_id=source.source_id,
                    entity_type="route",
                    entity_id=route_id,
                    issue_type="frecuencia_sin_ventana",
                    description=(
                        f"El intervalo de {route_id} en {entry.day_type} no tiene "
                        "horas y la ruta no tiene ventana de servicio ese día"
                    ),
                    severity=Severity.WARNING,
                    evidence={"tipo_de_dia": entry.day_type},
                )
        chosen = best_bands(candidates)
    except ValueError as exc:
        raise ConfigurationError(f"Intervalos inválidos: {exc}") from exc

    by_route: dict[str, list[HeadwayBand]] = defaultdict(list)
    for band in chosen:
        by_route[band.route_id].append(band)
        if not within_window(band, window_of.get((band.route_id, band.day_type))):
            issues.add(
                source_id=band.source_id,
                entity_type="route",
                entity_id=band.route_id,
                issue_type="frecuencia_fuera_de_ventana",
                description=(
                    f"La franja de {band.route_id} en {band.day_type} no cae "
                    "dentro de su ventana de servicio"
                ),
                severity=Severity.WARNING,
                evidence={
                    "tipo_de_dia": band.day_type,
                    "inicio": band.start_seconds,
                    "fin": band.end_seconds,
                },
            )
    for route in routes:
        bands = by_route.get(route.route_id)
        if not bands:
            issues.add(
                source_id=route.source_id,
                entity_type="route",
                entity_id=route.route_id,
                issue_type="sin_frecuencia",
                description=f"No hay intervalo entre buses para {route.route_id}",
                severity=Severity.WARNING,
                evidence={},
            )
        elif bands[0].quality == Quality.ESTIMATED:
            issues.add(
                source_id=bands[0].source_id,
                entity_type="route",
                entity_id=route.route_id,
                issue_type="frecuencia_supuesta",
                description=(
                    f"El intervalo de {route.route_id} es un supuesto del MVP; "
                    "falta la fuente oficial"
                ),
                severity=Severity.WARNING,
                evidence={"tipos_de_dia": sorted({b.day_type for b in bands})},
            )
    return chosen


def fares(
    routes: Sequence[Route],
    fare_sources: Sequence[FareSource],
    issues: _Issues,
) -> tuple[list[FareProduct], list[FareRule]]:
    """Productos y reglas de tarifa de cada ruta, de su fuente de mayor calidad."""
    candidates = []
    try:
        for source in fare_sources:
            found, unknown = reference_fares(source, _routes_by_agency(routes))
            candidates += found
            for rule in unknown:
                issues.add(
                    source_id=source.source_id,
                    entity_type="data_source",
                    entity_id=source.source_id,
                    issue_type="tarifa_sin_ruta",
                    description=(
                        f"La tarifa {rule.product_code} es de la ruta "
                        f"{rule.route_code} de {rule.agency_id}, que no está en el "
                        "dataset"
                    ),
                    severity=Severity.WARNING,
                    evidence={"agency_id": rule.agency_id, "route": rule.route_code},
                )
        chosen = best_fares(candidates)
    except ValueError as exc:
        raise ConfigurationError(f"Tarifas inválidas: {exc}") from exc

    products: dict[str, FareProduct] = {}
    for fare in chosen:
        known = products.setdefault(fare.product.fare_product_id, fare.product)
        if known != fare.product:
            raise ConfigurationError(
                f"Tarifas inválidas: {fare.product.fare_product_id} está definido "
                f"en {known.source_id} y en {fare.product.source_id}"
            )
    general = {f.route_id: f for f in chosen if f.product.rider_category == GENERAL}
    for route in routes:
        general_fare = general.get(route.route_id)
        if general_fare is None:
            issues.add(
                source_id=route.source_id,
                entity_type="route",
                entity_id=route.route_id,
                issue_type="sin_tarifa",
                description=f"No hay tarifa general para {route.route_id}",
                severity=Severity.WARNING,
                evidence={},
            )
        elif general_fare.quality == Quality.ESTIMATED:
            issues.add(
                source_id=general_fare.product.source_id,
                entity_type="route",
                entity_id=route.route_id,
                issue_type="tarifa_supuesta",
                description=(
                    f"La tarifa de {route.route_id} es un supuesto del MVP; "
                    "falta la fuente oficial"
                ),
                severity=Severity.WARNING,
                evidence={"producto": general_fare.product.fare_product_id},
            )
    rules = [
        FareRule(fare_product_id=f.product.fare_product_id, route_id=f.route_id)
        for f in chosen
    ]
    return sorted(products.values(), key=lambda p: p.fare_product_id), rules


def routes_of_stops(
    stops: Sequence[Stop],
    patterns: Sequence[Pattern],
    pattern_stops: Sequence[PatternStop],
) -> dict[str, frozenset[str]]:
    """Rutas que atiende cada parada, por sus variantes y su secuencia."""
    route_of = {p.pattern_id: p.route_id for p in patterns}
    found: dict[str, set[str]] = defaultdict(set)
    for stop in stops:
        found[stop.stop_id].update(
            route_of[p] for p in stop.pattern_ids if p in route_of
        )
    for item in pattern_stops:
        if item.pattern_id in route_of:
            found[item.stop_id].add(route_of[item.pattern_id])
    return {stop_id: frozenset(routes) for stop_id, routes in found.items()}


def transfers(
    routes: Sequence[Route],
    stops: Sequence[Stop],
    routes_of: Mapping[str, frozenset[str]],
    transfer_sources: Sequence[TransferSource],
    issues: _Issues,
) -> list[Transfer]:
    """Transbordos a pie entre paradas, de la fuente de mayor calidad por par."""
    physical = [s for s in stops if s.location_type == 0]
    by_id = {s.stop_id: s for s in physical}
    candidates: list[Transfer] = []
    for source in transfer_sources:
        found, unknown = reference_transfers(source, by_id)
        candidates += found
        candidates += proximity_transfers(source, physical, routes_of)
        for entry in unknown:
            issues.add(
                source_id=source.source_id,
                entity_type="data_source",
                entity_id=source.source_id,
                issue_type="transbordo_sin_parada",
                description=(
                    f"El transbordo {entry.from_stop_id} → {entry.to_stop_id} usa "
                    "una parada física que no está en el dataset"
                ),
                severity=Severity.WARNING,
                evidence={"desde": entry.from_stop_id, "hasta": entry.to_stop_id},
            )
    try:
        chosen = best_transfers(candidates)
    except ValueError as exc:
        raise ConfigurationError(f"Transbordos inválidos: {exc}") from exc

    qualities: dict[str, set[Quality]] = defaultdict(set)
    for transfer in chosen:
        for stop_id in (transfer.from_stop_id, transfer.to_stop_id):
            for route_id in routes_of.get(stop_id, ()):
                qualities[route_id].add(transfer.quality)
    for route in routes:
        found_levels = qualities.get(route.route_id)
        if not found_levels:
            issues.add(
                source_id=route.source_id,
                entity_type="route",
                entity_id=route.route_id,
                issue_type="sin_transbordo",
                description=f"Ninguna parada de {route.route_id} tiene transbordos",
                severity=Severity.WARNING,
                evidence={},
            )
        elif found_levels == {Quality.ESTIMATED}:
            issues.add(
                source_id=route.source_id,
                entity_type="route",
                entity_id=route.route_id,
                issue_type="transbordo_estimado",
                description=(
                    f"Los transbordos de {route.route_id} son supuestos por "
                    "cercanía; falta una fuente oficial"
                ),
                severity=Severity.INFO,
                evidence={},
            )
    return chosen


def reference_source(source: ReferenceSource) -> DataSource:
    """Fila de `provenance.data_source` de un archivo de datos operativos."""
    document = source.source
    return DataSource(
        source_id=source.source_id,
        name=source.name,
        authority=source.authority,
        source_kind=source.source_kind,
        source_url=document.get("url"),
        attribution=source.authority,
        attribution_url=document.get("url"),
        fetched_at=f"{source.recorded_at}T00:00:00+00:00",
        # Un supuesto no tiene documento: su huella es la del propio archivo.
        sha256=document.get("document_sha256")
        or checksum(source.model_dump(mode="json")),
        metadata={
            "valid_from": source.valid_from,
            "valid_to": source.valid_to,
            **{k: document[k] for k in sorted(document) if k != "document_sha256"},
        },
    )


# ---------------------------------------------------------------------------
# Fuentes, registros y dataset
# ---------------------------------------------------------------------------


def data_source(source: Source, raw_provenance: Mapping[str, Any]) -> DataSource:
    """Fila de `provenance.data_source` con la vigencia del snapshot."""
    for required in ("source_kind", "agency"):
        if not source.get(required):
            raise ConfigurationError(
                f"La fuente {source['id']} no declara '{required}' en el catálogo"
            )
    if raw_provenance.get("sha256") is None or not raw_provenance.get("fetched_at"):
        raise SourceError(
            f"La procedencia cruda de {source['id']} no tiene sha256 ni fetched_at"
        )
    catalog = source.get("catalog_url") or source.get("url")
    metadata = {
        key: raw_provenance[key]
        for key in ("resolved_item_id", "record_count", "license_note")
        if raw_provenance.get(key) is not None
    }
    return DataSource(
        source_id=source["id"],
        name=source["name"],
        authority=source.get("authority"),
        source_kind=source["source_kind"],
        source_url=raw_provenance.get("resolved_layer_url") or catalog,
        attribution=source.get("authority"),
        attribution_url=catalog,
        fetched_at=raw_provenance["fetched_at"],
        sha256=raw_provenance["sha256"],
        metadata=metadata,
    )


def rutero_source(rutero: Rutero) -> DataSource:
    """Fila de `provenance.data_source` de un rutero oficial transcrito."""
    document = rutero.source
    validated_at = document.get("validation", {}).get("validated_at")
    if not (document.get("document_sha256") and validated_at):
        raise ConfigurationError(
            f"El rutero {rutero.source_id} no declara document_sha256 ni "
            "validation.validated_at"
        )
    return DataSource(
        source_id=rutero.source_id,
        name=f"Rutero oficial {rutero.pattern_code}: {rutero.route_name}",
        authority=document.get("authority"),
        source_kind="official_open_data",
        source_url=document.get("url"),
        attribution=document.get("authority"),
        attribution_url=document.get("url"),
        # Fecha en que la transcripción se validó contra el documento oficial.
        fetched_at=f"{validated_at}T00:00:00+00:00",
        sha256=document["document_sha256"],
        metadata={
            key: document[key]
            for key in ("version", "valid_from", "document", "validation")
            if key in document
        },
    )


def source_records(batch: StagingBatch) -> list[SourceRecord]:
    """Registros originales del lote, uno por identificador externo."""
    seen: dict[str, SourceRecord] = {}
    for record in batch.records:
        external_id = record.source.external_id
        if external_id not in seen:
            seen[external_id] = SourceRecord(
                source_id=batch.source_id,
                external_id=external_id,
                entity_type=record.entity_type,
                checksum=checksum(record.source.raw),
                raw_payload=record.source.raw,
            )
    return [seen[key] for key in sorted(seen, key=code_order)]


def build_dataset(
    snapshot_id: str,
    batches: Mapping[str, StagingBatch],
    sources: list[Source],
    agencies: list[Agency],
    raw_provenance: Mapping[str, Mapping[str, Any]],
    ruteros: Sequence[Rutero] = (),
    window_sources: Sequence[ServiceWindowSource] = (),
    headway_sources: Sequence[HeadwaySource] = (),
    fare_sources: Sequence[FareSource] = (),
    transfer_sources: Sequence[TransferSource] = (),
) -> CanonicalDataset:
    """Combina los lotes de un snapshot en la red canónica.

    `sources` son las fuentes del catálogo que llegan a la capa canónica;
    todas deben tener lote en `batches`, sin problemas de severidad `error`.
    `ruteros` son los ruteros oficiales transcritos que fijan la secuencia de
    su variante (ADR-0036). `window_sources` son los archivos de ventanas de
    servicio de `data/reference/service_windows/` (ADR-0038) y
    `headway_sources`, los de intervalos de `data/reference/frequencies/`
    (ADR-0039); `fare_sources`, los de tarifas de `data/reference/fares/`
    (ADR-0040), y `transfer_sources`, los de transbordos de
    `data/reference/transfers/` (ADR-0041).
    """
    known_agencies = {agency.agency_id for agency in agencies}
    by_id = {source["id"]: source for source in sources}
    for source in sources:
        batch = batches.get(source["id"])
        if batch is None:
            raise SourceError(f"Falta el lote de staging de {source['id']}")
        if batch.has_errors:
            raise SourceError(
                f"El lote de {source['id']} tiene problemas de severidad error "
                "y no puede pasar a la capa canónica (ADR-0033)"
            )
        if source.get("agency") not in known_agencies:
            raise ConfigurationError(
                f"La fuente {source['id']} usa una agencia desconocida: "
                f"{source.get('agency')!r}"
            )

    issues = _Issues()
    routes: list[Route] = []
    shapes: list[Shape] = []
    patterns_by_source: dict[str, list[Pattern]] = {}
    stops: list[Stop] = []
    route_sources = [
        s
        for s in sources
        if any(isinstance(r, StagedRoute) for r in batches[s["id"]].records)
    ]
    for source in route_sources:
        batch = batches[source["id"]]
        network = build_routes(batch, source["agency"])
        routes += network.routes
        shapes += network.shapes
        patterns_by_source[source["id"]] = network.patterns
        issues.from_staging(batch, network.entity_of)
    for source in sources:
        if source in route_sources:
            continue
        batch = batches[source["id"]]
        shapes_source = source.get("shapes_source")
        if shapes_source is not None and shapes_source not in by_id:
            raise ConfigurationError(
                f"La fuente {source['id']} necesita {shapes_source} en el dataset"
            )
        built, entity_of = build_stops(
            batch,
            source["agency"],
            patterns_by_source.get(shapes_source or "", []),
            group_stations=bool(source.get("group_stations")),
            issues=issues,
        )
        stops += built
        issues.from_staging(batch, entity_of)

    patterns = [p for ps in patterns_by_source.values() for p in ps]
    sequenced = sequence_patterns(patterns, shapes, stops, ruteros, issues)
    directed = split_directions(sequenced, shapes, ruteros, issues)
    windows = service_windows(routes, patterns, ruteros, window_sources, issues)
    bands = headway_bands(routes, windows, headway_sources, issues)
    fare_products, fare_rules = fares(routes, fare_sources, issues)
    walks = transfers(
        routes,
        sequenced.stops,
        routes_of_stops(
            sequenced.stops,
            [*patterns, *directed.patterns],
            directed.pattern_stops,
        ),
        transfer_sources,
        issues,
    )

    used_agencies = {source["agency"] for source in sources}
    return CanonicalDataset(
        snapshot_id=snapshot_id,
        data_sources=tuple(
            sorted(
                [
                    *(
                        data_source(source, raw_provenance.get(source["id"], {}))
                        for source in sources
                    ),
                    *(rutero_source(rutero) for rutero in ruteros),
                    *(reference_source(source) for source in window_sources),
                    *(reference_source(source) for source in headway_sources),
                    *(reference_source(source) for source in fare_sources),
                    *(reference_source(source) for source in transfer_sources),
                ],
                key=lambda s: s.source_id,
            )
        ),
        source_records=tuple(
            record
            for source in sorted(sources, key=lambda s: str(s["id"]))
            for record in source_records(batches[source["id"]])
        ),
        agencies=tuple(a for a in agencies if a.agency_id in used_agencies),
        routes=tuple(routes),
        shapes=tuple(directed.shapes),
        patterns=tuple(directed.patterns),
        stops=tuple(sequenced.stops),
        pattern_stops=tuple(directed.pattern_stops),
        service_windows=tuple(windows),
        headway_bands=tuple(bands),
        fare_products=tuple(fare_products),
        fare_rules=tuple(fare_rules),
        transfers=tuple(walks),
        issues=tuple(issues.items),
    )
