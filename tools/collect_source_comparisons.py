"""İleri tahmin kaynak karşılaştırmasını bir kez toplar. Zamanlayıcıyla 6 saatte bir çalıştırılır.

MET Norway İskandinavya dışını günde 4 kez (≈6 saatte bir) günceller; Open-Meteo ve
Visual Crossing de aynı anda çekilir. Böylece üç kaynak aynı anda, aynı öncelik
süresiyle kaydedilir. Gerçek üretim geldiğinde kayıtlar otomatik puanlanır.

Windows Görev Zamanlayıcı örneği (02:15, 08:15, 14:15, 20:15 TSİ):
    .venv\\Scripts\\python.exe -m tools.collect_source_comparisons --sites 12 13 14 17

Kuru çalıştırma:
    python -m tools.collect_source_comparisons --sites 13 --dry-run
"""
import argparse
from datetime import datetime
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


def post(base_url, path, body):
    request = Request(f'{base_url.rstrip("/")}{path}', data=json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json'}, method='POST')
    with urlopen(request, timeout=180) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sites', type=int, nargs='+', required=True, help='Saha kimlikleri')
    parser.add_argument('--api', default='http://127.0.0.1:8000')
    parser.add_argument('--providers', nargs='+', default=['open_meteo', 'visual_crossing', 'met_norway'])
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    stamp = datetime.now(ZoneInfo('Europe/Istanbul')).isoformat(timespec='minutes')
    for site_id in args.sites:
        body = {'site_id': site_id, 'mode': 'live', 'providers': args.providers}
        if args.dry_run:
            print(f'{stamp} | saha {site_id} | POST /source-comparisons {body}')
            continue
        try:
            result = post(args.api, '/source-comparisons', body)
            warnings = ' | '.join(result.get('warnings') or []) or 'uyarı yok'
            print(f"{stamp} | saha {site_id} | #{result['id']} | kaynaklar: "
                  f"{', '.join(result['sources'])} | {warnings}", flush=True)
        except HTTPError as error:
            print(f'{stamp} | saha {site_id} | HTTP {error.code}: '
                  f'{error.read().decode("utf-8", errors="replace")}', flush=True)
        except (URLError, OSError, ValueError, KeyError) as error:
            print(f'{stamp} | saha {site_id} | Hata: {error}', flush=True)


if __name__ == '__main__':
    main()
