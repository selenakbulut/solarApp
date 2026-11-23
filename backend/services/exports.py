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
