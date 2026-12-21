import urllib.request
import json
import yaml
import os
import re
import html as html_lib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from zoneinfo import ZoneInfo

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

_URL_CACHE = {}
VIENNA_TZ = ZoneInfo("Europe/Vienna")


def fetch_json(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"Fehler beim Abruf von {url}: {e}")
        return None


def fetch_html(url):
    if cffi_requests is not None:
        try:
            resp = cffi_requests.get(url, impersonate="chrome", timeout=15)
            if resp.status_code == 200:
                return resp.text
            print(f"EP HTTP-Status {resp.status_code} für {url}")
        except Exception as e:
            print(f"EP curl_cffi Fehler ({url}): {e}")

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
        print(f"Fehler beim HTML-Abruf von {url}: {e}")
        return None


def url_exists(url):
    if not url:
        return False
    if url in _URL_CACHE:
        return _URL_CACHE[url]
    try:
        req = urllib.request.Request(
            url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib.request.urlopen(req, timeout=6) as resp:
            ok = resp.status == 200
    except Exception:
        ok = False
    _URL_CACHE[url] = ok
    return ok


def format_rss_date(date_str):
    raw = str(date_str).strip()
    if "T" in raw or " " in raw:
        norm = raw.replace("T", " ").replace("Z", "").split("+")[0].strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(norm, fmt).replace(tzinfo=timezone.utc)
                return format_datetime(dt)
            except ValueError:
                pass
    clean_date = raw.split(" ")[0].split("T")[0]
    dt = datetime.strptime(clean_date, "%Y-%m-%d").replace(hour=12, tzinfo=timezone.utc)
    return format_datetime(dt)


def parse_to_vienna_dt(date_str, assume_tz=timezone.utc):
    raw = str(date_str).strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(VIENNA_TZ)
        if "+" in raw[10:] or "-" in raw[10:]:
            return datetime.fromisoformat(raw).astimezone(VIENNA_TZ)
    except ValueError:
        pass

    norm = raw.replace("T", " ").split(".")[0].strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(norm, fmt).replace(tzinfo=assume_tz).astimezone(VIENNA_TZ)
        except ValueError:
            pass
    return None


def guess_image_mime(url):
    if not url:
        return None
    clean = url.split("?")[0].lower()
    if clean.endswith(".svg"):
        return "image/svg+xml"
    if clean.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if clean.endswith(".webp"):
        return "image/webp"
    return "image/png"


# ==========================================
# 0. TAGESÜBERBLICK (KOMMENDE 24h, AB 05:55 WIEN)
# ==========================================
def load_existing_items_by_guid(xml_path):
    existing = {}
    if not os.path.exists(xml_path):
        return existing
    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
        for item_el in root.findall("./channel/item"):
            guid_el = item_el.find("guid")
            if guid_el is None or not guid_el.text:
                continue
            enc_el = item_el.find("enclosure")
            existing[guid_el.text.strip()] = {
                "guid": guid_el.text.strip(),
                "title": (item_el.findtext("title") or "").strip(),
                "link": (item_el.findtext("link") or "").strip(),
                "description": item_el.findtext("description") or "",
                "image_url": enc_el.get("url") if enc_el is not None else None,
                "image_type": enc_el.get("type") if enc_el is not None else None,
                "pubDate": (item_el.findtext("pubDate") or "").strip(),
            }
    except Exception as e:
        print(f"Hinweis: Bestehendes XML konnte nicht gelesen werden ({e}).")
    return existing


def build_nhl_daily_schedule_item(now_vienna, guid):
    now_utc = now_vienna.astimezone(timezone.utc)
    cutoff_utc = now_utc + timedelta(hours=24)

    games_found = []
    seen_ids = set()

    for offset_days in (0, 1):
        d_str = (now_vienna + timedelta(days=offset_days)).strftime("%Y-%m-%d")
        data = fetch_json(f"https://api-web.nhle.com/v1/score/{d_str}")
        if not data or "games" not in data:
            continue
        for g in data["games"]:
            gid = g.get("id")
            if gid in seen_ids:
                continue
            st_utc_str = g.get("startTimeUTC")
            dt_vienna = parse_to_vienna_dt(st_utc_str, assume_tz=timezone.utc)
            if not dt_vienna:
                continue
            dt_utc = dt_vienna.astimezone(timezone.utc)
            if now_utc <= dt_utc <= cutoff_utc:
                seen_ids.add(gid)
                away = g.get("awayTeam", {}).get("abbrev", "AWY")
                home = g.get("homeTeam", {}).get("abbrev", "HOM")
                games_found.append((dt_vienna, f"{dt_vienna.strftime('%H:%M')} · {away} @ {home}"))

    games_found.sort(key=lambda x: x[0])

    if not games_found:
        return None

    lines = [line for _, line in games_found]
    desc = "<br>".join(lines)
    sort_iso = now_vienna.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "guid": guid,
        "title": "Heutige NHL-Spiele",
        "link": "https://www.nhl.com/scores",
        "description": desc,
        "image_url": "https://assets.nhle.com/logos/nhl/svg/NHL_light.svg",
        "image_type": "image/svg+xml",
        "pubDate": format_datetime(now_vienna.astimezone(timezone.utc)),
        "sort_date": sort_iso,
    }


