"""Saatlik tahmini çeyrek saatlere bölme (açık gök indeksi + enerji korunumu).

Romanya, Open-Meteo'nun gerçek 15 dakikalık modellerinin alanı dışında; oradaki minutely_15
verisi saatlik veriden ara değerlenir. Bu modül aynı işi kendi geometrimizle ve istenen kaynağın
(Visual Crossing, Open-Meteo ...) saatlik tahminiyle yapar:

1. Her saat için açık gök indeksi k = GHI / açık gök GHI (bulutluluğun güneşten bağımsız ölçüsü).
   Güneş alçakken (açık gök ortalaması < 30 W/m²: doğuş/batış saatleri) GHI oranı kararsızdır;
   orada k bulut örtüsünden hesaplanır (Kasten–Czeplak: k = 1 − 0,75·(bulut/100)^3,4).
2. k saat ortaları arasında doğrusal ara değerlenir (bulut geçişi tek sıçrama yerine kademeli).
3. Çeyrek GHI = k × çeyreğin açık gök GHI'si (güneş konumu dakika dakika: doğuş/batış çeyrekleri doğru).
4. Çeyreklerin ortalaması saatin GHI'sine eşitlenir (enerji korunur, saatlik toplam değişmez).
5. Erbs + Hay–Davies ile panel düzlemi; çeyrekler yine kaynağın saatlik panel ışınımına eşitlenir.
Sıcaklık, saatlik anlık değerler arasında ara değerlenir.

Saat etiketleri: saatlik satırlar yerel aralık SONU, çeyrekler yerel aralık BAŞI (saat dilimsiz).
"""
from datetime import datetime, timedelta, timezone
import math
from zoneinfo import ZoneInfo

from .panel_irradiance import _geometry, _plane_of_array
from .solar import solar_elevation

HOUR = timedelta(hours=1)
QUARTER = timedelta(minutes=15)
LOW_SUN_CLEAR_SKY = 30.0  # W/m²; bundan az açık gök ortalamasında k bulut örtüsünden
MIN_CLEAR_SKY = 5.0       # bulut verisi de yoksa, bunun altında k hesaplanmaz
MAX_K = 1.2


def cloud_clearness(cloud):
    """Bulut örtüsünden (yüzde) açık gök indeksi — Kasten–Czeplak (1980)."""
    return 1 - 0.75 * (min(100.0, max(0.0, cloud)) / 100) ** 3.4


def clear_sky_mean(start_utc, minutes, latitude, longitude):
    """[start, start+minutes) Haurwitz açık gök GHI ortalaması (W/m²)."""
    total = 0.0
    for minute in range(minutes):
        height = solar_elevation(start_utc + timedelta(minutes=minute + 0.5), latitude, longitude)
        mu = math.sin(math.radians(height))
        if mu > 0:
            total += 1098 * mu * math.exp(-0.059 / mu)
    return total / minutes


def _interpolate(points, x):
    """points: [(x, y)] sıralı; dışarıda en yakın uç değeri."""
    if not points:
        return None
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def downscale(hourly, site):
    """hourly: [{'end': yerel saat sonu, 'ghi', 'poa', 'temperature', 'cloud'}] (ardışık olması gerekmez).

    Döner: [{'start', 'hour_end', 'ghi', 'poa', 'temperature', 'clear_sky', 'k'}] — her saat için 4 çeyrek.
    """
    zone = ZoneInfo(site['timezone'])
    lat, lon = site['latitude'], site['longitude']
    sky_view, ground_view, normal = _geometry(site)
    hours = sorted((row for row in hourly if row.get('ghi') is not None and row.get('poa') is not None),
                   key=lambda row: row['end'])
    to_utc = lambda local: local.replace(tzinfo=zone).astimezone(timezone.utc)  # noqa: E731
    stamp = lambda local: to_utc(local).timestamp()  # noqa: E731

    k_points, temp_points = [], []
    for row in hours:
        start_utc = to_utc(row['end'] - HOUR)
        clear = clear_sky_mean(start_utc, 60, lat, lon)
        middle = stamp(row['end'] - HOUR / 2)
        if clear < LOW_SUN_CLEAR_SKY and row.get('cloud') is not None:
            k_points.append((middle, cloud_clearness(row['cloud'])))
        elif clear >= MIN_CLEAR_SKY:
            k_points.append((middle, min(MAX_K, max(0.0, row['ghi'] / clear))))
    for row in hourly:
        if row.get('temperature') is not None:
            temp_points.append((stamp(row['end']), row['temperature']))     # anlık değer, etiket anında
    temp_points.sort()

    quarters = []
    for row in hours:
        start = row['end'] - HOUR
        items = []
        for i in range(4):
            q_start = start + i * QUARTER
            q_utc = to_utc(q_start)
            mid = q_utc + QUARTER / 2
            clear = clear_sky_mean(q_utc, 15, lat, lon)
            k = _interpolate(k_points, mid.timestamp())
            items.append({'start': q_start, 'hour_end': row['end'], 'clear_sky': clear,
                          'k': 1.0 if k is None else k, 'mid': mid,
                          'temperature': _interpolate(temp_points, mid.timestamp())})
        # 3–4: çeyrek GHI ve saatlik korunum
        shape = [item['k'] * item['clear_sky'] for item in items]
        if sum(shape) <= 0:
            shape = [item['clear_sky'] for item in items]
        if sum(shape) <= 0:
            shape = [1.0] * 4
        scale = row['ghi'] * 4 / sum(shape)
        for item, value in zip(items, shape):
            item['ghi'] = value * scale
        # 5: panel düzlemi ve saatlik panel ışınımına korunum
        raw = []
        for item in items:
            day = item['mid'].astimezone(zone).timetuple().tm_yday
            raw.append(_plane_of_array(item['ghi'], item['mid'], day, lat, lon, sky_view, ground_view, normal))
        if sum(raw) > 0:
            factor = row['poa'] * 4 / sum(raw)
            poa = [value * factor for value in raw]
        else:
            poa = [row['poa'] or 0.0] * 4
        for item, value in zip(items, poa):
            item['poa'] = value
            if item['temperature'] is None:
                item['temperature'] = row.get('temperature')
            del item['mid']
        quarters.extend(items)
    return quarters


def local_naive(text_or_dt, zone_name):
    """UTC ISO metni ya da saat dilimli zamanı yerel, saat dilimsiz zamana çevirir."""
    value = datetime.fromisoformat(text_or_dt) if isinstance(text_or_dt, str) else text_or_dt
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo(zone_name)).replace(tzinfo=None)
