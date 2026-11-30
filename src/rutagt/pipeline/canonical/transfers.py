"""Transbordos a pie entre paradas (ADR-0041).

Un transbordo dice cuánto se camina de una parada a otra para cambiar de
ruta: un rango de tiempo (ADR-0024), la distancia y cómo se midió, la calidad
y la fuente. Hay dos orígenes:

1. **Transcritos** de una fuente, como la tabla «Cercanía con
   Transmetro/TuBus a minutos caminando» del rutero de la 801. Valen en ambos
   sentidos: la caminata es la misma.
2. **Supuesto por cercanía**: entre paradas a menos de `radius_m` en línea
   recta, cuando la parada de llegada ofrece una ruta que la de salida no
   tiene. El tiempo va de la línea recta a paso rápido hasta un rodeo a paso
   lento.

Para cada par de paradas gana la fuente de mayor calidad. La distancia es en
línea recta hasta tener la red peatonal (RGT-57).
"""

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from rutagt.pipeline.canonical.models import (
    Stop,
    Transfer,
    TransferEntry,
    TransferSource,
)
from rutagt.pipeline.canonical.service import QUALITY_ORDER
from rutagt.pipeline.normalizers.common import haversine_m

STRAIGHT_LINE: Final = "straight_line"


def _distance(a: Stop, b: Stop) -> float:
    return round(haversine_m(a.location, b.location), 2)


def reference_transfers(
    source: TransferSource, stops: Mapping[str, Stop]
) -> tuple[list[Transfer], list[TransferEntry]]:
    """Transbordos transcritos, en ambos sentidos, y los de paradas desconocidas.

    `stops` son las paradas físicas del dataset (`location_type` 0): un
    transbordo a una estación sin andén no se puede caminar.
    """
    found = []
    unknown = []
    for entry in source.transfers:
        origin = stops.get(entry.from_stop_id)
        target = stops.get(entry.to_stop_id)
        if origin is None or target is None:
            unknown.append(entry)
            continue
        for a, b in ((origin, target), (target, origin)):
            found.append(
                Transfer(
                    from_stop_id=a.stop_id,
                    to_stop_id=b.stop_id,
                    min_transfer_seconds=entry.min_minutes * 60,
                    max_transfer_seconds=entry.max_minutes * 60,
                    walking_distance_m=_distance(a, b),
                    distance_method=STRAIGHT_LINE,
                    quality=source.quality,
                    source_id=source.source_id,
                    notes=entry.label,
                )
            )
    return found, unknown


def proximity_transfers(
    source: TransferSource,
    stops: Sequence[Stop],
    routes_of: Mapping[str, frozenset[str]],
) -> list[Transfer]:
    """Transbordos supuestos entre paradas cercanas que agregan una ruta.

    `routes_of` da las rutas que atienden cada parada; una parada sin rutas
    no participa.
    """
    rule = source.proximity
    if rule is None:
        return []
    served = [s for s in stops if routes_of.get(s.stop_id)]
    # Un grado de latitud mide unos 111 km: descarta lejanos sin calcular.
    window = rule.radius_m / 111_000 * 2
    found = []
    for a in served:
        for b in served:
            if a.stop_id == b.stop_id or abs(a.location[1] - b.location[1]) > window:
                continue
            if not routes_of[b.stop_id] - routes_of[a.stop_id]:
                continue
            distance = _distance(a, b)
            if distance > rule.radius_m:
                continue
            found.append(
                Transfer(
                    from_stop_id=a.stop_id,
                    to_stop_id=b.stop_id,
                    min_transfer_seconds=math.floor(distance / rule.fast_speed_mps),
                    max_transfer_seconds=math.ceil(
                        distance * rule.detour_factor / rule.slow_speed_mps
                    ),
                    walking_distance_m=distance,
                    distance_method=STRAIGHT_LINE,
                    quality=source.quality,
                    source_id=source.source_id,
                    notes=None,
                )
            )
    return found


def best_transfers(candidates: Iterable[Transfer]) -> list[Transfer]:
    """Por par de paradas, el transbordo de la fuente de mayor calidad.

    Lanza `ValueError` si dos fuentes del mismo nivel dan el mismo par.
    """
    by_pair: dict[tuple[str, str], list[Transfer]] = defaultdict(list)
    for transfer in candidates:
        by_pair[transfer.from_stop_id, transfer.to_stop_id].append(transfer)
    chosen = []
    for pair, found in sorted(by_pair.items()):
        level = min((t.quality for t in found), key=QUALITY_ORDER.index)
        best = [t for t in found if t.quality == level]
        if len(best) > 1:
            raise ValueError(
                f"El transbordo {pair[0]} → {pair[1]} viene de varias fuentes: "
                f"{sorted(t.source_id for t in best)}"
            )
        chosen += best
    return chosen