def build_icehl_daily_schedule_item(now_vienna, guid, icehl_cfg, root_cfg):
    now_utc = now_vienna.astimezone(timezone.utc)
    cutoff_utc = now_utc + timedelta(hours=24)

    year = get_icehl_season_start_year()
    base_s3 = "https://s3.eu-west-1.amazonaws.com/icehl.hokejovyzapis.cz"
    raw_data = fetch_json(f"{base_s3}/league-matches/{year}/1.json")
    if not raw_data:
        return None

    matches = raw_data if isinstance(raw_data, list) else raw_data.get("matches", [])
    team_map = icehl_cfg.get("team_map") or root_cfg.get("team_map") or {}
    default_logo = str(icehl_cfg.get("default_logo") or "").strip() or None
    raw_stars = icehl_cfg.get("star_teams") or root_cfg.get("star_teams") or []
    star_teams = {str(s).upper().strip() for s in raw_stars}

    games_found = []
    for m in matches:
        if is_icehl_finished(m):
            continue
        sdate = str(first_val(m, ["start_date", "date"], "")).strip()
        if not sdate:
            continue
        dt_vienna = parse_to_vienna_dt(sdate, assume_tz=VIENNA_TZ)
        if not dt_vienna:
            continue
        dt_utc = dt_vienna.astimezone(timezone.utc)
        if now_utc <= dt_utc <= cutoff_utc:
            home_obj = m.get("home") if isinstance(m.get("home"), dict) else {}
            guest_obj = m.get("guest") if isinstance(m.get("guest"), dict) else {}
            home_code = resolve_icehl_team_code(home_obj, team_map)
            guest_code = resolve_icehl_team_code(guest_obj, team_map)
            star_mark = " ★" if (home_code.upper() in star_teams or guest_code.upper() in star_teams) else ""
            games_found.append(
                (dt_vienna, f"{dt_vienna.strftime('%H:%M')} · {home_code} - {guest_code}{star_mark}")
            )

    games_found.sort(key=lambda x: x[0])

    if not games_found:
        return None

    lines = [line for _, line in games_found]
    desc = "<br>".join(lines)
    sort_iso = now_vienna.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "guid": guid,
        "title": "Heutige ICE-HL Spiele",
        "link": "https://ice.hockey/saison/gamecenter",
        "description": desc,
        "image_url": default_logo,
        "image_type": guess_image_mime(default_logo),
        "pubDate": format_datetime(now_vienna.astimezone(timezone.utc)),
        "sort_date": sort_iso,
    }


