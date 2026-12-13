import urllib.request
import json
import yaml
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime


def fetch_json(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"Fehler beim Abruf von {url}: {e}")
        return None


def url_exists(url):
    if not url:
        return False
    try:
        req = urllib.request.Request(
            url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib.request.urlopen(req, timeout=6) as resp:
            return resp.status == 200
    except Exception:
        return False


def format_rss_date(date_str):
    clean_date = str(date_str).split(" ")[0].split("T")[0]
    dt = datetime.strptime(clean_date, "%Y-%m-%d")
    dt = dt.replace(hour=12, tzinfo=timezone.utc)
    return format_datetime(dt)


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
    finished.sort(key=lambda x: x.get("gameDate", ""), reverse=True)

    items = []
    for g in finished[:lookback]:
        gid = g["id"]
        gdate = g["gameDate"]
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
            "pubDate": format_rss_date(gdate),
            "sort_date": gdate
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
            "pubDate": format_rss_date(gdate),
            "sort_date": gdate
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

    # 1. Explizite URLs aus deiner config.yml (mit Erreichbarkeits-Check)
    for key, url in logo_map.items():
        if str(key).strip().lower() == mapped_name.strip().lower():
            clean_url = str(url).strip()
            if clean_url and url_exists(clean_url):
                return clean_url

    # 2. Direktes Logo-Feld aus dem ICEHL-JSON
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

        # 3. Fallback über API-Kürzel auf ice.hockey/images/logos/teams/<SHORTCUT>.svg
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
        gdate = sdate.split(" ")[0].split("T")[0]

        home_code, guest_code, headline, periods_str, home_logo, guest_logo = parse_icehl_match(
            m, team_map, logo_map
        )

        home_is_star = home_code.upper() in star_teams
        guest_is_star = guest_code.upper() in star_teams
        is_star = home_is_star or guest_is_star
        tag = "[ICEHL ★]" if is_star else "[ICEHL]"

        # Star-Team-Spiele (z. B. Black Wings) erhalten immer das Logo des Star-Teams;
        # alle anderen ICEHL-Spiele erhalten das ICEHL-Ligalogo (default_logo).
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
            "pubDate": format_rss_date(gdate),
            "sort_date": sdate
        })

    return items


