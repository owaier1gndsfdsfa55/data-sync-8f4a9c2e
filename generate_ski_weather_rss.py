import urllib.request
import urllib.parse
import json
import yaml
import os
import re
import statistics
import html as html_lib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from zoneinfo import ZoneInfo

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None


def fetch_json(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"Fehler beim JSON-Abruf ({url}): {e}")
        return None


def fetch_html(url):
    if not url:
        return None
    if cffi_requests is not None:
        try:
            resp = cffi_requests.get(url, impersonate="chrome", timeout=15)
            if resp.status_code == 200:
                return resp.text
            print(f"Bergfex HTTP-Status {resp.status_code} für {url}")
        except Exception as e:
            print(f"Bergfex curl_cffi Fehler ({url}): {e}")
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        print(f"Fehler beim HTML-Abruf ({url}): {e}")
        return None


def strip_tags(raw_html):
    text = re.sub(r"<[^>]+>", " ", raw_html)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def is_in_season(now_local, season_start, season_end):
    if not season_start or not season_end:
        return True
    cur = (now_local.month, now_local.day)
    s_m, s_d = map(int, str(season_start).split("-"))
    e_m, e_d = map(int, str(season_end).split("-"))
    start = (s_m, s_d)
    end = (e_m, e_d)

    if start <= end:
        return start <= cur <= end
    return cur >= start or cur <= end


# ==========================================
# 1. OPEN-METEO MULTI-MODEL ABRUF
# ==========================================
def fetch_open_meteo_elevation(lat, lon, elevation, models, tz_name):
    hourly_vars = ",".join([
        "temperature_2m",
        "precipitation_probability",
        "precipitation",
        "rain",
        "snowfall",
        "cloud_cover",
        "sunshine_duration",
        "wind_speed_10m",
        "wind_gusts_10m",
    ])
    params = {
        "latitude": lat,
        "longitude": lon,
        "elevation": elevation,
        "hourly": hourly_vars,
        "models": ",".join(models),
        "wind_speed_unit": "kmh",
        "timezone": tz_name,
        "forecast_days": 3,
    }
    url = f"https://api.open-meteo.com/v1/forecast?{urllib.parse.urlencode(params)}"
    return fetch_json(url)


def get_model_series(hourly, var_name, model_name, single_model=False):
    key = var_name if single_model else f"{var_name}_{model_name}"
    return hourly.get(key) or hourly.get(var_name) or []


def summarize_24h_for_model(hourly, indices, model_name, single_model=False):
    sun_secs = get_model_series(hourly, "sunshine_duration", model_name, single_model)
    precip_p = get_model_series(hourly, "precipitation_probability", model_name, single_model)
    precip_v = get_model_series(hourly, "precipitation", model_name, single_model)
    rain_v = get_model_series(hourly, "rain", model_name, single_model)
    snow_v = get_model_series(hourly, "snowfall", model_name, single_model)
    clouds = get_model_series(hourly, "cloud_cover", model_name, single_model)
    temps = get_model_series(hourly, "temperature_2m", model_name, single_model)
    winds = get_model_series(hourly, "wind_speed_10m", model_name, single_model)
    gusts = get_model_series(hourly, "wind_gusts_10m", model_name, single_model)

    def pick(arr, default=0.0):
        vals = []
        for i in indices:
            if i < len(arr) and arr[i] is not None:
                vals.append(float(arr[i]))
            else:
                vals.append(default)
        return vals

    sun_hours = sum(pick(sun_secs)) / 3600.0
    p_prob_max = max(pick(precip_p)) if indices else 0.0
    p_prob_avg = statistics.mean(pick(precip_p)) if indices else 0.0
    p_sum = sum(pick(precip_v))
    r_sum = sum(pick(rain_v)) if rain_v else 0.0
    s_sum = sum(pick(snow_v))
    c_avg = statistics.mean(pick(clouds)) if indices else 0.0
    t_vals = pick(temps)
    t_min = min(t_vals) if t_vals else 0.0
    t_max = max(t_vals) if t_vals else 0.0
    w_max = max(pick(winds)) if indices else 0.0
    g_max = max(pick(gusts)) if indices else 0.0

    return {
        "model": model_name,
        "sun_h": sun_hours,
        "precip_prob_max": p_prob_max,
        "precip_prob_avg": p_prob_avg,
        "precip_mm": p_sum,
        "rain_mm": r_sum,
        "snow_cm": s_sum,
        "cloud_pct": c_avg,
        "t_min": t_min,
        "t_max": t_max,
        "wind_max_kmh": w_max,
        "gust_max_kmh": g_max,
    }