def get_daily_schedule_items(existing_by_guid, icehl_cfg, root_cfg):
    now_vienna = datetime.now(VIENNA_TZ)
    after_trigger = (now_vienna.hour, now_vienna.minute) >= (5, 55)
    today_key = now_vienna.strftime("%Y-%m-%d")

    nhl_guid = f"daily-schedule-nhl-{today_key}"
    icehl_guid = f"daily-schedule-icehl-{today_key}"
    items = []

    # NHL Tagesüberblick
    if nhl_guid in existing_by_guid:
        kept = dict(existing_by_guid[nhl_guid])
        kept["sort_date"] = f"{today_key}T05:55:00Z"
        items.append(kept)
    elif after_trigger:
        nhl_item = build_nhl_daily_schedule_item(now_vienna, nhl_guid)
        if nhl_item:
            print(f"Tagesüberblick erstellt: {nhl_item['title']}")
            items.append(nhl_item)

    # ICEHL Tagesüberblick
    if icehl_guid in existing_by_guid:
        kept = dict(existing_by_guid[icehl_guid])
        kept["sort_date"] = f"{today_key}T05:55:00Z"
        items.append(kept)
    elif after_trigger and icehl_cfg:
        icehl_item = build_icehl_daily_schedule_item(now_vienna, icehl_guid, icehl_cfg, root_cfg)
        if icehl_item:
            print(f"Tagesüberblick erstellt: {icehl_item['title']}")
            items.append(icehl_item)

    return items


# ==========================================
# 1. NHL TEAMS
# ==========================================
def get_team_items(team_cfg, lookback):
    abbrev = team_cfg["abbrev"]
    url = f"https://api-web.nhle.com/v1/club-schedule-season/{abbrev}/now"
    sched = fetch_json(url)
    if not sched or "games" not in sched:
        return []

    finished = [
        g for g in sched["games"]
        if g.get("gameType") in (2, 3)
        and g.get("gameState") in ("OFF", "FINAL")
    ]
    finished.sort(
        key=lambda x: x.get("startTimeUTC") or x.get("gameDate", ""),
        reverse=True
    )

    items = []
    for g in finished[:lookback]:
        gid = g["id"]
        gdate = g["gameDate"]
        sort_ts = g.get("startTimeUTC") or gdate
        away = g["awayTeam"]
        home = g["homeTeam"]
        a_abbr = away["abbrev"]
        h_abbr = home["abbrev"]
        a_score = int(away.get("score", 0))
        h_score = int(home.get("score", 0))
        score_str = f"{a_abbr} - {h_abbr} {a_score}:{h_score}"

        outcome = g.get("gameOutcome", {})
        ptype = outcome.get("lastPeriodType", "REG")
        suffix = f" ({ptype})" if ptype and ptype != "REG" else ""

        base_svg = "https://assets.nhle.com/logos/nhl/svg"
        away_logo = away.get("logo", f"{base_svg}/{a_abbr}_light.svg")
        home_logo = home.get("logo", f"{base_svg}/{h_abbr}_light.svg")
        winner_logo = away_logo if a_score > h_score else home_logo

        desc = (
            f'<p><img src="{away_logo}" height="48" alt="{a_abbr}"> '
            f'<img src="{home_logo}" height="48" alt="{h_abbr}"></p>'
            f"<b>NHL Endergebnis ({gdate}):</b> "
            f"{score_str}{suffix}<br>Spiel-ID: {gid}"
        )

        items.append({
            "guid": f"nhl-team-{gid}-{abbrev}",
            "title": f"[NHL ★] {score_str}{suffix}",
            "link": f"https://www.nhl.com/gamecenter/{gid}",
            "description": desc,
            "image_url": winner_logo,
            "image_type": guess_image_mime(winner_logo),
            "pubDate": format_rss_date(sort_ts),
            "sort_date": sort_ts
        })
    return items