# ==========================================
# 4. ATP & WTA TENNIS (NUR ESPN)
# ==========================================
def get_tennis_items(tennis_cfg):
    if not tennis_cfg:
        return []

    tours = [t.lower() for t in tennis_cfg.get("tours", ["atp", "wta"])]
    tracked = [p.lower() for p in tennis_cfg.get("players", [])]
    include_late = tennis_cfg.get("include_late_rounds_all", False)
    late_kws = ("quarterfinal", "semifinal", "final")

    items = []
    for tour in tours:
        url = f"https://site.api.espn.com/apis/site/v2/sports/tennis/{tour}/scoreboard"
        data = fetch_json(url)
        if not data or "events" not in data:
            continue

        tour_label = tour.upper()

        for event in data["events"]:
            t_name = event.get("name", tour_label)
            for grouping in event.get("groupings", []):
                for comp in grouping.get("competitions", []):
                    st = comp.get("status", {}).get("type", {})
                    if not st.get("completed", False):
                        continue

                    comps = comp.get("competitors", [])
                    if len(comps) < 2:
                        continue

                    comps.sort(key=lambda c: not c.get("winner", False))
                    p1, p2 = comps[0], comps[1]

                    a1 = p1.get("athlete", {})
                    a2 = p2.get("athlete", {})
                    name1 = a1.get("displayName", "Player 1")
                    name2 = a2.get("displayName", "Player 2")
                    r_name = comp.get("round", {}).get("displayName", "")

                    is_tracked = any(
                        tp in name1.lower() or tp in name2.lower()
                        for tp in tracked
                    )
                    is_late = include_late and any(
                        kw in r_name.lower() for kw in late_kws
                    )

                    if not (is_tracked or is_late):
                        continue

                    sets1 = p1.get("linescores", [])
                    sets2 = p2.get("linescores", [])
                    set_strs = []
                    for s1, s2 in zip(sets1, sets2):
                        v1 = int(s1.get("value", 0))
                        v2 = int(s2.get("value", 0))
                        tb1 = s1.get("tiebreak")
                        tb2 = s2.get("tiebreak")
                        if tb1 is not None and v1 < v2:
                            set_strs.append(f"{v1}({tb1}):{v2}")
                        elif tb2 is not None and v2 < v1:
                            set_strs.append(f"{v1}:{v2}({tb2})")
                        else:
                            set_strs.append(f"{v1}:{v2}")
                    score_line = ", ".join(set_strs)

                    img1 = a1.get("headshot", {}).get("href")
                    img2 = a2.get("headshot", {}).get("href")
                    p1_tracked = any(tp in name1.lower() for tp in tracked)
                    p2_tracked = any(tp in name2.lower() for tp in tracked)
                    hero_img = img2 if (p2_tracked and not p1_tracked) else img1

                    match_id = comp.get("id", f"{name1}-{name2}")
                    raw_date = comp.get("date", event.get("date", ""))
                    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    gdate = raw_date.split("T")[0] if "T" in raw_date else today_str
                    default_link = f"https://www.espn.com/tennis/scoreboard/_/tour/{tour}"
                    links = comp.get("links", [{}])
                    match_link = links[0].get("href", default_link) if links else default_link

                    imgs_html = ""
                    if img1:
                        imgs_html += f'<img src="{img1}" width="80" alt="{name1}"> '
                    if img2:
                        imgs_html += f'<img src="{img2}" width="80" alt="{name2}">'
                    if imgs_html:
                        imgs_html = f"<p>{imgs_html}</p>"

                    r_prefix = f"{r_name} – " if r_name else ""
                    title = f"[{tour_label}] {t_name}: {name1} def. {name2} ({score_line})"
                    desc = (
                        f"{imgs_html}"
                        f"<b>{t_name}</b> ({r_prefix}{gdate})<br>"
                        f"<b>Sieger:</b> {name1} vs. {name2}<br>"
                        f"<b>Ergebnis:</b> {score_line}"
                    )

                    items.append({
                        "guid": f"tennis-{tour}-{match_id}",
                        "title": title,
                        "link": match_link,
                        "description": desc,
                        "image_url": hero_img,
                        "image_type": "image/png" if hero_img else None,
                        "pubDate": format_rss_date(gdate),
                        "sort_date": gdate
                    })

    return items


# ==========================================
# 5. RSS-FEED GENERIEREN & SPEICHERN
# ==========================================
def build_rss_feed(config_path="config.yml"):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    full_cfg_path = os.path.join(base_dir, config_path)

    with open(full_cfg_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    lookback = cfg.get("lookback_games", 3)

    all_items = []
    for team in cfg.get("teams", []):
        all_items.extend(get_team_items(team, lookback))
    for player in cfg.get("players", []):
        all_items.extend(get_player_items(player, lookback))
    if "icehl" in cfg:
        all_items.extend(get_icehl_items(cfg["icehl"], cfg))
    if "tennis" in cfg:
        all_items.extend(get_tennis_items(cfg["tennis"]))

    seen = set()
    unique_items = []
    for item in sorted(all_items, key=lambda x: x["sort_date"], reverse=True):
        if item["guid"] not in seen:
            seen.add(item["guid"])
            unique_items.append(item)

    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Sports Custom Tracker (NHL, ICEHL & Tennis)"
    ET.SubElement(channel, "link").text = "https://www.nhl.com"
    ET.SubElement(channel, "description").text = "Post-Game Ergebnisse und Spieler-Stats"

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

    out_path = os.path.join(base_dir, cfg["output_file"])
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