def format_precip_headline(snow_cm, rain_mm, precip_mm):
    parts = []
    if snow_cm >= 0.1:
        parts.append(f"❄️ {snow_cm:.1f} cm Schnee")
    if rain_mm >= 0.1:
        parts.append(f"💧 {rain_mm:.1f} mm Regen")
    if not parts:
        if precip_mm >= 0.1:
            return f"{precip_mm:.1f} mm"
        return "0.0 mm"
    return " + ".join(parts)


def compute_confidence(model_summaries):
    if len(model_summaries) < 2:
        return "Unbekannt", "⚪"
    sun_vals = [m["sun_h"] for m in model_summaries]
    precip_vals = [m["precip_mm"] for m in model_summaries]
    sun_spread = max(sun_vals) - min(sun_vals)
    precip_spread = max(precip_vals) - min(precip_vals)

    if sun_spread <= 1.5 and precip_spread <= 1.5:
        return "Hoch", "🟢"
    if sun_spread <= 3.5 and precip_spread <= 5.0:
        return "Mittel", "🟡"
    return "Gering", "🔴"


def sun_bg_color(sun_minutes):
    if sun_minutes is None:
        return "#E5E7EB"
    ratio = max(0.0, min(1.0, float(sun_minutes) / 60.0))
    # Hellgrau (#E5E7EB -> 229, 231, 235) zu Dottergelb (#F5B700 -> 245, 183, 0)
    r = int(round(229 + (245 - 229) * ratio))
    g = int(round(231 + (183 - 231) * ratio))
    b = int(round(235 + (0 - 235) * ratio))
    return f"#{r:02x}{g:02x}{b:02x}"


def extract_hourly_rows(hourly, indices, ref_model, single_model=False):
    times = hourly.get("time", [])
    sun_s = get_model_series(hourly, "sunshine_duration", ref_model, single_model)
    p_prob = get_model_series(hourly, "precipitation_probability", ref_model, single_model)
    p_val = get_model_series(hourly, "precipitation", ref_model, single_model)
    s_val = get_model_series(hourly, "snowfall", ref_model, single_model)
    clouds = get_model_series(hourly, "cloud_cover", ref_model, single_model)
    temps = get_model_series(hourly, "temperature_2m", ref_model, single_model)
    winds = get_model_series(hourly, "wind_speed_10m", ref_model, single_model)
    gusts = get_model_series(hourly, "wind_gusts_10m", ref_model, single_model)

    rows = []
    for i in indices:
        t_str = times[i] if i < len(times) else ""
        try:
            dt_obj = datetime.strptime(t_str, "%Y-%m-%dT%H:%M")
            label = dt_obj.strftime("%d.%m. %H:%M")
        except ValueError:
            label = t_str

        def val(arr, fmt_fn, fallback="-"):
            if i < len(arr) and arr[i] is not None:
                return fmt_fn(float(arr[i]))
            return fallback

        w_str = val(winds, lambda x: f"{int(round(x))}")
        g_str = val(gusts, lambda x: f"{int(round(x))}")
        wind_combined = f"{w_str} / {g_str} km/h" if (w_str != "-" or g_str != "-") else "-"
        sun_raw = (
            float(sun_s[i]) / 60.0
            if (i < len(sun_s) and sun_s[i] is not None)
            else 0.0
        )

        rows.append({
            "time": label,
            "sun_min": val(sun_s, lambda x: f"{int(round(x / 60.0))} min"),
            "sun_raw": sun_raw,
            "cloud": val(clouds, lambda x: f"{int(round(x))} %"),
            "prob": val(p_prob, lambda x: f"{int(round(x))} %"),
            "precip": val(p_val, lambda x: f"{x:.1f} mm"),
            "snow": val(s_val, lambda x: f"{x:.1f} cm"),
            "wind_gust": wind_combined,
            "temp": val(temps, lambda x: f"{x:.1f} °C"),
        })
    return rows