# ==========================================
# 2. NHL SPIELER
# ==========================================
def get_player_items(player_cfg, lookback):
    pid = player_cfg["id"]
    name = player_cfg["name"]
    url = f"https://api-web.nhle.com/v1/player/{pid}/game-log/now"
    log_data = fetch_json(url)
    if not log_data or "gameLog" not in log_data:
        return []

    season = log_data.get("seasonId", "")

    items = []
    for g in log_data["gameLog"][:lookback]:
        gid = g["gameId"]
        gdate = g["gameDate"]
        box_url = f"https://api-web.nhle.com/v1/gamecenter/{gid}/boxscore"
        box = fetch_json(box_url)

        if not box or box.get("gameState") not in ("OFF", "FINAL"):
            continue

        sort_ts = box.get("startTimeUTC") or gdate
        away = box["awayTeam"]
        home = box["homeTeam"]
        a_abbr = away["abbrev"]
        h_abbr = home["abbrev"]
        score_str = f"{a_abbr} - {h_abbr} {away['score']}:{home['score']}"
        home_road = "vs" if g.get("homeRoadFlag") == "H" else "@"
        t_abbr = g.get("teamAbbrev")
        opp = g.get("opponentAbbrev")

        if season:
            headshot = f"https://assets.nhle.com/mugs/nhl/{season}/{t_abbr}/{pid}.png"
        else:
            headshot = f"https://cms.nhl.bamgrid.com/images/headshots/current/168x168/{pid}.jpg"

        goals = g.get("goals", 0)
        assists = g.get("assists", 0)
        points = g.get("points", 0)
        pm = g.get("plusMinus", 0)
        pm_str = f"+{pm}" if pm > 0 else str(pm)
        shots = g.get("shots", 0)
        toi = g.get("toi", "00:00")

        title = (
            f"{name}: {goals}G, {assists}A ({points} Pkt) | "
            f"{t_abbr} {home_road} {opp} ({score_str})"
        )
        desc = (
            f'<p><img src="{headshot}" width="96" alt="{name}"></p>'
            f"<b>Endergebnis ({gdate}):</b> {score_str}<br>"
            f"<b>{name}:</b> {goals} Tore, {assists} Assists, {points} Punkte<br>"
            f"<b>Details:</b> +/- {pm_str} | Schüsse: {shots} | Eiszeit: {toi}"
        )

        items.append({
            "guid": f"nhl-player-{gid}-{pid}",
            "title": title,
            "link": f"https://www.nhl.com/gamecenter/{gid}",
            "description": desc,
            "image_url": headshot,
            "image_type": "image/png",
            "pubDate": format_rss_date(sort_ts),
            "sort_date": sort_ts
        })
    return items


# ==========================================
# 3. WIN2DAY ICE HOCKEY LEAGUE (ICEHL)
# ==========================================
def get_icehl_season_start_year():
    now = datetime.now(timezone.utc)
    return now.year if now.month >= 8 else now.year - 1


def is_icehl_finished(m):
    st = str(m.get("status", "")).upper()
    return st in ("K", "AFTER_MATCH", "FINAL", "FINISHED")


def first_val(d, keys, default=None):
    if not isinstance(d, dict):
        return default
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return default


def resolve_icehl_team_code(team_obj, team_map):
    if not isinstance(team_obj, dict):
        return "UNK"

    candidates = [
        str(team_obj.get("name", "")).strip(),
        str(team_obj.get("full_name", "")).strip(),
        str(team_obj.get("short_name", "")).strip(),
        str(team_obj.get("shortcut", "")).strip(),
    ]
    combined = " ".join(c for c in candidates if c)
    norm_combined = combined.lower().replace("-", " ")

    for pattern, mapped_code in team_map.items():
        norm_pat = str(pattern).lower().replace("-", " ").strip()
        if norm_pat and norm_pat in norm_combined:
            return str(mapped_code).strip()

    api_short = str(
        first_val(team_obj, ["shortcut", "short_name", "abbrev", "code"], "")
    ).strip()
    full_name = candidates[0]
    print(f"ICEHL Mapping-Hinweis: '{full_name}' (API: '{api_short}') nicht in team_map gefunden.")
    if api_short:
        return api_short
    return full_name[:3].upper() if full_name else "UNK"


