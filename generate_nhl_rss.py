import urllib.request
import json
import yaml
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from collections import defaultdict


def fetch_json(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"Fehler beim Abruf von {url}: {e}")
        return None


def format_rss_date(date_str):
    clean_date = str(date_str).split(" ")[0].split("T")[0]
    dt = datetime.strptime(clean_date, "%Y-%m-%d")
    dt = dt.replace(hour=12, tzinfo=timezone.utc)
    return format_datetime(dt)


# ==========================================
# 1. NHL TEAMS
# ==========================================
def get_team_items(team_cfg, lookback):
    abbrev = team_cfg["abbrev"]
    name = team_cfg["name"]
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
        score_str = f"{a_abbr} {away['score']} : {home['score']} {h_abbr}"

        outcome = g.get("gameOutcome", {})
        ptype = outcome.get("lastPeriodType", "REG")
        suffix = f" ({ptype})" if ptype and ptype != "REG" else ""
        stage = " [Playoffs]" if g.get("gameType") == 3 else ""

        base_svg = "https://assets.nhle.com/logos/nhl/svg"
        team_logo = f"{base_svg}/{abbrev}_light.svg"
        away_logo = away.get("logo", f"{base_svg}/{a_abbr}_light.svg")
        home_logo = home.get("logo", f"{base_svg}/{h_abbr}_light.svg")

        desc = (
            f'<p><img src="{away_logo}" height="48" alt="{a_abbr}"> '
            f'<img src="{home_logo}" height="48" alt="{h_abbr}"></p>'
            f"<b>NHL Endergebnis ({gdate}){stage}:</b> "
            f"{score_str}{suffix}<br>Spiel-ID: {gid}"
        )

        items.append({
            "guid": f"nhl-team-{gid}-{abbrev}",
            "title": f"[NHL Team]{stage} {name}: {score_str}{suffix}",
            "link": f"https://www.nhl.com/gamecenter/{gid}",
            "description": desc,
            "image_url": team_logo,
            "image_type": "image/svg+xml",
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
    stage = " [Playoffs]" if log_data.get("gameTypeId") == 3 else ""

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
        score_str = f"{a_abbr} {away['score']} : {home['score']} {h_abbr}"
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
            f"[NHL Spieler]{stage} {name}: {goals}G, {assists}A ({points} Pkt) | "
            f"{t_abbr} {home_road} {opp} ({score_str})"
        )
        desc = (
            f'<p><img src="{headshot}" width="96" alt="{name}"></p>'
            f"<b>Endergebnis ({gdate}){stage}:</b> {score_str}<br>"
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


def extract_team_info(m, side):
    prefixes = ["home"] if side == "home" else ["guest", "visitor", "away"]

    name = None
    shortcut = None
    score = None

    for p in prefixes:
        sub = m.get(p)
        if isinstance(sub, dict):
            name = name or first_val(
                sub, ["name", "full_name", "team_name", "shortcut"]
            )
            shortcut = shortcut or first_val(
                sub, ["shortcut", "short_name", "abbr"]
            )
            if score is None:
                score = first_val(sub, ["score", "goals", "final_score"])

        name = name or first_val(m, [f"{p}_name", f"{p}_team_name"])
        shortcut = shortcut or first_val(m, [f"{p}_shortcut", f"{p}_abbr"])
        if score is None:
            score = first_val(
                m, [f"final_score_{p}", f"score_{p}", f"{p}_score", f"goals_{p}"]
            )

    res = m.get("results")
    if isinstance(res, dict) and score is None:
        for p in prefixes:
            val = first_val(
                res,
                [
                    f"final_score_{p}",
                    f"{p}_final_score",
                    f"score_{p}",
                    f"{p}_score",
                    f"goals_{p}",
                    f"{p}_goals",
                    f"result_{p}",
                    f"{p}_result",
                    p,
                ],
            )
            if isinstance(val, (int, float, str)) and str(val).isdigit():
                score = int(val)
                break
            elif isinstance(val, dict):
                sub_val = first_val(
                    val, ["final", "score", "goals", "total", "value"]
                )
                if sub_val is not None:
                    score = sub_val
                    break

        if score is None:
            sub_keys = ("final_score", "final", "score", "scores", "result", "total")
            for sub_key in sub_keys:
                sub_sc = res.get(sub_key)
                if isinstance(sub_sc, dict):
                    for p in prefixes:
                        val = first_val(
                            sub_sc, [p, f"{p}_score", f"final_{p}", f"goals_{p}"]
                        )
                        if val is not None:
                            score = val
                            break
                if score is not None:
                    break

    label = name or shortcut or ("Home" if side == "home" else "Guest")
    return label, (shortcut or ""), (score if score is not None else 0)


def format_icehl_score_line(m):
    home, _, sh = extract_team_info(m, "home")
    guest, _, sg = extract_team_info(m, "guest")
    res = m.get("results") if isinstance(m.get("results"), dict) else {}

    suffix = ""
    if m.get("shooting") or res.get("shooting") or res.get("shootout"):
        suffix = " n.P."
    elif m.get("extra_time") or res.get("extra_time") or res.get("overtime"):
        suffix = " n.V."

    p1h = first_val(res, ["first_period_score_home", "p1_home"])
    p1g = first_val(
        res, ["first_period_score_guest", "first_period_score_visitor", "p1_guest"]
    )
    p2h = first_val(res, ["second_period_score_home", "p2_home"])
    p2g = first_val(
        res, ["second_period_score_guest", "second_period_score_visitor", "p2_guest"]
    )
    p3h = first_val(res, ["third_period_score_home", "p3_home"])
    p3g = first_val(
        res, ["third_period_score_guest", "third_period_score_visitor", "p3_guest"]
    )

    periods = ""
    if None not in (p1h, p1g, p2h, p2g, p3h, p3g):
        periods = f" ({p1h}:{p1g}, {p2h}:{p2g}, {p3h}:{p3g})"
    elif isinstance(res.get("periods"), list) and len(res["periods"]) >= 3:
        p_parts = []
        for p in res["periods"][:3]:
            if isinstance(p, dict):
                ph = first_val(p, ["home", "home_score", "score_home"], 0)
                pg = first_val(
                    p, ["guest", "visitor", "guest_score", "score_guest"], 0
                )
                p_parts.append(f"{ph}:{pg}")
        if len(p_parts) == 3:
            periods = f" ({', '.join(p_parts)})"

    return f"{home} {sh}:{sg}{suffix} {guest}{periods}"


def get_icehl_items(icehl_cfg):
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
    if finished:
        print("ICEHL results:", json.dumps(finished[0].get("results"), ensure_ascii=False))

    items = []
    team_lookback = icehl_cfg.get("lookback_games", 3)

    # 3a. Ausgewählte ICEHL-Teams (z. B. Black Wings Linz)
    for t_cfg in icehl_cfg.get("teams", []):
        sc = str(t_cfg.get("shortcut", "")).upper()
        t_name = t_cfg["name"]
        team_matches = []
        for m in finished:
            h_lbl, h_sc, _ = extract_team_info(m, "home")
            g_lbl, g_sc, _ = extract_team_info(m, "guest")
            haystack = f"{h_lbl} {h_sc} {g_lbl} {g_sc}".upper()
            if (sc and sc in haystack) or (t_name.upper() in haystack):
                team_matches.append(m)

        for m in team_matches[:team_lookback]:
            mid = first_val(m, ["id", "match_id"], "0")
            sdate = str(first_val(m, ["start_date", "date"], "2026-01-01"))
            gdate = sdate.split(" ")[0].split("T")[0]
            round_str = str(m.get("round", "")).lstrip("\ufeff")
            score_line = format_icehl_score_line(m)

            hl_url = m.get("highlights")
            hl_html = f'<br><a href="{hl_url}">Video-Highlights</a>' if hl_url else ""
            detail_url = f"https://www.ice.hockey/spiele-ergebnisse/spielcenter?gameId={mid}"
            link_url = hl_url if hl_url else detail_url

            items.append({
                "guid": f"icehl-team-{mid}-{sc or 'team'}",
                "title": f"[ICEHL] {t_name}: {score_line}",
                "link": link_url,
                "description": (
                    f"<b>win2day ICE Hockey League – Runde {round_str} ({gdate}):</b><br>"
                    f"{score_line}{hl_html}"
                ),
                "image_url": None,
                "image_type": None,
                "pubDate": format_rss_date(gdate),
                "sort_date": sdate
            })

    # 3b. Komplette ICEHL-Spieltage
    if icehl_cfg.get("include_matchdays", False):
        by_date = defaultdict(list)
        for m in matches:
            sdate = str(first_val(m, ["start_date", "date"], ""))
            d = sdate.split(" ")[0].split("T")[0]
            if d and d != "0000-00-00":
                by_date[d].append(m)

        completed_days = []
        for d in sorted(by_date.keys(), reverse=True):
            day_games = by_date[d]
            done_games = [g for g in day_games if is_icehl_finished(g)]
            if done_games:
                completed_days.append((d, day_games, done_games))

        md_lookback = icehl_cfg.get("lookback_matchdays", 2)
        for d, day_games, done_games in completed_days[:md_lookback]:
            day_games.sort(key=lambda x: str(first_val(x, ["start_date", "date"], "")))
            lines = []
            for g in day_games:
                if is_icehl_finished(g):
                    lines.append(f"• <b>{format_icehl_score_line(g)}</b>")
                else:
                    sd = str(first_val(g, ["start_date", "date"], ""))
                    t_part = sd.split(" ")[1][:5] if " " in sd else ""
                    hn, _, _ = extract_team_info(g, "home")
                    gn, _, _ = extract_team_info(g, "guest")
                    lines.append(f"• {hn} vs. {gn} (ab {t_part})")

            guid = f"icehl-matchday-{d}-{len(done_games)}of{len(day_games)}"
            title = f"[ICEHL Spieltag {d}] Ergebnisse ({len(done_games)}/{len(day_games)} beendet)"
            desc = f"<b>win2day ICE Hockey League – {d}:</b><br><br>" + "<br>".join(lines)

            items.append({
                "guid": guid,
                "title": title,
                "link": "https://www.ice.hockey/spiele-ergebnisse",
                "description": desc,
                "image_url": None,
                "image_type": None,
                "pubDate": format_rss_date(d),
                "sort_date": d
            })

    # 3c. Alle beendeten ICEHL-Spiele einzeln
    if icehl_cfg.get("include_all_games", False):
        all_lookback = icehl_cfg.get("lookback_all_games", 10)
        for m in finished[:all_lookback]:
            mid = first_val(m, ["id", "match_id"], "0")
            sdate = str(first_val(m, ["start_date", "date"], "2026-01-01"))
            gdate = sdate.split(" ")[0].split("T")[0]
            round_str = str(m.get("round", "")).lstrip("\ufeff")
            score_line = format_icehl_score_line(m)

            hl_url = m.get("highlights")
            hl_html = f'<br><a href="{hl_url}">Video-Highlights</a>' if hl_url else ""
            detail_url = f"https://www.ice.hockey/spiele-ergebnisse/spielcenter?gameId={mid}"
            link_url = hl_url if hl_url else detail_url

            items.append({
                "guid": f"icehl-game-{mid}",
                "title": f"[ICEHL] {score_line}",
                "link": link_url,
                "description": (
                    f"<b>win2day ICE Hockey League – Runde {round_str} ({gdate}):</b><br>"
                    f"{score_line}{hl_html}"
                ),
                "image_url": None,
                "image_type": None,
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
        all_items.extend(get_icehl_items(cfg["icehl"]))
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