# ==========================================
# 2. BERGFEX VERGLEICHS-SCRAPER (OPTIONAL)
# ==========================================
def fetch_bergfex_comparison(url):
    raw_html = fetch_html(url)
    if not raw_html:
        return None

    clean_text = strip_tags(raw_html)
    result = {}

    m_sun = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(?:h|Std\.?)\s*Sonne|Sonne(?:nschein|nstunden)?[:\s]+(\d+(?:[.,]\d+)?)\s*(?:h|Std\.?)?",
        clean_text,
        re.I,
    )
    if m_sun:
        result["sun_h"] = (m_sun.group(1) or m_sun.group(2)).replace(",", ".")

    m_risk = re.search(
        r"Niederschlagsrisiko[:\s]+(\d+)\s*%|Risiko[:\s]+(\d+)\s*%",
        clean_text,
        re.I,
    )
    if m_risk:
        result["precip_prob"] = m_risk.group(1) or m_risk.group(2)

    m_mm = re.search(
        r"Niederschlag[:\s]+(\d+(?:[.,]\d+)?)\s*l/m²|(\d+(?:[.,]\d+)?)\s*mm",
        clean_text,
        re.I,
    )
    if m_mm:
        result["precip_mm"] = (m_mm.group(1) or m_mm.group(2)).replace(",", ".")

    return result if result else None