def resolve_icehl_team_logo(team_obj, mapped_name, logo_map):
    base_s3 = "https://s3.eu-west-1.amazonaws.com/icehl.hokejovyzapis.cz"

    for key, url in logo_map.items():
        if str(key).strip().lower() == mapped_name.strip().lower():
            clean_url = str(url).strip()
            if clean_url and url_exists(clean_url):
                return clean_url

    if isinstance(team_obj, dict):
        raw_logo = first_val(
            team_obj, ["logo", "image", "logo_url", "img", "icon"], ""
        )
        if isinstance(raw_logo, dict):
            raw_logo = first_val(raw_logo, ["url", "src", "path"], "")
        raw_logo = str(raw_logo).strip()
        if raw_logo:
            full_url = (
                raw_logo
                if raw_logo.startswith(("http://", "https://"))
                else f"https:{raw_logo}"
                if raw_logo.startswith("//")
                else f"{base_s3}/{raw_logo.lstrip('/')}"
            )
            if url_exists(full_url):
                return full_url

        api_short = str(
            first_val(team_obj, ["shortcut", "short_name", "abbrev", "code"], "")
        ).strip().upper()
        if api_short:
            candidate = f"https://ice.hockey/images/logos/teams/{api_short}.svg"
            if url_exists(candidate):
                return candidate

    return None


def parse_icehl_match(m, team_map, logo_map):
    home_obj = m.get("home") if isinstance(m.get("home"), dict) else {}
    guest_obj = m.get("guest") if isinstance(m.get("guest"), dict) else {}

    home_code = resolve_icehl_team_code(home_obj, team_map)
    guest_code = resolve_icehl_team_code(guest_obj, team_map)

    home_logo = resolve_icehl_team_logo(home_obj, home_code, logo_map)
    guest_logo = resolve_icehl_team_logo(guest_obj, guest_code, logo_map)

    res = m.get("results") if isinstance(m.get("results"), dict) else {}
    sc_dict = res.get("score") if isinstance(res.get("score"), dict) else {}
    fin_dict = sc_dict.get("final") if isinstance(sc_dict.get("final"), dict) else sc_dict

    sh = int(first_val(fin_dict, ["score_home", "home", "home_score"], 0))
    sg = int(first_val(fin_dict, ["score_guest", "guest", "visitor", "guest_score"], 0))

    suffix = ""
    if m.get("shooting") or res.get("shooting"):
        suffix = " n.P."
    elif m.get("extra_time") or res.get("extra_time"):
        suffix = " n.V."

    parts = []
    for pk in ("first_period", "second_period", "third_period"):
        p_item = sc_dict.get(pk)
        if isinstance(p_item, dict):
            ph = first_val(p_item, ["score_home", "home"], 0)
            pg = first_val(p_item, ["score_guest", "guest"], 0)
            parts.append(f"{ph}:{pg}")

    ot_item = sc_dict.get("overtime")
    if isinstance(ot_item, dict) and res.get("extra_time") and not res.get("shooting"):
        oh = first_val(ot_item, ["score_home", "home"], 0)
        og = first_val(ot_item, ["score_guest", "guest"], 0)
        if oh or og:
            parts.append(f"OT {oh}:{og}")

    headline = f"{home_code} - {guest_code} {sh}:{sg}{suffix}"
    periods_str = ", ".join(parts) if len(parts) >= 3 else ""
    return home_code, guest_code, headline, periods_str, home_logo, guest_logo


