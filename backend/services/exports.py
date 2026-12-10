from io import BytesIO

import pandas as pd

from .hour_labels import forecast_response


def forecast_export(forecast, kind):
    forecast = forecast_response(forecast)
    hourly = pd.DataFrame(forecast['hourly'])
    hourly['weather_fetched_at'] = (forecast.get('metadata') or {}).get('weather_fetched_at')
    hourly['timestamp_semantics'] = forecast['metadata']['timestamp_semantics']
    if kind == 'csv':
        return hourly.to_csv(index=False).encode('utf-8-sig')
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        hourly.to_excel(writer, sheet_name='Saatlik Tahminler', index=False)
        pd.DataFrame(forecast['daily']).to_excel(writer, sheet_name='Günlük Özet', index=False)
        pd.DataFrame([forecast['run']]).to_excel(writer, sheet_name='Tahmin Parametreleri', index=False)
    return output.getvalue()


def provider_workbook(result, weather):
    names = {'open_meteo': 'Open-Meteo', 'visual_crossing': 'Visual Crossing', 'met_norway': 'MET Norway'}
    names = {key: name for key, name in names.items() if key in result['metrics']}
    labels = {'forecast_time': 'Saat başlangıcı', 'date': 'Üretim günü',
              'actual_energy_kwh': 'Gerçek üretim (kWh)', 'matched_hours': 'Eşleşen saat',
              'forecast_hours': 'Tahmin saati'}
    for source, name in names.items():
        for key, title in [('kwh', 'üretim (kWh)'), ('success_percent', 'başarı (%)'),
                           ('error_kwh', 'sapma (kWh)'), ('direction', 'tahmin yönü'),
                           ('gain_kwh', 'mutlak hatada azalma (kWh)')]:
            labels[f'{source}_{key}'] = f'{name} {title}'
    weather_labels = {'weather_model': 'Hava modeli', 'weather_time': 'Saat başlangıcı', 'temperature': 'Sıcaklık (°C)',
                     'wind_speed': 'Rüzgâr (km/sa)', 'cloud_cover': 'Bulutluluk (%)',
                     'shortwave_radiation': 'Yatay ışınım (W/m²)', 'tilted_radiation': 'Eğimli ışınım (W/m²)',
                     'precipitation_mm': 'Yağış (mm)', 'snowfall': 'Kar yağışı (cm)',
                     'snow_depth': 'Kar derinliği (m)', 'rain': 'Yağmur (mm)', 'dew_point_2m': 'Çiğ noktası (°C)',
                     'cloud_low': 'Alçak bulut (%)', 'cloud_medium': 'Orta bulut (%)',
                     'cloud_high': 'Yüksek bulut (%)', 'updated_at': 'MET yayın zamanı (UTC)'}
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        summary = []
        saved_name = 'Kentpark otomatik' if result['model_version'] == 'v2.1-kentpark-auto' else 'Kayıtlı'
        for name, data in [('Temel', result['physical']), (saved_name, result)]:
            if data is None:
                continue
            for source, title in names.items():
                metrics = data['metrics'][source] or {}
                summary.append({'Tahmin ID': result['run_id'], 'Hesaplama': name,
                                'Model sürümü': data['model_version'], 'Kaynak': title,
                                'Saat dilimi': weather['timezone'],
                                'Hava çekim zamanı (ISO)': weather['providers'][source]['fetched_at'],
                                'Eşleşen saat': metrics.get('hour_count', 0), 'Saatlik MAE (kWh)': metrics.get('mae_kwh')})
            for scope, period in [('hourly', 'Saatlik'), ('daily', 'Günlük')]:
                frame = pd.DataFrame(data[scope])
                for source in names:
                    col = f'{source}_direction'
                    frame[col] = frame[col].map({'high': 'Yüksek tahmin', 'low': 'Düşük tahmin', 'exact': 'Tam isabet'})
                frame.rename(columns=labels).to_excel(writer, sheet_name=f'{name} {period}', index=False)
        pd.DataFrame(summary).to_excel(writer, sheet_name='Özet', index=False)
        for source, title in names.items():
            rows = weather['providers'][source]['hourly']
            pd.DataFrame(rows).rename(columns=weather_labels).to_excel(writer, sheet_name=f'{title} hava', index=False)
        for sheet in writer.sheets.values():
            sheet.freeze_panes = 'B2'
            sheet.auto_filter.ref = sheet.dimensions
            for column in sheet.columns:
                width = max(len(str(cell.value or '')) for cell in column)
                sheet.column_dimensions[column[0].column_letter].width = min(width + 2, 46)
    return output.getvalue()