# ==========================================
# 3. RSS-ITEM PRO SKIGEBIET BAUEN
# ==========================================
def build_resort_item(resort, models, tz_name, forecast_hours, now_local):
    name = resort["name"]
    category = resort.get("category", "Skigebiet")
    fav = bool(resort.get("favorite", False))
    lat = resort["lat"]
    lon = resort["lon"]
    berg_elev = resort["mountain_elev"]
    tal_elev = resort["valley_elev"]
    bergfex_url = resort.get("bergfex_url", "")
    single_model = len(models) == 1
    ref_model = models[0]

    berg_data = fetch_open_meteo_elevation(lat, lon, berg_elev, models, tz_name)
    tal_data = fetch_open_meteo_elevation(lat, lon, tal_elev, models, tz_name)
    if not berg_data or "hourly" not in berg_data:
        print(f"Keine Open-Meteo Daten für {name} (Berg).")
        return None

    berg_hourly = berg_data["hourly"]
    tal_hourly = tal_data["hourly"] if (tal_data and "hourly" in tal_data) else {}
    times = berg_hourly.get("time", [])

    now_hour_str = now_local.strftime("%Y-%m-%dT%H:00")
    start_idx = 0
    for idx, t in enumerate(times):
        if t >= now_hour_str:
            start_idx = idx
            break
    indices = list(range(start_idx, min(start_idx + forecast_hours, len(times))))

    berg_summaries = [
        summarize_24h_for_model(berg_hourly, indices, m, single_model)
        for m in models
    ]
    tal_summaries = (
        [summarize_24h_for_model(tal_hourly, indices, m, single_model) for m in models]
        if tal_hourly else []
    )

    conf_label, conf_icon = compute_confidence(berg_summaries)
    ref_berg = berg_summaries[0]
    ref_tal = tal_summaries[0] if tal_summaries else None

    bf = fetch_bergfex_comparison(bergfex_url) if bergfex_url else None

    star = "★ " if fav else ""
    cat_tag = f"[{category}] " if category.lower() == "gletscher" else ""
    tomorrow_str = (now_local + timedelta(days=1)).strftime("%d.%m.")
    precip_txt = format_precip_headline(
        ref_berg["snow_cm"], ref_berg["rain_mm"], ref_berg["precip_mm"]
    )

    title = (
        f"{star}{cat_tag}{name} ({tomorrow_str}, 24h): "
        f"{ref_berg['sun_h']:.1f} h Sonne | "
        f"{int(round(ref_berg['precip_prob_max']))} % / {precip_txt} | "
        f"Wolken {int(round(ref_berg['cloud_pct']))} % | "
        f"Sicherheit: {conf_icon} {conf_label}"
    )

    html_parts = []
    html_parts.append(
        f"<p><b>Prognose-Sicherheit (Modell-Vergleich):</b> {conf_icon} <b>{conf_label}</b> "
        f"(Basis: {', '.join(models)})</p>"
    )

    # Modellvergleich-Tabelle
    html_parts.append("<h3>📊 Modell-Vergleich (Berg, nächste 24h)</h3>")
    html_parts.append(
        "<table border='1' cellpadding='4' cellspacing='0'>"
        "<tr><th>Quelle</th><th>☀️ Sonne</th><th>💧 Wahrsch. (max)</th>"
        "<th>💧 Regen</th><th>❄️ Schnee</th><th>☁️ Bewölkung</th>"
        "<th>💨 Wind / Böen (max)</th><th>🌡️ Temp (Berg)</th></tr>"
    )
    for ms in berg_summaries:
        html_parts.append(
            f"<tr>"
            f"<td><b>{ms['model']}</b></td>"
            f"<td>{ms['sun_h']:.1f} h</td>"
            f"<td>{int(round(ms['precip_prob_max']))} %</td>"
            f"<td>{ms['rain_mm']:.1f} mm</td>"
            f"<td>{ms['snow_cm']:.1f} cm</td>"
            f"<td>{int(round(ms['cloud_pct']))} %</td>"
            f"<td>{int(round(ms['wind_max_kmh']))} / {int(round(ms['gust_max_kmh']))} km/h</td>"
            f"<td>{ms['t_min']:.1f} bis {ms['t_max']:.1f} °C</td>"
            f"</tr>"
        )
    if bf:
        bf_sun = f"{bf['sun_h']} h" if "sun_h" in bf else "-"
        bf_prob = f"{bf['precip_prob']} %" if "precip_prob" in bf else "-"
        bf_mm = f"{bf['precip_mm']} mm" if "precip_mm" in bf else "-"
        html_parts.append(
            f"<tr>"
            f"<td><b>bergfex.at</b></td>"
            f"<td>{bf_sun}</td><td>{bf_prob}</td><td>{bf_mm}</td>"
            f"<td>-</td><td>-</td><td>-</td><td>-</td>"
            f"</tr>"
        )
    html_parts.append("</table>")

    # Berg vs. Tal Übersicht
    if ref_tal:
        html_parts.append(f"<h3>⛰️ Berg vs. Tal (Referenz: {ref_model})</h3>")
        html_parts.append(
            "<table border='1' cellpadding='4' cellspacing='0'>"
            "<tr><th>Höhe</th><th>☀️ Sonne</th><th>💧 Niederschlag</th>"
            "<th>❄️ Schnee</th><th>☁️ Bewölkung</th><th>💨 Wind / Böen (max)</th><th>🌡️ Temp</th></tr>"
            f"<tr><td><b>Berg ({berg_elev} m)</b></td>"
            f"<td>{ref_berg['sun_h']:.1f} h</td>"
            f"<td>{ref_berg['precip_mm']:.1f} mm (max {int(round(ref_berg['precip_prob_max']))} %)</td>"
            f"<td>{ref_berg['snow_cm']:.1f} cm</td>"
            f"<td>{int(round(ref_berg['cloud_pct']))} %</td>"
            f"<td>{int(round(ref_berg['wind_max_kmh']))} / {int(round(ref_berg['gust_max_kmh']))} km/h</td>"
            f"<td>{ref_berg['t_min']:.1f} bis {ref_berg['t_max']:.1f} °C</td></tr>"
            f"<tr><td><b>Tal ({tal_elev} m)</b></td>"
            f"<td>{ref_tal['sun_h']:.1f} h</td>"
            f"<td>{ref_tal['precip_mm']:.1f} mm (max {int(round(ref_tal['precip_prob_max']))} %)</td>"
            f"<td>{ref_tal['snow_cm']:.1f} cm</td>"
            f"<td>{int(round(ref_tal['cloud_pct']))} %</td>"
            f"<td>{int(round(ref_tal['wind_max_kmh']))} / {int(round(ref_tal['gust_max_kmh']))} km/h</td>"
            f"<td>{ref_tal['t_min']:.1f} bis {ref_tal['t_max']:.1f} °C</td></tr>"
            "</table>"
        )

    # Stündlicher 24h-Verlauf mit Farbverlauf für Sonne Berg
    berg_rows = extract_hourly_rows(berg_hourly, indices, ref_model, single_model)
    tal_rows = extract_hourly_rows(tal_hourly, indices, ref_model, single_model) if tal_hourly else []

    html_parts.append(f"<h3>🕒 24h-Stundenverlauf ({ref_model})</h3>")
    html_parts.append(
        "<table border='1' cellpadding='3' cellspacing='0'>"
        "<tr><th>Zeit</th><th>☀️ Sonne Berg</th><th>☁️ Wolken Berg</th>"
        "<th>💧 Regen % / mm</th><th>❄️ Schnee</th><th>💨 Wind / Böen (Berg)</th>"
        "<th>🌡️ Temp Berg</th><th>🌡️ Temp Tal</th></tr>"
    )
    for idx, br in enumerate(berg_rows):
        t_tal = tal_rows[idx]["temp"] if idx < len(tal_rows) else "-"
        sun_bg = sun_bg_color(br["sun_raw"])
        html_parts.append(
            f"<tr>"
            f"<td>{br['time']}</td>"
            f"<td bgcolor='{sun_bg}' style='background-color:{sun_bg}; color:#1f2937;'>{br['sun_min']}</td>"
            f"<td>{br['cloud']}</td>"
            f"<td>{br['prob']} / {br['precip']}</td>"
            f"<td>{br['snow']}</td>"
            f"<td>{br['wind_gust']}</td>"
            f"<td>{br['temp']}</td>"
            f"<td>{t_tal}</td>"
            f"</tr>"
        )
    html_parts.append("</table>")

    links_html = []
    if bergfex_url:
        links_html.append(f'<a href="{bergfex_url}">Bergfex Wetter</a>')
    if resort.get("official_url"):
        links_html.append(f'<a href="{resort["official_url"]}">Offizielle Wetterseite</a>')
    if links_html:
        html_parts.append("<p>" + " | ".join(links_html) + "</p>")

    date_key = now_local.strftime("%Y-%m-%d")
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")

    return {
        "guid": f"ski-weather-{slug}-{date_key}",
        "title": title,
        "link": bergfex_url or resort.get("official_url") or "https://www.bergfex.at",
        "description": "\n".join(html_parts),
        "pubDate": format_datetime(now_local.astimezone(timezone.utc)),
        "favorite": fav,
    }