def get_icehl_items(icehl_cfg, root_cfg):
    if not icehl_cfg:
        return []

    year = get_icehl_season_start_year()
    base_s3 = "https://s3.eu-west-1.amazonaws.com/icehl.hokejovyzapis.cz"
    url = f"{base_s3}/league-matches/{year}/1.json"
    raw_data = fetch_json(url)
    if not raw_data:
        return []

    if isinstance(raw_data, list):
        matches = raw_data
    elif isinstance(raw_data, dict):
        matches = raw_data.get("matches", [])
    else:
        return []

    finished = [m for m in matches if is_icehl_finished(m)]
    finished.sort(
        key=lambda x: str(first_val(x, ["start_date", "date"], "")),
        reverse=True
    )
    print(f"ICEHL: {len(matches)} Spiele geladen, {len(finished)} beendet.")

    all_lookback = icehl_cfg.get("lookback_all_games", 10)
    team_map = icehl_cfg.get("team_map") or root_cfg.get("team_map") or {}
    logo_map = icehl_cfg.get("logo_map") or root_cfg.get("logo_map") or {}
    default_logo = str(icehl_cfg.get("default_logo") or "").strip() or None
    raw_stars = icehl_cfg.get("star_teams") or root_cfg.get("star_teams") or []
    star_teams = {str(s).upper().strip() for s in raw_stars}

    items = []
    for m in finished[:all_lookback]:
        mid = first_val(m, ["id", "match_id"], "0")
        sdate = str(first_val(m, ["start_date", "date"], "2026-01-01"))

        home_code, guest_code, headline, periods_str, home_logo, guest_logo = parse_icehl_match(
            m, team_map, logo_map
        )

        home_is_star = home_code.upper() in star_teams
        guest_is_star = guest_code.upper() in star_teams
        is_star = home_is_star or guest_is_star
        tag = "[ICEHL ★]" if is_star else "[ICEHL]"

        if home_is_star:
            final_logo = home_logo or default_logo
        elif guest_is_star:
            final_logo = guest_logo or default_logo
        else:
            final_logo = default_logo

        stats_url = f"https://www.ice.hockey/stats/spielstats?gameId={mid}"
        desc = f"Drittel: {periods_str}" if periods_str else ""

        items.append({
            "guid": f"icehl-game-{mid}",
            "title": f"{tag} {headline}",
            "link": stats_url,
            "description": desc,
            "image_url": final_logo,
            "image_type": guess_image_mime(final_logo),
            "pubDate": format_rss_date(sdate),
            "sort_date": sdate
        })

    return items


# ==========================================
# 4. ELITEPROSPECTS TRANSFERS & RUMORS
# ==========================================
def strip_tags(raw_html):
    text = re.sub(r"<[^>]+>", " ", raw_html)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def get_eliteprospects_items(ep_cfg):
    if not ep_cfg:
        return []

    lookback = ep_cfg.get("lookback_transfers", 8)
    teams = ep_cfg.get("teams", [])
    items = []

    for t in teams:
        tid = t["id"]
        slug = t.get("slug", "team")
        t_name = t.get("name", slug)
        t_logo = t.get("logo")
        page_url = f"https://www.eliteprospects.com/team/{tid}/{slug}/transfers"

        raw_html = fetch_html(page_url)
        if not raw_html:
            continue

        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", raw_html, flags=re.S | re.I)
        team_entries = []

        for row in rows:
            cells = re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S | re.I)
            if len(cells) < 4:
                continue

            date_txt = strip_tags(cells[0])
            m_date = re.search(r"(\d{2})/(\d{2})/(\d{4})", date_txt)
            if not m_date:
                continue

            mm, dd, yyyy = m_date.groups()
            iso_date = f"{yyyy}-{mm}-{dd}"

            status_txt = strip_tags(cells[1])
            player_txt = strip_tags(cells[2])
            club_txt = strip_tags(cells[3])

            if not player_txt or player_txt.lower() == "player":
                continue

            m_link = re.search(r'href="(/player/[^"]+)"', cells[2], flags=re.I)
            item_link = (
                f"https://www.eliteprospects.com{m_link.group(1)}"
                if m_link else page_url
            )

            st_lower = status_txt.lower()
            is_rumor = "rumour" in st_lower or "rumor" in st_lower
            prefix = "[EP Rumor ★]" if is_rumor else "[EP Transfer ★]"

            if "extension" in st_lower:
                headline = f"{prefix} {t_name}: Verlängerung {player_txt}"
            elif "loan" in st_lower:
                headline = f"{prefix} {t_name}: Leihe {player_txt} ({club_txt})"
            else:
                headline = f"{prefix} {t_name}: {player_txt} ({status_txt} · {club_txt})"

            slug_guid = re.sub(
                r"[^a-z0-9]+", "-", f"{player_txt}-{status_txt}-{club_txt}".lower()
            ).strip("-")
            desc = (
                f"<b>Team:</b> {t_name}<br>"
                f"<b>Spieler:</b> {player_txt}<br>"
                f"<b>Status:</b> {status_txt}<br>"
                f"<b>Club / Details:</b> {club_txt}<br>"
                f"<b>Datum:</b> {dd}.{mm}.{yyyy}"
            )

            team_entries.append({
                "guid": f"ep-{tid}-{iso_date}-{slug_guid}",
                "title": headline,
                "link": item_link,
                "description": desc,
                "image_url": t_logo,
                "image_type": guess_image_mime(t_logo),
                "pubDate": format_rss_date(iso_date),
                "sort_date": iso_date
            })

        team_entries.sort(key=lambda x: x["sort_date"], reverse=True)
        print(f"EliteProspects ({t_name}): {len(team_entries)} Transfers/Rumors geparst.")
        items.extend(team_entries[:lookback])

    return items


