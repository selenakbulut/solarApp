import math

from . import REQUIRED_FIELDS


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def number_or_none(value, name):
    if value is None:
        return None
    if not finite(value):
        raise ValueError(f'Geçersiz sayısal değer: {name}={value!r}')
    return float(value)


def mean_or_none(first, second):
    if first is None or second is None:
        return None
    return (first + second) / 2


def check_row(row, provider):
    """Zorunlu alanlar yoksa None döner (saat atlanır); değerler mantıksızsa hata verir."""
    if any(row.get(key) is None for key in REQUIRED_FIELDS):
        return None
    if row['ghi'] < 0 or row['ghi'] > 1500:
        raise ValueError(f"{provider}: yatay ışınım aralık dışında ({row['ghi']}) – {row['hour_start']}")
    if not 0 <= row['cloud_cover'] <= 100:
        raise ValueError(f"{provider}: bulutluluk aralık dışında ({row['cloud_cover']}) – {row['hour_start']}")
    for key in ('precipitation_mm', 'snowfall_cm', 'snow_depth_m'):
        if row.get(key) is not None and row[key] < 0:
            raise ValueError(f'{provider}: negatif {key} – {row["hour_start"]}')
    return row
