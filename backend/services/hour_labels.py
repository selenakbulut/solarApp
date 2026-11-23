"""Public production hours start at the label. SQLite and weather use interval ends."""
from datetime import datetime, timedelta

from .comparison import daily_summary


def interval_start(end):
    return (datetime.fromisoformat(end) - timedelta(hours=1)).isoformat(timespec='minutes')


def start_rows(rows, key='forecast_time'):
    return [{**row, key: interval_start(row[key])} for row in rows]


def forecast_response(forecast):
    return {**forecast, 'hourly': start_rows(forecast['hourly']),
            'daily': daily_summary(forecast['hourly']),
            'metadata': {**forecast['metadata'], 'timestamp_semantics': 'interval_start'}}