# ==========================================
# 5. RSS-FEED GENERIEREN & SPEICHERN
# ==========================================
def build_rss_feed(config_path="config.yml"):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    full_cfg_path = os.path.join(base_dir, config_path)

    with open(full_cfg_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    out_path = os.path.join(base_dir, cfg["output_file"])
    existing_by_guid = load_existing_items_by_guid(out_path)
    lookback = cfg.get("lookback_games", 3)

    all_items = []
    all_items.extend(get_daily_schedule_items(existing_by_guid, cfg.get("icehl", {}), cfg))

    for team in cfg.get("teams", []):
        all_items.extend(get_team_items(team, lookback))
    for player in cfg.get("players", []):
        all_items.extend(get_player_items(player, lookback))
    if "icehl" in cfg:
        all_items.extend(get_icehl_items(cfg["icehl"], cfg))
    if "eliteprospects" in cfg:
        all_items.extend(get_eliteprospects_items(cfg["eliteprospects"]))

    seen = set()
    unique_items = []
    for item in sorted(all_items, key=lambda x: x["sort_date"], reverse=True):
        if item["guid"] not in seen:
            seen.add(item["guid"])
            unique_items.append(item)

    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Sports Custom Tracker (NHL & ICEHL)"
    ET.SubElement(channel, "link").text = "https://www.nhl.com"
    ET.SubElement(channel, "description").text = "Post-Game Ergebnisse, Spieler-Stats, Transfers und Tagesüberblick"

    fallback_date = format_rss_date("2026-01-01")
    latest_pub = unique_items[0]["pubDate"] if unique_items else fallback_date
    ET.SubElement(channel, "lastBuildDate").text = latest_pub

    for entry in unique_items:
        item_el = ET.SubElement(channel, "item")
        ET.SubElement(item_el, "title").text = entry["title"]
        ET.SubElement(item_el, "link").text = entry["link"]
        guid_el = ET.SubElement(item_el, "guid", isPermaLink="false")
        guid_el.text = entry["guid"]
        ET.SubElement(item_el, "pubDate").text = entry["pubDate"]
        ET.SubElement(item_el, "description").text = entry["description"]
        if entry.get("image_url"):
            ET.SubElement(
                item_el,
                "enclosure",
                url=entry["image_url"],
                type=entry["image_type"],
                length="0"
            )

    ET.indent(rss, space="  ")
    new_xml_str = ET.tostring(rss, encoding="unicode", xml_declaration=True) + "\n"

    if os.path.exists(out_path):
        with open(out_path, "r", encoding="utf-8") as f:
            old_xml_str = f.read()
        if old_xml_str == new_xml_str:
            print("Keine neuen Ergebnisse. XML-Datei bleibt unverändert.")
            return

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(new_xml_str)
    print(f"Update! {len(unique_items)} Einträge neu in '{out_path}' geschrieben.")


if __name__ == "__main__":
    build_rss_feed("config.yml")
