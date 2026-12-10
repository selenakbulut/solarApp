"""Kaynak karşılaştırmasının iç zaman ekseni: UTC + aralık başlangıcı.

Kural
-----
`hour_start` = saatlik aralığın UTC başlangıcı, '2026-12-01T09:00Z' biçiminde.
Aralık [hour_start, hour_start + 1 saat) olur. Ortalama ışınım, enerji (kWh) ve
yağış toplamı bu aralığa aittir.

Neden UTC?
- Romanya (Europe/Bucharest) yaz saati uygular: Mart'ta yerel gün 23, Ekim'de 25
  saattir. Yerel saat etiketleri bu günlerde eksik ya da tekrarlı olur; UTC olmaz.
- Üç sağlayıcı aynı eksende hizalanır; dönüşüm yalnızca veri girerken (sağlayıcı,
  sayaç) ve çıkarken (ekran) yapılır.
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

HOUR = timedelta(hours=1)
UTC = timezone.utc


# --- Biçim ------------------------------------------------------------------------

def format_utc(instant):
    """Saat dilimli datetime -> '2026-12-01T09:00Z'."""
    if instant.tzinfo is None:
        raise ValueError('Saat dilimi olmayan zaman UTC eksenine yazılamaz.')
    instant = instant.astimezone(UTC)
    if instant.minute or instant.second or instant.microsecond:
        raise ValueError(f'Saat başına hizalı olmayan zaman: {instant.isoformat()}')
    return instant.strftime('%Y-%m-%dT%H:%MZ')


def parse_utc(text):
    """'2026-12-01T09:00Z' (veya +00:00) -> UTC datetime."""
    value = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError(f'UTC işareti olmayan zaman: {text}')
    return value.astimezone(UTC)


def parse_naive_utc(text):
    """Sağlayıcının UTC (GMT) olarak istenmiş, işaretsiz '2026-12-01T09:00' etiketi."""
    value = datetime.fromisoformat(text)
    if value.tzinfo is not None:
        return value.astimezone(UTC)
    return value.replace(tzinfo=UTC)


def midpoint(hour_start):
    """Güneş konumu için aralığın ortası (UTC datetime)."""
    return parse_utc(hour_start) + HOUR / 2


# --- Yerel gün <-> UTC saatleri ---------------------------------------------------

def _local_midnight_utc(day, zone):
    # Gece yarısı hiçbir yaz saati geçişine denk gelmez (AB'de 03:00/04:00, Türkiye'de yok).
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)


def local_day_hours(day, tz_name):
    """Sahanın yerel gününe ait UTC aralık başlangıçları (23, 24 veya 25 saat)."""
    zone = ZoneInfo(tz_name)
    start = _local_midnight_utc(day, zone)
    end = _local_midnight_utc(day + timedelta(days=1), zone)
    hours, current = [], start
    while current < end:
        hours.append(format_utc(current))
        current += HOUR
    return hours


def local_range_hours(start_day, end_day, tz_name):
    """start_day ve end_day dahil, yerel günlerin tüm UTC saatleri."""
    if end_day < start_day:
        raise ValueError('Bitiş günü başlangıçtan önce olamaz.')
    hours, day = [], start_day
    while day <= end_day:
        hours.extend(local_day_hours(day, tz_name))
        day += timedelta(days=1)
    return hours


def utc_date_span(hours, pad_days=1):
    """UTC saat listesini kapsayan (ilk, son) UTC günleri; uçlara pay eklenir."""
    first, last = parse_utc(hours[0]).date(), parse_utc(hours[-1]).date()
    return first - timedelta(days=pad_days), last + timedelta(days=pad_days)


def local_day(hour_start, tz_name):
    """Aralığın başladığı yerel gün (üretim günü)."""
    return parse_utc(hour_start).astimezone(ZoneInfo(tz_name)).date()


def to_local_label(hour_start, tz_name):
    """Ekran için yerel başlangıç; ofset dahil, ör. '2026-10-25T03:00+03:00'."""
    return parse_utc(hour_start).astimezone(ZoneInfo(tz_name)).isoformat(timespec='minutes')


# --- Yerel etiketlerden UTC'ye ------------------------------------------------------

def _localize(naive, zone, fold):
    """Yerel saati UTC'ye çevirir; olmayan saatte (ilkbahar boşluğu) hata verir."""
    aware = naive.replace(tzinfo=zone, fold=fold)
    back = aware.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
    if back != naive:
        raise ValueError(f'{naive:%Y-%m-%d %H:%M} bu saat diliminde yok (yaz saati boşluğu).')
    return aware.astimezone(UTC)


def _is_ambiguous(naive, zone):
    first = naive.replace(tzinfo=zone, fold=0).utcoffset()
    second = naive.replace(tzinfo=zone, fold=1).utcoffset()
    return first != second


def local_labels_to_hour_starts(labels, tz_name, *, label='start'):
    """Sayaç gibi yerel saatli etiketleri sırasıyla UTC aralık başlangıcına çevirir.

    label='start' -> 12:00 etiketi 12:00–13:00 aralığıdır.
    label='end'   -> 12:00 etiketi 11:00–12:00 aralığıdır.
    Sonbahardaki tekrar eden saatte, dosyadaki ikinci görünüm ikinci saat sayılır.
    Sabit ofsetli sayaçlar için 'Etc/GMT-3' (UTC+3) gibi bir saat dilimi kullanılır.
    """
    if label not in ('start', 'end'):
        raise ValueError("label 'start' veya 'end' olmalı.")
    zone = ZoneInfo(tz_name)
    seen, result = set(), []
    for text in labels:
        naive = datetime.fromisoformat(text) if isinstance(text, str) else text
        if naive.tzinfo is not None:
            instant = naive.astimezone(UTC)
        else:
            fold = 1 if naive in seen and _is_ambiguous(naive, zone) else 0
            instant = _localize(naive, zone, fold)
            seen.add(naive)
        if label == 'end':
            instant -= HOUR
        result.append(format_utc(instant))
    if len(set(result)) != len(result):
        raise ValueError('Aynı UTC saati birden fazla kez oluştu; dosyadaki saatleri kontrol edin.')
    return result


def hour_start_to_legacy_end_label(hour_start, tz_name):
    """UTC aralık başlangıcı -> projedeki eski biçim (yerel, saat dilimsiz, aralık SONU)."""
    end = parse_utc(hour_start) + HOUR
    return end.astimezone(ZoneInfo(tz_name)).strftime('%Y-%m-%dT%H:%M')


def legacy_end_label_to_hour_start(label, tz_name):
    """Projedeki eski biçim: yerel, saat dilimsiz, aralık SONU etiketi -> UTC başlangıç.

    Not: Yaz saati uygulayan bölgelerde sonbahardaki tekrar eden saat bu biçimde
    ayırt edilemez; ilk görünüm varsayılır. Türkiye sahaları için sorun yoktur.
    """
    zone = ZoneInfo(tz_name)
    return format_utc(_localize(datetime.fromisoformat(label), zone, 0) - HOUR)
