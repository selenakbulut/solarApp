"""Hava verisinin bir önceki kayda göre değişip değişmediğini bulur.

Kural:
- Önceki kayıtta olmayan bir kaynak ya da saat geldiyse: değişti.
- Bu çekimde hata veren kaynak (öncekinde var, şimdi yok) değişiklik sayılmaz.
- Yalnızca ortak saatler karşılaştırılır; geçen saatler zaten yeniden istenmez.
- Değerler 3 basamağa yuvarlanarak karşılaştırılır.
"""

# Eski tahmin akışı (weather_time, yerel aralık sonu etiketi)
FORECAST_WEATHER_KEYS = ('shortwave_radiation', 'tilted_radiation', 'temperature', 'cloud_cover',
                         'wind_speed', 'precipitation_mm')


def rows_changed(previous, current, *, time_key, keys, digits=3):
    """previous/current: {kaynak: [satırlar]}."""
    for provider, rows in current.items():
        if provider not in previous:
            return True
        before = {row[time_key]: row for row in previous[provider]}
        for row in rows:
            old = before.get(row[time_key])
            if old is None:
                return True
            for key in keys:
                new_value, old_value = row.get(key), old.get(key)
                if (new_value is None) != (old_value is None):
                    return True
                if new_value is not None and round(new_value, digits) != round(old_value, digits):
                    return True
    return False