def build_ski_weather_feed(config_path="ski_weather_config.yml"):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    full_cfg_path = os.path.join(base_dir, config_path)

    with open(full_cfg_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    tz_name = cfg.get("timezone", "Europe/Vienna")
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)
    models = cfg.get("models", ["icon_d2", "ecmwf_ifs025", "gfs_seamless"])
    forecast_hours = int(cfg.get("forecast_hours", 24))

    items = []
    for resort in cfg.get("resorts", []):
        s_start = resort.get("season_start")
        s_end = resort.get("season_end")
        if not is_in_season(now_local, s_start, s_end):
            print(f"Übersprungen (außerhalb Saison {s_start} bis {s_end}): {resort['name']}")
            continue

        entry = build_resort_item(resort, models, tz_name, forecast_hours, now_local)
        if entry:
            items.append(entry)

    # Favoriten nach oben sortieren
    items.sort(key=lambda x: (not x["favorite"], x["title"]))

    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Ski-Wetter Favoriten (24h Vergleich)"
    ET.SubElement(channel, "link").text = "https://www.bergfex.at"
    ET.SubElement(channel, "description").text = (
        "Abend-Prognose für die kommenden 24h (Berg & Tal, Multi-Model & Bergfex)"
    )
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(
        now_local.astimezone(timezone.utc)
    )

    for entry in items:
        item_el = ET.SubElement(channel, "item")
        ET.SubElement(item_el, "title").text = entry["title"]
        ET.SubElement(item_el, "link").text = entry["link"]
        guid_el = ET.SubElement(item_el, "guid", isPermaLink="false")
        guid_el.text = entry["guid"]
        ET.SubElement(item_el, "pubDate").text = entry["pubDate"]
        ET.SubElement(item_el, "description").text = entry["description"]

    ET.indent(rss, space="  ")
    new_xml_str = ET.tostring(rss, encoding="unicode", xml_declaration=True) + "\n"

    out_path = os.path.join(base_dir, cfg["output_file"])
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(new_xml_str)
    print(f"Ski-Wetter Update! {len(items)} Einträge in '{out_path}' geschrieben.")


if __name__ == "__main__":
    build_ski_weather_feed("ski_weather_config.yml")
