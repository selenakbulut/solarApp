"""Eski komut: bugünün tahminini toplar. Yeni script: tools/collect_forecasts.py (tarih seçilebilir).

    .venv\\Scripts\\python.exe -m tools.collect_today_forecasts --sites 18 19 20
"""
from tools.collect_forecasts import main

if __name__ == '__main__':
    main()
