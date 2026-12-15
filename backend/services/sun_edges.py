"""Gün doğumu / batımı saatlerinde saatlik GHI düzeltmesi (Visual Crossing).

Visual Crossing'in saatlik solarradiation değeri öğle saatlerinde önceki saatin ortalaması gibi
davranıyor (13.12.2026 açık günde açık gök değerine %2–5 yakın), ama sınır saatlerinde değil:
- gün batımı saati (ör. 16:00–17:00, güneş 16:31'de batıyor) hep 0 geliyor,
- gün doğumu saati (07:00–08:00, güneş yalnızca son ~10 dakikada var) açık gök değerinin
  çok üstünde geliyor (15 W/m² yerine ~0,1 W/m²).
Bu iki saat, komşu tam güneşli saatin açıklık oranı (GHI / açık gök GHI) ile o saatin açık gök
ortalaması çarpılarak yeniden hesaplanır. Diğer saatlere dokunulmaz.
"""
from datetime import timedelta
import math

from .solar import solar_elevation

MAX_CLEARNESS = 1.2


def clear_sky(start_utc, latitude, longitude):
    """[start, start+1h) Haurwitz açık gök GHI ortalaması ve güneşin ufkun üstünde olduğu dakika sayısı."""
    total, sunlit = 0.0, 0
    for minute in range(60):
        height = solar_elevation(start_utc + timedelta(minutes=minute + 0.5), latitude, longitude)
        mu = math.sin(math.radians(height))
        if mu > 0:
            total += 1098 * mu * math.exp(-0.059 / mu) / 60
            sunlit += 1
    return total, sunlit


def fix_edge_hours(rows, start_of, latitude, longitude, field):
    """rows: zamana göre sıralı, ardışık saatler. start_of(row) -> aralık başı (UTC, saat dilimli).
    Sınır saatinin GHI'si düzeltilir; özgün değer '<field>_kaynak' alanında saklanır."""
    info = [clear_sky(start_of(row), latitude, longitude) for row in rows]
    result = [dict(row) for row in rows]
    for index, (cs, sunlit) in enumerate(info):
        if not 0 < sunlit < 60:
            continue
        sunrise = solar_elevation(start_of(rows[index]) + timedelta(minutes=59.5), latitude, longitude) > 0
        neighbor = index + 1 if sunrise else index - 1
        if not 0 <= neighbor < len(rows) or info[neighbor][1] < 60 or info[neighbor][0] <= 0:
            continue
        if start_of(rows[neighbor]) - start_of(rows[index]) != (timedelta(hours=1) if sunrise else -timedelta(hours=1)):
            continue
        value = rows[neighbor].get(field)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            continue
        clearness = min(MAX_CLEARNESS, value / info[neighbor][0])
        result[index][f'{field}_kaynak'] = rows[index].get(field)
        result[index][field] = round(clearness * cs, 2)
    return result
