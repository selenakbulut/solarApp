"""Kış kuralları: panel üzerinde kar ve kırağı/kırç (buz) kaybı.

Her iki kural da tahmin satırlarındaki hava değişkenleriyle çalışır (sıcaklık, çiy noktası, kar
yağışı, bulut, panel düzlemi ışınımı) ve önceki saatleri sırayla izleyerek bir "örtü" durumu taşır.
Saat etiketi uygulamadaki gibi yerel aralık SONU'dur.

Kalibrasyon (Butimanu Land 1, 12–16 Aralık 2026; Visual Crossing istasyon gözlemi + gerçek üretim):
  temiz panel referansı = 13.12 10–15 arası üretim / panel ışınımı (çok tutarlı, ±%3)
  15.12 kar (05–08 arası 1,1 cm, ~0 °C): kayıp oranı 08: 0,16 · 09: 0,49 · 10: 0,78 · 11: ~1
  16.12 kırç (−1 °C, çiy farkı ≤1,5 °C, kapalı/pus): 08–12 arası ~0,20–0,30; ısınınca 13: 0,50 · 14: 0,76
  13.12 kırağı (−2,6 °C, açık gökyüzü): 08: 0,82 · 09: 0,84
Geriye dönük test (12.12): tahminde +3 °C'de görünen kar paneli örtmemeli → kar yalnız T ≤ 1 °C'de tutunur.
Yalnız iki olaydan türetildi; kış boyunca yeni olaylarla yeniden ayarlanmalı.
"""
from datetime import timedelta
import os

HOUR = timedelta(hours=1)
LOOKBACK_HOURS = 18

# Kar: NREL (Marion vd. 2013) kayma koşulu T_hava > −POA/80; açılma hızı bu sahaya göre ayarlandı.
SNOW_FULL_COVER_CM = 0.5        # bu kadar taze kar paneli tamamen örter
SNOW_CLEAR_PER_HOUR = 0.25      # kayma/erime koşulunda saatlik açılan oran (25° eğim, ince ıslak kar)
SNOW_SLIDE_W_PER_C = 80.0
SNOWING_CM = 0.1                # bu ve üstü saatlik yağışta panel açılmaz
SNOW_STICK_MAX_TEMP = 1.0       # daha sıcak havada düşen kar (sulu kar) panelde tutunmaz
MET_SNOW_CM_PER_MM = {'Kar': 0.7}

# Kırağı/kırç: sıcaklık ≤0 °C ve çiy noktasına yakın (yüzeyde buz birikir).
ICE_MAX_TEMP = 0.0
ICE_MAX_DEW_SPREAD = 1.5
ICE_FACTOR_CLEAR = 0.80         # bulut ≤50: güneş buzu çabuk süblimleştirir
ICE_FACTOR_OVERCAST = 0.25      # bulut ≥90: kırç/pus, buz kalıcı
ICE_CLEAR_CLOUD, ICE_OVERCAST_CLOUD = 50.0, 90.0
ICE_MELT_KEEP = 0.5             # 0 °C üstündeki her saatte kalan buz oranı

MIN_FACTOR = 0.05


def enabled():
    """SOLAR_WINTER_RULES=0 ile kapatılabilir (varsayılan açık)."""
    return os.getenv('SOLAR_WINTER_RULES', '1').strip().lower() not in ('0', 'false', 'hayir', 'hayır', 'off')


def snowfall_cm(row):
    value = row.get('snowfall')
    if value is not None:
        return max(0.0, value)
    ratio = MET_SNOW_CM_PER_MM.get(row.get('precipitation_type'))
    precipitation = row.get('precipitation_mm')
    return ratio * precipitation if ratio and precipitation else 0.0


def ice_target(cloud):
    """Buzlanma koşulunda kaybedilen üretim oranı (0–1), bulutluluğa göre."""
    if cloud is None:
        cloud = ICE_OVERCAST_CLOUD
    share = min(1.0, max(0.0, (cloud - ICE_CLEAR_CLOUD) / (ICE_OVERCAST_CLOUD - ICE_CLEAR_CLOUD)))
    factor = ICE_FACTOR_CLEAR + share * (ICE_FACTOR_OVERCAST - ICE_FACTOR_CLEAR)
    return 1.0 - factor


def is_icing(row):
    temperature, dew = row.get('temperature'), row.get('dew_point_2m')
    return (temperature is not None and dew is not None and temperature <= ICE_MAX_TEMP
            and temperature - dew <= ICE_MAX_DEW_SPREAD)


def winter_factors(end, weather_by_end):
    """(kar çarpanı, buz çarpanı) — 1,0 = kayıp yok. Eksik saatlerde durum korunur."""
    snow_cover, ice_loss = 0.0, 0.0
    for offset in range(LOOKBACK_HOURS - 1, -1, -1):
        row = weather_by_end.get(end - offset * HOUR)
        if not row:
            continue
        temperature = row.get('temperature')
        poa = row.get('tilted_radiation') or 0.0

        fresh = snowfall_cm(row) if temperature is not None and temperature <= SNOW_STICK_MAX_TEMP else 0.0
        snow_cover = min(1.0, snow_cover + fresh / SNOW_FULL_COVER_CM)
        if (snow_cover and fresh < SNOWING_CM and temperature is not None
                and temperature > -poa / SNOW_SLIDE_W_PER_C):
            snow_cover = max(0.0, snow_cover - SNOW_CLEAR_PER_HOUR)

        if is_icing(row):
            ice_loss = ice_target(row.get('cloud_cover'))
        elif temperature is not None and temperature > ICE_MAX_TEMP:
            ice_loss *= ICE_MELT_KEEP
            if ice_loss < 0.02:
                ice_loss = 0.0
    return max(MIN_FACTOR, 1.0 - snow_cover), max(MIN_FACTOR, 1.0 - ice_loss)


def winter_factor(end, weather_by_end):
    """Kar ve buz aynı yüzeyi örter; kayıplar çarpılmaz, büyük olan alınır."""
    return min(winter_factors(end, weather_by_end))
