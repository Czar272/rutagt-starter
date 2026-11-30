"""Tarifas y medios de pago por ruta (ADR-0040).

Un producto tarifario dice cuánto cuesta abordar y con qué medios se paga, para
una categoría de pasajero, con su vigencia, calidad y fuente. Las reglas lo
ligan con las rutas en las que vale.

Como las ventanas y los intervalos (ADR-0038, ADR-0039), cada ruta toma, por
categoría de pasajero, los productos de su fuente de mayor calidad: un archivo
oficial desplaza al supuesto del MVP sin borrarlo.

El costo de un itinerario suma una tarifa por abordaje. Los transbordos
integrados (sin pago nuevo) se modelan aparte (RGT-48).
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from rutagt.pipeline.canonical.models import (
    FareProduct,
    FareProductEntry,
    FareRule,
    FareRuleEntry,
    FareSource,
    PaymentMedium,
    Quality,
    RiderCategory,
)
from rutagt.pipeline.canonical.service import QUALITY_ORDER, expand_routes

GENERAL: RiderCategory = "general"
"""Categoría que toda ruta debe tener para calcular el costo de un viaje."""


@dataclass(frozen=True)
class RouteFare:
    """Producto que se cobra al abordar una ruta, antes de elegir la fuente."""

    route_id: str
    product: FareProduct

    @property
    def quality(self) -> Quality:
        return self.product.quality


@dataclass(frozen=True)
class FareQuote:
    """Costo de un itinerario con un medio de pago."""

    payment_medium: PaymentMedium
    total: Decimal
    currency: str
    quality: Quality
    """La peor calidad entre las tarifas usadas."""


def fare_product_id(agency_id: str, product_code: str) -> str:
    return f"{agency_id}:fare:{product_code}"


def _product(source: FareSource, entry: FareProductEntry) -> FareProduct:
    return FareProduct(
        fare_product_id=fare_product_id(entry.agency_id, entry.product_code),
        agency_id=entry.agency_id,
        name=entry.name,
        amount=entry.amount,
        currency=entry.currency,
        payment_media=entry.payment_media,
        rider_category=entry.rider_category,
        valid_from=source.valid_from,
        valid_to=source.valid_to,
        quality=source.quality,
        source_id=source.source_id,
    )


def reference_fares(
    source: FareSource, routes_by_agency: Mapping[str, Sequence[str]]
) -> tuple[list[RouteFare], list[FareRuleEntry]]:
    """Productos de un archivo por ruta, y las reglas de rutas desconocidas.

    El comodín «*» se expande por categoría de pasajero: una regla propia de
    una ruta solo la excluye del comodín en su misma categoría.
    """
    products = {
        (p.agency_id, p.product_code): _product(source, p) for p in source.products
    }
    by_category: dict[str, list[FareRuleEntry]] = defaultdict(list)
    for rule in source.rules:
        product = products[rule.agency_id, rule.product_code]
        by_category[product.rider_category].append(rule)
    fares = []
    unknown = []
    for category in sorted(by_category):
        expanded, missing = expand_routes(by_category[category], routes_by_agency)
        fares += [
            RouteFare(route_id, products[rule.agency_id, rule.product_code])
            for rule, route_id in expanded
        ]
        unknown += missing
    return fares, unknown


def best_fares(candidates: Sequence[RouteFare]) -> list[RouteFare]:
    """Por ruta y categoría, los productos de la fuente de mayor calidad.

    Lanza `ValueError` si, en ese nivel, dos productos aceptan el mismo medio
    de pago: el precio sería ambiguo.
    """
    groups: dict[tuple[str, str], list[RouteFare]] = defaultdict(list)
    for fare in candidates:
        groups[fare.route_id, fare.product.rider_category].append(fare)
    chosen = []
    for (route_id, category), found in sorted(groups.items()):
        level = min((f.quality for f in found), key=QUALITY_ORDER.index)
        best = sorted(
            (f for f in found if f.quality == level),
            key=lambda f: f.product.fare_product_id,
        )
        seen: dict[str, str] = {}
        for fare in best:
            for medium in fare.product.payment_media:
                if medium in seen:
                    raise ValueError(
                        f"{route_id} tiene dos tarifas {category} con {medium}: "
                        f"{seen[medium]} y {fare.product.fare_product_id}"
                    )
                seen[medium] = fare.product.fare_product_id
        chosen += best
    return chosen


def quote(
    route_ids: Sequence[str],
    products: Sequence[FareProduct],
    rules: Sequence[FareRule],
    rider_category: RiderCategory = GENERAL,
) -> list[FareQuote]:
    """Costo de abordar las rutas en orden, por cada medio que aceptan todas.

    Devuelve una cotización por medio de pago aceptado en todos los
    abordajes, ordenadas de menor a mayor costo. Sin tarifa para alguna ruta,
    o sin un medio común, la lista queda vacía.
    """
    by_id = {p.fare_product_id: p for p in products}
    by_route: dict[str, list[FareProduct]] = defaultdict(list)
    for rule in rules:
        product = by_id[rule.fare_product_id]
        if product.rider_category == rider_category:
            by_route[rule.route_id].append(product)
    if not route_ids or any(not by_route[r] for r in route_ids):
        return []

    quotes = []
    first = by_route[route_ids[0]][0]
    media = {m for p in by_route[route_ids[0]] for m in p.payment_media}
    for medium in sorted(media):
        legs = [
            next((p for p in by_route[r] if medium in p.payment_media), None)
            for r in route_ids
        ]
        used = [p for p in legs if p is not None]
        if len(used) != len(legs):
            continue
        quotes.append(
            FareQuote(
                payment_medium=medium,
                total=sum((Decimal(p.amount) for p in used), Decimal("0.00")),
                currency=first.currency,
                quality=max((p.quality for p in used), key=QUALITY_ORDER.index),
            )
        )
    return sorted(quotes, key=lambda q: (q.total, q.payment_medium))
