"""Modelos de la capa normalizada: entidades canónicas listas para cargar (ADR-0035).

Cada entidad tiene su identificador canónico `<agencia>:<tipo>:<código>`
(ADR-0029) y la lista de registros de origen que la produjeron (`records`),
con la que el cargador llena `provenance.entity_source_record`. Los nombres de
los campos siguen las columnas del esquema canónico.
"""

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rutagt.core.snapshots import SNAPSHOT_ID_PATTERN

Longitude = Annotated[float, Field(ge=-180, le=180)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Position = tuple[Longitude, Latitude]
SourceId = Annotated[str, Field(pattern=r"^[a-z0-9]+(_[a-z0-9]+)*$")]
AgencyId = Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
NonEmpty = Annotated[str, Field(min_length=1)]
IsoDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
ServiceTime = Annotated[str, Field(pattern=r"^[0-4]\d:[0-5]\d$")]
"""Hora «HH:MM» desde la medianoche del día de servicio; puede pasar de 24:00."""
DayType = Literal[
    "monday_friday",
    "monday_saturday",
    "saturday",
    "sunday",
    "sunday_holidays",
    "holidays",
    "daily",
]
"""Tipos de día de las ventanas de servicio (ADR-0038)."""

ENTITY_ID = r"^[a-z0-9]+(-[a-z0-9]+)*:{kind}:[A-Za-z0-9][A-Za-z0-9._-]*$"
"""Mismo formato que `public.rutagt_is_entity_id` en la base."""


RouteId = Annotated[str, Field(pattern=ENTITY_ID.format(kind="route"))]
PatternId = Annotated[str, Field(pattern=ENTITY_ID.format(kind="pattern"))]
ShapeId = Annotated[str, Field(pattern=ENTITY_ID.format(kind="shape"))]
StopId = Annotated[str, Field(pattern=ENTITY_ID.format(kind="stop"))]
FareId = Annotated[str, Field(pattern=ENTITY_ID.format(kind="fare"))]


class CanonicalModel(BaseModel):
    """Base estricta e inmutable, igual que la capa staging."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Quality(StrEnum):
    """Niveles de `transit.observation_quality` que asigna el constructor."""

    OFFICIAL = "official"
    PROBABLE = "probable"
    ESTIMATED = "estimated"


class RecordRef(CanonicalModel):
    """Registro de origen de una entidad: fuente e identificador externo."""

    source_id: SourceId
    external_id: NonEmpty


class SourceRecord(CanonicalModel):
    """Registro original (`provenance.source_record`)."""

    source_id: SourceId
    external_id: NonEmpty
    entity_type: NonEmpty
    checksum: Sha256
    raw_payload: dict[str, Any]


class DataSource(CanonicalModel):
    """Fuente con la vigencia del snapshot cargado (`provenance.data_source`)."""

    source_id: SourceId
    name: NonEmpty
    authority: str | None
    source_kind: NonEmpty
    source_url: str | None
    attribution: str | None
    attribution_url: str | None
    fetched_at: NonEmpty
    sha256: Sha256
    metadata: dict[str, Any]


class Agency(CanonicalModel):
    """Agencia (`transit.agency`), declarada en `config/agencies.json`."""

    agency_id: AgencyId
    agency_name: NonEmpty
    public_brand: str | None = None
    regulator_name: str | None = None
    agency_url: str | None = None
    agency_timezone: NonEmpty = "America/Guatemala"
    agency_lang: NonEmpty = "es"
    municipality: str | None = None


class Route(CanonicalModel):
    """Línea o ruta comercial (`transit.route`)."""

    route_id: RouteId
    agency_id: AgencyId
    official_code: NonEmpty
    route_short_name: NonEmpty
    route_long_name: str | None
    route_type: int
    source_id: SourceId
    source_record: RecordRef
    records: tuple[RecordRef, ...]


class Shape(CanonicalModel):
    """Trazado continuo, compartido por las variantes iguales (`transit.shape`)."""

    shape_id: ShapeId
    coordinates: Annotated[tuple[Position, ...], Field(min_length=2)]
    distance_m: Annotated[float, Field(ge=0)]
    quality: Quality
    source_id: SourceId
    source_record: RecordRef
    records: tuple[RecordRef, ...]


class Pattern(CanonicalModel):
    """Variante de una ruta en un sentido, con su trazado (`transit.route_pattern`).

    `direction_id` queda vacío mientras no se conoce el sentido (ADR-0037).
    `attributes` guarda lo que no tiene columna propia: si el trazado es un
    circuito, cuál es su parada terminal según el rutero (ADR-0036) y, en un
    sentido, la variante completa de la que sale (`variant_pattern_id`).
    """

    pattern_id: PatternId
    route_id: RouteId
    shape_id: ShapeId | None
    variant_name: str | None
    direction_id: Literal[0, 1] | None = None
    headsign: str | None = None
    is_express: bool = False
    source_id: SourceId
    records: tuple[RecordRef, ...]
    attributes: dict[str, Any] = Field(default_factory=dict)


class PatternStop(CanonicalModel):
    """Parada en la secuencia de una variante (`transit.pattern_stop`)."""

    pattern_id: PatternId
    stop_id: StopId
    stop_sequence: Annotated[int, Field(gt=0)]
    shape_dist_traveled_m: Annotated[float, Field(ge=0)] | None
    sequence_quality: Quality


class Stop(CanonicalModel):
    """Parada, andén (`location_type` 0) o estación (1) (`transit.stop`).

    `pattern_ids` guarda las variantes que la sirven según la fuente; no tiene
    columna propia: es el insumo de la reconciliación de secuencias (RGT-43).
    """

    stop_id: StopId
    stop_name: NonEmpty
    stop_code: str | None = None
    location_type: Annotated[int, Field(ge=0, le=1)]
    location: Position
    location_quality: Quality
    address: str | None
    zone: str | None
    parent_station_id: StopId | None
    platform_code: str | None
    direction_hint: str | None
    pattern_ids: tuple[NonEmpty, ...]
    source_id: SourceId
    source_record: RecordRef | None
    records: tuple[RecordRef, ...]


class DataIssue(CanonicalModel):
    """Problema con evidencia (`provenance.data_issue`).

    `issue_key` lo identifica entre cargas para no duplicarlo (ADR-0035).
    """

    issue_key: Sha256
    entity_type: NonEmpty
    entity_id: NonEmpty
    issue_type: NonEmpty
    description: NonEmpty
    source_id: SourceId
    evidence: dict[str, Any]


class RuteroStop(CanonicalModel):
    """Parada de un rutero oficial transcrito."""

    sequence: Annotated[int, Field(gt=0)]
    stop_code: NonEmpty
    address: NonEmpty
    zone: int | None = None
    layer_external_id: str | None = None
    """Registro de la capa que la revisión manual asignó a esta parada."""


class ExcludedRecord(CanonicalModel):
    """Registro de la capa que la revisión manual dejó fuera del rutero."""

    external_id: NonEmpty
    reason: NonEmpty


class Rutero(CanonicalModel):
    """Rutero oficial de una variante, transcrito en `data/reference/ruteros/`."""

    schema_version: Literal[1]
    source_id: SourceId
    agency_id: AgencyId
    pattern_code: NonEmpty
    route_name: NonEmpty
    terminal_stop_code: str | None = None
    source: dict[str, Any]
    service_hours: dict[str, Any] = Field(default_factory=dict)
    review: dict[str, Any] | None = None
    """Revisión manual de la correspondencia con la capa, si la hubo."""
    stops: Annotated[tuple[RuteroStop, ...], Field(min_length=2)]
    excluded_layer_records: tuple[ExcludedRecord, ...] = ()


class ServiceWindowEntry(CanonicalModel):
    """Ventana transcrita: inicio y fin de operación de una ruta en un tipo de día.

    `route_code` «*» aplica a todas las rutas de la agencia que no tienen una
    ventana propia en el mismo archivo.
    """

    agency_id: AgencyId
    route_code: NonEmpty
    day_type: DayType
    start: ServiceTime
    end: ServiceTime


class ReferenceSource(CanonicalModel):
    """Cabecera de un archivo de datos operativos transcritos o supuestos.

    `source_kind` `project_assumption` declara un supuesto del proyecto (el
    horario o la frecuencia del MVP); su calidad es `estimated` y nunca
    `official` (ADR-0038).
    """

    schema_version: Literal[1]
    source_id: SourceId
    name: NonEmpty
    source_kind: Literal[
        "official_open_data",
        "official_request",
        "operator_partnership",
        "project_assumption",
    ]
    authority: str | None = None
    source: dict[str, Any]
    """Documento, URL y validación; `document_sha256` si hay un archivo oficial."""
    recorded_at: IsoDate
    """Fecha en que se transcribió o se declaró el supuesto."""
    valid_from: IsoDate
    valid_to: IsoDate | None = None

    @property
    def quality(self) -> Quality:
        """`estimated` para un supuesto; `official` para lo transcrito de la fuente."""
        if self.source_kind == "project_assumption":
            return Quality.ESTIMATED
        return Quality.OFFICIAL


class ServiceWindowSource(ReferenceSource):
    """Archivo de `data/reference/service_windows/`: horarios de una fuente."""

    windows: Annotated[tuple[ServiceWindowEntry, ...], Field(min_length=1)]


class HeadwayEntry(CanonicalModel):
    """Intervalo transcrito: cada cuánto pasa una ruta en una franja (ADR-0039).

    Sin `start` ni `end`, la franja es toda la ventana de servicio de la ruta
    en ese tipo de día. `route_code` «*» funciona como en las ventanas.
    """

    agency_id: AgencyId
    route_code: NonEmpty
    day_type: DayType
    start: ServiceTime | None = None
    end: ServiceTime | None = None
    min_minutes: Annotated[int, Field(gt=0)]
    max_minutes: Annotated[int, Field(gt=0)]

    @model_validator(mode="after")
    def _consistent(self) -> "HeadwayEntry":
        if (self.start is None) != (self.end is None):
            raise ValueError("La franja necesita inicio y fin, o ninguno de los dos")
        if self.max_minutes < self.min_minutes:
            raise ValueError("El intervalo máximo no puede ser menor que el mínimo")
        return self


class HeadwaySource(ReferenceSource):
    """Archivo de `data/reference/frequencies/`: intervalos de una fuente."""

    headways: Annotated[tuple[HeadwayEntry, ...], Field(min_length=1)]


PaymentMedium = Literal["efectivo", "tarjeta_ciudadana", "tarjeta_bancaria"]
"""Medios de pago de `transit.fare_product.payment_media` (ADR-0040)."""
RiderCategory = Literal["general", "adulto_mayor", "estudiante", "nino", "discapacidad"]
"""Categorías de pasajero de `transit.fare_product.rider_category`."""
Amount = Annotated[str, Field(pattern=r"^\d{1,8}\.\d{2}$")]
"""Monto con dos decimales («5.00»); como texto, para no perder precisión."""


class FareProductEntry(CanonicalModel):
    """Producto tarifario transcrito: cuánto cuesta un viaje y cómo se paga."""

    product_code: AgencyId
    agency_id: AgencyId
    name: NonEmpty
    amount: Amount
    currency: Literal["GTQ"] = "GTQ"
    payment_media: Annotated[tuple[PaymentMedium, ...], Field(min_length=1)]
    rider_category: RiderCategory = "general"

    @model_validator(mode="after")
    def _distinct_media(self) -> "FareProductEntry":
        if len(set(self.payment_media)) != len(self.payment_media):
            raise ValueError("Los medios de pago no pueden repetirse")
        return self


class FareRuleEntry(CanonicalModel):
    """Rutas en las que vale un producto; «*» cubre las rutas de su agencia.

    Como en las ventanas, «*» aplica a las rutas sin regla propia en el archivo
    para la misma categoría de pasajero.
    """

    agency_id: AgencyId
    product_code: AgencyId
    route_code: NonEmpty


class FareSource(ReferenceSource):
    """Archivo de `data/reference/fares/`: tarifas de una fuente (ADR-0040)."""

    products: Annotated[tuple[FareProductEntry, ...], Field(min_length=1)]
    rules: Annotated[tuple[FareRuleEntry, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _known_products(self) -> "FareSource":
        codes = [(p.agency_id, p.product_code) for p in self.products]
        if len(codes) != len(set(codes)):
            raise ValueError("Hay productos repetidos en el archivo")
        used = [(r.agency_id, r.product_code) for r in self.rules]
        missing = sorted(set(used) - set(codes))
        if missing:
            raise ValueError(f"Reglas con productos inexistentes: {missing}")
        keys = {(*key, r.route_code) for key, r in zip(used, self.rules, strict=True)}
        if len(keys) != len(self.rules):
            raise ValueError("Hay reglas repetidas en el archivo")
        return self


class TransferEntry(CanonicalModel):
    """Transbordo a pie transcrito entre dos paradas canónicas (ADR-0041).

    El tiempo es un rango en minutos: «± 5 a 7 min» da 5 y 7, y «± 4 min»
    da 4 y 4. `label` conserva el texto de la fuente.
    """

    from_stop_id: StopId
    to_stop_id: StopId
    min_minutes: Annotated[int, Field(ge=0)]
    max_minutes: Annotated[int, Field(ge=0)]
    label: NonEmpty

    @model_validator(mode="after")
    def _consistent(self) -> "TransferEntry":
        if self.from_stop_id == self.to_stop_id:
            raise ValueError("Un transbordo une dos paradas distintas")
        if self.max_minutes < self.min_minutes:
            raise ValueError("El tiempo máximo no puede ser menor que el mínimo")
        return self


class ProximityRule(CanonicalModel):
    """Supuesto: transbordo a pie entre paradas cercanas en línea recta.

    El tiempo va de la distancia a `fast_speed_mps` hasta la distancia por
    `detour_factor` a `slow_speed_mps`.
    """

    radius_m: Annotated[float, Field(gt=0)]
    fast_speed_mps: Annotated[float, Field(gt=0)]
    slow_speed_mps: Annotated[float, Field(gt=0)]
    detour_factor: Annotated[float, Field(ge=1)]

    @model_validator(mode="after")
    def _consistent(self) -> "ProximityRule":
        if self.slow_speed_mps > self.fast_speed_mps:
            raise ValueError("La velocidad lenta no puede superar a la rápida")
        return self


class TransferSource(ReferenceSource):
    """Archivo de `data/reference/transfers/`: transbordos de una fuente.

    Trae transbordos explícitos (`transfers`), una regla de cercanía
    (`proximity`) o ambos.
    """

    transfers: tuple[TransferEntry, ...] = ()
    proximity: ProximityRule | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> "TransferSource":
        if not self.transfers and self.proximity is None:
            raise ValueError("El archivo necesita transfers o proximity")
        pairs = {(t.from_stop_id, t.to_stop_id) for t in self.transfers}
        if len(pairs) != len(self.transfers):
            raise ValueError("Hay transbordos repetidos en el archivo")
        return self


class ServiceWindow(CanonicalModel):
    """Inicio y fin de operación de una ruta en un día (`transit.service_window`)."""

    route_id: RouteId
    day_type: DayType
    monday: bool
    tuesday: bool
    wednesday: bool
    thursday: bool
    friday: bool
    saturday: bool
    sunday: bool
    holidays: bool
    start_seconds: Annotated[int, Field(ge=0)]
    end_seconds: int
    valid_from: IsoDate
    valid_to: IsoDate | None
    quality: Quality
    source_id: SourceId

    @model_validator(mode="after")
    def _ends_after_start(self) -> "ServiceWindow":
        if self.end_seconds <= self.start_seconds:
            raise ValueError("La ventana debe terminar después de empezar")
        return self


class HeadwayBand(CanonicalModel):
    """Intervalo entre buses de una ruta en una franja (`transit.headway_band`).

    Es un rango (`min`–`max`), nunca un horario de salidas (ADR-0024, ADR-0039).
    """

    route_id: RouteId
    day_type: DayType
    start_seconds: Annotated[int, Field(ge=0)]
    end_seconds: int
    min_headway_seconds: Annotated[int, Field(gt=0)]
    max_headway_seconds: int
    valid_from: IsoDate
    valid_to: IsoDate | None
    quality: Quality
    source_id: SourceId

    @model_validator(mode="after")
    def _consistent(self) -> "HeadwayBand":
        if self.end_seconds <= self.start_seconds:
            raise ValueError("La franja debe terminar después de empezar")
        if self.max_headway_seconds < self.min_headway_seconds:
            raise ValueError("El intervalo máximo no puede ser menor que el mínimo")
        return self


class FareProduct(CanonicalModel):
    """Producto tarifario con su fuente y calidad (`transit.fare_product`)."""

    fare_product_id: FareId
    agency_id: AgencyId
    name: NonEmpty
    amount: Amount
    currency: Literal["GTQ"]
    payment_media: Annotated[tuple[PaymentMedium, ...], Field(min_length=1)]
    rider_category: RiderCategory
    valid_from: IsoDate
    valid_to: IsoDate | None
    quality: Quality
    source_id: SourceId


class FareRule(CanonicalModel):
    """Producto que se cobra al abordar una ruta (`transit.fare_rule`)."""

    fare_product_id: FareId
    route_id: RouteId


class Transfer(CanonicalModel):
    """Transbordo a pie de una parada a otra (`transit.transfer`).

    El tiempo es un rango (ADR-0024); la distancia es en línea recta hasta
    tener la red peatonal (`distance_method`).
    """

    from_stop_id: StopId
    to_stop_id: StopId
    min_transfer_seconds: Annotated[int, Field(ge=0)]
    max_transfer_seconds: int
    walking_distance_m: Annotated[float, Field(ge=0)]
    distance_method: Literal["straight_line", "network"]
    quality: Quality
    source_id: SourceId
    notes: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "Transfer":
        if self.max_transfer_seconds < self.min_transfer_seconds:
            raise ValueError("El tiempo máximo no puede ser menor que el mínimo")
        return self


class CanonicalDataset(CanonicalModel):
    """Red canónica de un snapshot: lo que el cargador escribe en PostGIS."""

    snapshot_id: Annotated[str, Field(pattern=SNAPSHOT_ID_PATTERN.pattern)]
    data_sources: tuple[DataSource, ...]
    source_records: tuple[SourceRecord, ...]
    agencies: tuple[Agency, ...]
    routes: tuple[Route, ...]
    shapes: tuple[Shape, ...]
    patterns: tuple[Pattern, ...]
    stops: tuple[Stop, ...]
    pattern_stops: tuple[PatternStop, ...] = ()
    service_windows: tuple[ServiceWindow, ...] = ()
    headway_bands: tuple[HeadwayBand, ...] = ()
    fare_products: tuple[FareProduct, ...] = ()
    fare_rules: tuple[FareRule, ...] = ()
    transfers: tuple[Transfer, ...] = ()
    issues: tuple[DataIssue, ...]

    @property
    def source_ids(self) -> list[str]:
        """Fuentes que aporta el dataset, para retirar lo que ya no publican."""
        return [source.source_id for source in self.data_sources]
