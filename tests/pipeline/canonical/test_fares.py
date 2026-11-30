"""Pruebas de las tarifas y medios de pago por ruta (ADR-0040)."""

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from rutagt.core.errors import ConfigurationError
from rutagt.pipeline.canonical import builder, fares
from rutagt.pipeline.canonical.models import (
    FareProduct,
    FareRule,
    FareSource,
    Quality,
    RecordRef,
    Route,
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


def product(
    code: str = "general",
    amount: str = "5.00",
    media: tuple[str, ...] = ("tarjeta_ciudadana", "tarjeta_bancaria"),
    category: str = "general",
    agency: str = "tubus",
) -> dict[str, Any]:
    return {
        "product_code": code,
        "agency_id": agency,
        "name": f"Pasaje {code}",
        "amount": amount,
        "payment_media": media,
        "rider_category": category,
    }


def rule(
    code: str = "general", route_code: str = "*", agency: str = "tubus"
) -> dict[str, Any]:
    return {"agency_id": agency, "product_code": code, "route_code": route_code}


def fares_file(
    products: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    kind: str = "project_assumption",
    source_id: str = "supuesto",
) -> FareSource:
    return FareSource.model_validate(
        {
            "schema_version": 1,
            "source_id": source_id,
            "name": "Tarifas",
            "source_kind": kind,
            "source": {},
            "recorded_at": "2026-11-30",
            "valid_from": "2026-11-30",
            "products": tuple(products),
            "rules": tuple(rules),
        },
        strict=False,
    )


@pytest.mark.parametrize(
    ("products", "rules", "message"),
    [
        ([product(amount="5")], [rule()], "pattern"),
        ([product(media=())], [rule()], "at least 1"),
        ([product(media=("efectivo", "efectivo"))], [rule()], "repetirse"),
        ([product(media=("cheque",))], [rule()], "efectivo"),
        ([product(), product()], [rule()], "productos repetidos"),
        ([product()], [rule("otro")], "inexistentes"),
        ([product()], [rule(), rule()], "reglas repetidas"),
    ],
)
def test_fare_files_are_consistent(
    products: list[dict[str, Any]], rules: list[dict[str, Any]], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        fares_file(products, rules)


def test_reference_fares_expand_the_wildcard_per_rider_category() -> None:
    source = fares_file(
        [
            product(),
            product("expreso", "7.00"),
            product("mayor", "0.00", ("tarjeta_ciudadana",), "adulto_mayor"),
        ],
        [rule(), rule("expreso", "802"), rule("mayor"), rule("general", "999")],
    )

    found, unknown = fares.reference_fares(source, {"tubus": ["801", "802"]})

    assert sorted(
        (f.route_id, f.product.fare_product_id, f.product.amount) for f in found
    ) == [
        ("tubus:route:801", "tubus:fare:general", "5.00"),
        ("tubus:route:801", "tubus:fare:mayor", "0.00"),
        # La regla propia del expreso solo lo saca del comodín general.
        ("tubus:route:802", "tubus:fare:expreso", "7.00"),
        ("tubus:route:802", "tubus:fare:mayor", "0.00"),
    ]
    assert {f.quality for f in found} == {Quality.ESTIMATED}
    assert [(r.route_code, r.product_code) for r in unknown] == [("999", "general")]


def test_best_fares_prefer_quality_and_reject_ambiguous_media() -> None:
    assumed, _ = fares.reference_fares(
        fares_file([product()], [rule()]), {"tubus": ["801"]}
    )
    official, _ = fares.reference_fares(
        fares_file(
            [product("oficial", "4.00")],
            [rule("oficial")],
            kind="official_request",
            source_id="oficial",
        ),
        {"tubus": ["801"]},
    )

    chosen = fares.best_fares([*assumed, *official])

    assert [(f.product.fare_product_id, f.quality) for f in chosen] == [
        ("tubus:fare:oficial", Quality.OFFICIAL)
    ]
    twice, _ = fares.reference_fares(
        fares_file(
            [product(), product("otra", media=("tarjeta_bancaria",))],
            [rule("general", "801"), rule("otra", "801")],
        ),
        {"tubus": ["801"]},
    )
    with pytest.raises(ValueError, match="dos tarifas general con tarjeta_bancaria"):
        fares.best_fares(twice)


def fare_product(
    code: str,
    amount: str,
    media: tuple[str, ...],
    quality: Quality = Quality.OFFICIAL,
    category: str = "general",
    agency: str = "tubus",
) -> FareProduct:
    return FareProduct.model_validate(
        {
            "fare_product_id": f"{agency}:fare:{code}",
            "agency_id": agency,
            "name": code,
            "amount": amount,
            "currency": "GTQ",
            "payment_media": media,
            "rider_category": category,
            "valid_from": "2026-11-30",
            "valid_to": None,
            "quality": quality,
            "source_id": "fuente",
        },
        strict=False,
    )


def test_quote_sums_one_fare_per_boarding_by_common_medium() -> None:
    products = [
        fare_product(
            "general",
            "1.00",
            ("tarjeta_ciudadana", "tarjeta_bancaria"),
            Quality.ESTIMATED,
            agency="transmetro",
        ),
        fare_product("general", "5.00", ("tarjeta_ciudadana",)),
        fare_product("efectivo", "6.00", ("efectivo",)),
        fare_product("mayor", "0.00", ("tarjeta_ciudadana",), category="adulto_mayor"),
    ]
    rules = [
        FareRule(
            fare_product_id="transmetro:fare:general", route_id="transmetro:route:12"
        ),
        FareRule(fare_product_id="tubus:fare:general", route_id="tubus:route:801"),
        FareRule(fare_product_id="tubus:fare:efectivo", route_id="tubus:route:801"),
        FareRule(fare_product_id="tubus:fare:mayor", route_id="tubus:route:801"),
    ]

    trip = fares.quote(["transmetro:route:12", "tubus:route:801"], products, rules)

    # Solo la Tarjeta Ciudadana sirve en los dos abordajes.
    assert [(q.payment_medium, q.total, q.quality) for q in trip] == [
        ("tarjeta_ciudadana", Decimal("6.00"), Quality.ESTIMATED)
    ]
    assert [
        (q.payment_medium, q.total)
        for q in fares.quote(["tubus:route:801"], products, rules)
    ] == [("tarjeta_ciudadana", Decimal("5.00")), ("efectivo", Decimal("6.00"))]
    assert fares.quote(["tubus:route:801"], products, rules, "adulto_mayor")[
        0
    ].total == Decimal("0.00")
    assert fares.quote(["tubus:route:999"], products, rules) == []
    assert fares.quote([], products, rules) == []


# ---------------------------------------------------------------------------
# Integración con el constructor
# ---------------------------------------------------------------------------


def build_fares(
    *sources: FareSource,
) -> tuple[list[FareProduct], list[FareRule], dict[str, list[Any]]]:
    issues = builder._Issues()
    products, rules = builder.fares([route("801"), route("802")], sources, issues)
    found: dict[str, list[Any]] = {}
    for issue in issues.items:
        found.setdefault(issue.issue_type, []).append(issue)
    return products, rules, found


def test_builder_marks_assumed_and_missing_fares() -> None:
    products, rules, issues = build_fares(
        fares_file([product()], [rule("general", "801"), rule("general", "999")])
    )

    assert [p.fare_product_id for p in products] == ["tubus:fare:general"]
    assert [r.route_id for r in rules] == ["tubus:route:801"]
    assert [i.entity_id for i in issues["tarifa_supuesta"]] == ["tubus:route:801"]
    assert [i.entity_id for i in issues["sin_tarifa"]] == ["tubus:route:802"]
    assert issues["tarifa_sin_ruta"][0].evidence["route"] == "999"


def test_builder_rejects_ambiguous_or_clashing_fares() -> None:
    ambiguous = fares_file(
        [product(), product("otra", media=("tarjeta_ciudadana",))],
        [rule("general", "801"), rule("otra", "801")],
    )
    with pytest.raises(ConfigurationError, match="Tarifas inválidas"):
        build_fares(ambiguous)

    # El mismo identificador con montos distintos en dos fuentes oficiales.
    first = fares_file([product()], [rule("general", "801")], "official_request", "a")
    second = fares_file(
        [product(amount="6.00")], [rule("general", "802")], "official_request", "b"
    )
    with pytest.raises(ConfigurationError, match="está definido en a y en b"):
        build_fares(first, second)
