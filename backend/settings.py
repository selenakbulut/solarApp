import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]

# Sağlayıcıların ücretsiz kullanım sınırları (Aralık 2026):
# - Open-Meteo: günde 10.000, saatte 5.000, dakikada 600 istek (ticari olmayan kullanım).
# - Visual Crossing: 24 saatte 1.000 kayıt. 15 günlük ileri tahmin 1 kayıt,
#   geçmiş hava her saatlik satır için 1 kayıt sayılır.
# - MET Norway: sabit bir günlük sınır yok; Expires başlığına ve aynı isteği
#   İskandinavya dışında 3 saatten sık tekrarlamama kuralına uyulur (önbellek).
OPEN_METEO_FREE_DAILY_LIMIT = 10_000
# Ücretli Open-Meteo (OPEN_METEO_API_KEY tanımlıyken): dakika/saat/gün sınırı yok, aylık çağrı bütçesi
# var (Standard 1M, Professional 5M). Ticari kullanım ücretli abonelik gerektirir.


def _env_int(name, default, *, maximum=None):
    value = int(os.getenv(name, str(default)))
    if value < 0:
        raise ValueError(f"{name} negatif olamaz.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} en fazla {maximum} olabilir (sağlayıcının ücretsiz sınırı).")
    return value


@dataclass(frozen=True)
class Settings:
    db_path: Path = PROJECT_DIR / "solar.db"
    daily_api_limit: int = 5000                    # Open-Meteo istek / gün
    request_timeout: float = 20
    visual_crossing_daily_api_limit: int = 1000    # Visual Crossing istek / gün
    met_norway_daily_api_limit: int = 500          # MET Norway gerçek istek / gün (önbellek hariç)
    visual_crossing_record_budget: int = 1000      # Visual Crossing kayıt / son 24 saat
    open_meteo_api_key: str = field(default='', repr=False)  # boşsa ücretsiz API; repr'de görünmez

    @property
    def open_meteo_paid(self):
        return bool(self.open_meteo_api_key)

    @classmethod
    def from_environment(cls):
        path = Path(os.getenv("SOLAR_DB_PATH", str(PROJECT_DIR / "solar.db")))
        if not path.is_absolute():
            path = PROJECT_DIR / path
        api_key = os.getenv("OPEN_METEO_API_KEY", "").strip()
        return cls(
            path.resolve(),
            _env_int("SOLAR_DAILY_API_LIMIT", cls.daily_api_limit,
                     maximum=None if api_key else OPEN_METEO_FREE_DAILY_LIMIT),
            visual_crossing_daily_api_limit=_env_int(
                "SOLAR_VISUAL_CROSSING_DAILY_API_LIMIT", cls.visual_crossing_daily_api_limit),
            met_norway_daily_api_limit=_env_int(
                "SOLAR_MET_NORWAY_DAILY_API_LIMIT", cls.met_norway_daily_api_limit),
            visual_crossing_record_budget=_env_int(
                "SOLAR_VISUAL_CROSSING_RECORD_BUDGET", cls.visual_crossing_record_budget),
            open_meteo_api_key=api_key,
        )
