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
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"Fehler beim Abruf von {url}: {e}")
        return None

def format_rss_date(date_str):
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(hour=12, tzinfo=timezone.utc)
    return format_datetime(dt)

def get_team_items(team_cfg, lookback):
    abbrev = team_cfg["abbrev"]
    name = team_cfg["name"]
    # "/now" lädt automatisch die aktuell laufende Saison inkl. Playoffs
    url = f"https://api-web.nhle.com/v1/club-schedule-season/{abbrev}/now"
    sched = fetch_json(url)
    if not sched or "games" not in sched:
        return []

    # gameType 2 = Regular Season, 3 = Playoffs (1 = Preseason wird ignoriert)
    finished = [
        g for g in sched["games"]
        if g.get("gameType") in (2, 3) and g.get("gameState") in ("OFF", "FINAL")
    ]
    finished.sort(key=lambda x: x.get("gameDate", ""), reverse=True)

    items = []
    for g in finished[:lookback]:
        gid = g["id"]
        gdate = g["gameDate"]
        away = g["awayTeam"]
        home = g["homeTeam"]
        score_str = f"{away['abbrev']} {away['score']} : {home['score']} {home['abbrev']}"
        
        period_type = g.get("gameOutcome", {}).get("lastPeriodType", "REG")
        suffix = f" ({period_type})" if period_type and period_type != "REG" else ""
        stage_tag = " [Playoffs]" if g.get("gameType") == 3 else ""
        
        team_logo = f"https://assets.nhle.com/logos/nhl/svg/{abbrev}_light.svg"
        away_logo = away.get("logo", f"https://assets.nhle.com/logos/nhl/svg/{away['abbrev']}_light.svg")
        home_logo = home.get("logo", f"https://assets.nhle.com/logos/nhl/svg/{home['abbrev']}_light.svg")

        desc = (
            f'<p><img src="{away_logo}" height="48" alt="{away["abbrev"]}"> '
            f'<img src="{home_logo}" height="48" alt="{home["abbrev"]}"></p>'
            f"<b>Endergebnis ({gdate}){stage_tag}:</b> {score_str}{suffix}<br>Spiel-ID: {gid}"
        )

        items.append({
            "guid": f"nhl-team-{gid}-{abbrev}",
            "title": f"[Team]{stage_tag} {name}: {score_str}{suffix}",
            "link": f"https://www.nhl.com/gamecenter/{gid}",
            "description": desc,
            "image_url": team_logo,
            "image_type": "image/svg+xml",
            "pubDate": format_rss_date(gdate),
            "sort_date": gdate
        })
    return items

def get_player_items(player_cfg, lookback):
    pid = player_cfg["id"]
    name = player_cfg["name"]
    # "/now" springt automatisch auf die aktuelle Saison & aktive Phase (Regular Season / Playoffs)
    url = f"https://api-web.nhle.com/v1/player/{pid}/game-log/now"
    log_data = fetch_json(url)
    if not log_data or "gameLog" not in log_data:
        return []

    current_season = log_data.get("seasonId", "")
    stage_tag = " [Playoffs]" if log_data.get("gameTypeId") == 3 else ""

    items = []
    for g in log_data["gameLog"][:lookback]:
        gid = g["gameId"]
        gdate = g["gameDate"]
        box = fetch_json(f"https://api-web.nhle.com/v1/gamecenter/{gid}/boxscore")
        
        if not box or box.get("gameState") not in ("OFF", "FINAL"):
            continue

        away = box["awayTeam"]
        home = box["homeTeam"]
        score_str = f"{away['abbrev']} {away['score']} : {home['score']} {home['abbrev']}"
        home_road = "vs" if g.get("homeRoadFlag") == "H" else "@"
        team_abbr = g.get("teamAbbrev")
        
        if current_season:
            headshot_url = f"https://assets.nhle.com/mugs/nhl/{current_season}/{team_abbr}/{pid}.png"
        else:
            headshot_url = f"https://cms.nhl.bamgrid.com/images/headshots/current/168x168/{pid}.jpg"
        
        goals = g.get("goals", 0)
        assists = g.get("assists", 0)
        points = g.get("points", 0)
        pm = g.get("plusMinus", 0)
        pm_str = f"+{pm}" if pm > 0 else str(pm)
        shots = g.get("shots", 0)
        toi = g.get("toi", "00:00")

        title = (
            f"[Spieler]{stage_tag} {name}: {goals}G, {assists}A ({points} Pkt) | "
            f"{team_abbr} {home_road} {g.get('opponentAbbrev')} ({score_str})"
        )
        desc = (
            f'<p><img src="{headshot_url}" width="96" alt="{name}"></p>'
            f"<b>Endergebnis ({gdate}){stage_tag}:</b> {score_str}<br>"
            f"<b>{name}:</b> {goals} Tore, {assists} Assists, {points} Punkte<br>"
            f"<b>Details:</b> +/- {pm_str} | Schüsse: {shots} | Eiszeit (TOI): {toi}"
        )

        items.append({
            "guid": f"nhl-player-{gid}-{pid}",
            "title": title,
            "link": f"https://www.nhl.com/gamecenter/{gid}",
            "description": desc,
            "image_url": headshot_url,
            "image_type": "image/png",
            "pubDate": format_rss_date(gdate),
            "sort_date": gdate
        })
    return items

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

    seen = set()
    unique_items = []
    for item in sorted(all_items, key=lambda x: x["sort_date"], reverse=True):
        if item["guid"] not in seen:
            seen.add(item["guid"])
            unique_items.append(item)

    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "NHL Custom Tracker (Teams & Spieler)"
    ET.SubElement(channel, "link").text = "https://www.nhl.com"
    ET.SubElement(channel, "description").text = "Post-Game Ergebnisse und Spieler-Stats"
    
    latest_pub_date = unique_items[0]["pubDate"] if unique_items else format_rss_date("2026-01-01")
    ET.SubElement(channel, "lastBuildDate").text = latest_pub_date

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
            print("Keine neuen Spiele beendet. XML-Datei bleibt unverändert.")
            return

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(new_xml_str)
    print(f"Update! {len(unique_items)} Einträge neu in '{out_path}' geschrieben.")

if __name__ == "__main__":
    build_rss_feed("config.yml")
