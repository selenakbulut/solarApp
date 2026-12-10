"""Shared hourly GHI to panel-plane irradiance conversion."""
from datetime import datetime, timedelta, timezone
import math
from zoneinfo import ZoneInfo

from .solar import solar_elevation


def _erbs_diffuse_fraction(clearness):
    if clearness <= 0.22:
        return 1 - 0.09 * clearness
    if clearness <= 0.8:
        return (0.9511 - 0.1604 * clearness + 4.388 * clearness**2
                - 16.638 * clearness**3 + 12.336 * clearness**4)
    return 0.165


def _panel_normal_coordinates(latitude, longitude, tilt, azimuth):
    """Return the geographic point whose local vertical is the panel normal."""
    # The resulting projection requires geometric solar elevation without atmospheric refraction.
    lat, beta, bearing = map(math.radians, (latitude, tilt, azimuth + 180))
    north = math.sin(beta) * math.cos(bearing)
    east = math.sin(beta) * math.sin(bearing)
    up = math.cos(beta)
    vertical = up * math.sin(lat) + north * math.cos(lat)
    radial = up * math.cos(lat) - north * math.sin(lat)
    normal_lat = math.degrees(math.atan2(vertical, math.hypot(radial, east)))
    normal_lon = (longitude + math.degrees(math.atan2(east, radial)) + 180) % 360 - 180
    return normal_lat, normal_lon


def _plane_of_array(ghi, midpoint_utc, day_of_year, latitude, longitude, sky_view, ground_view, normal,
                    albedo=0.20):
    """Tek bir saat için Erbs ayrıştırması + Hay–Davies eğik düzlem ışınımı."""
    height = solar_elevation(midpoint_utc, latitude, longitude)
    sky_diffuse = ghi * sky_view
    beam_on_panel = 0.0
    # At very low sun, avoid unstable estimates of direct irradiance.
    if ghi > 0 and height >= 3:
        horizontal_projection = math.sin(math.radians(height))
        extraterrestrial = 1367 * (1 + 0.033 * math.cos(2 * math.pi * day_of_year / 365))
        clearness = min(1.0, ghi / (extraterrestrial * max(horizontal_projection, 0.065)))
        diffuse_horizontal = ghi * _erbs_diffuse_fraction(clearness)
        direct_normal = (ghi - diffuse_horizontal) / horizontal_projection
        panel_height = solar_elevation(midpoint_utc, *normal)
        incidence_projection = max(0.0, math.sin(math.radians(panel_height)))
        beam_on_panel = direct_normal * incidence_projection
        anisotropy = min(1.0, direct_normal / extraterrestrial)
        sky_diffuse = diffuse_horizontal * (
            anisotropy * incidence_projection / horizontal_projection + (1 - anisotropy) * sky_view
        )
    return beam_on_panel + sky_diffuse + ghi * albedo * ground_view


def _geometry(site):
    sky_view = (1 + math.cos(math.radians(site['tilt']))) / 2
    normal = _panel_normal_coordinates(site['latitude'], site['longitude'], site['tilt'], site['azimuth'])
    return sky_view, 1 - sky_view, normal


def estimate_panel_irradiance(hours, site):
    """Add Erbs/Hay–Davies panel-plane irradiance while keeping the raw GHI.

    Eski biçim: 'weather_time' yerel, saat dilimsiz, aralık SONU etiketi.
    """
    zone = ZoneInfo(site['timezone'])
    sky_view, ground_view, normal = _geometry(site)
    estimated = []
    for row in hours:
        end = datetime.fromisoformat(row['weather_time']).replace(tzinfo=zone)
        midpoint = end.astimezone(timezone.utc) - timedelta(minutes=30)
        day = midpoint.astimezone(zone).timetuple().tm_yday
        tilted = _plane_of_array(row['shortwave_radiation'], midpoint, day, site['latitude'],
                                 site['longitude'], sky_view, ground_view, normal)
        estimated.append({**row, 'tilted_radiation': tilted})
    return estimated


def plane_irradiance_utc(rows, site):
    """Ortak biçimdeki satırlara 'poa' ekler (hour_start = UTC aralık başlangıcı)."""
    zone = ZoneInfo(site['timezone'])
    sky_view, ground_view, normal = _geometry(site)
    result = []
    for row in rows:
        start = datetime.fromisoformat(row['hour_start'].replace('Z', '+00:00'))
        midpoint = start + timedelta(minutes=30)
        day = midpoint.astimezone(zone).timetuple().tm_yday
        poa = _plane_of_array(row['ghi'], midpoint, day, site['latitude'], site['longitude'],
                              sky_view, ground_view, normal)
        result.append({**row, 'poa': poa})
    return result
