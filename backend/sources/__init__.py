"""Üç hava kaynağını tek bir ortak biçime çeviren adaptörler.

Ortak satır (canonical row), her kaynak için aynı anlamı taşır:

    hour_start        UTC aralık başlangıcı, '2026-12-01T09:00Z'
    ghi               aralık ortalaması yatay ışınım (W/m²)
    temperature       °C, aralık ortası
    wind_speed        km/sa, aralık ortası
    cloud_cover       %, aralık ortası
    precipitation_mm  aralık toplamı
    snowfall_cm, snow_depth_m, dew_point, cloud_low/mid/high  (varsa)
    provider_gti      sağlayıcının kendi eğik ışınımı (yalnızca referans; hesaba girmez)

Modlar:
    live                ileri tahmin (şu anki en güncel model çalışması)
    historical_weather  geçmiş hava (gözlem / reanaliz / analiz) -> fiziksel modelin hatası
    historical_forecast geçmiş tahmin, sabit öncelik süresi (lead_days) -> tahmin başarısı
"""

PROVIDERS = ('open_meteo', 'visual_crossing', 'met_norway')
MODES = ('live', 'historical_weather', 'historical_forecast')
REQUIRED_FIELDS = ('ghi', 'temperature', 'cloud_cover')
