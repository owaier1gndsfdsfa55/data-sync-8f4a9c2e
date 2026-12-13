import urllib.request
import json
import yaml
import os
import csv
import io
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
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
    clean_date = date_str.split(" ")[0].split("T")[0]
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


def format_icehl_score_line(m):
    home = m.get("home_name", m.get("home_shortcut", "Home"))
    guest = m.get("guest_name", m.get("guest_shortcut", "Guest"))
    sh = m.get("final_score_home", 0)
    sg = m.get("final_score_guest", 0)

    suffix = ""
    if m.get("shooting"):
        suffix = " n.P."
    elif m.get("extra_time"):
        suffix = " n.V."

    p1h = m.get("first_period_score_home", 0)
    p1g = m.get("first_period_score_guest", 0)
    p2h = m.get("second_period_score_home", 0)
    p2g = m.get("second_period_score_guest", 0)
    p3h = m.get("third_period_score_home", 0)
    p3g = m.get("third_period_score_guest", 0)
    periods = f"({p1h}:{p1g}, {p2h}:{p2g}, {p3h}:{p3g})"
    return f"{home} {sh}:{sg}{suffix} {guest} {periods}"


def get_icehl_items(icehl_cfg):
    if not icehl_cfg:
        return []

    year = get_icehl_season_start_year()
    base_s3 = "https://s3.eu-west-1.amazonaws.com/icehl.hokejovyzapis.cz"
    url = f"{base_s3}/league-matches/{year}/1.json"
    matches = fetch_json(url)
    if not matches or not isinstance(matches, list):
        return []

    finished = [m for m in matches if m.get("status") == "AFTER_MATCH"]
    finished.sort(key=lambda x: x.get("start_date", ""), reverse=True)

    items = []
    team_lookback = icehl_cfg.get("lookback_games", 3)

    for t_cfg in icehl_cfg.get("teams", []):
        sc = t_cfg["shortcut"].upper()
        t_name = t_cfg["name"]
        team_matches = [
            m for m in finished
            if m.get("home_shortcut", "").upper() == sc
            or m.get("guest_shortcut", "").upper() == sc
        ]
        for m in team_matches[:team_lookback]:
            mid = m["match_id"]
            gdate = m["start_date"].split(" ")[0]
            round_str = str(m.get("round", "")).lstrip("\ufeff")
            score_line = format_icehl_score_line(m)

            hl_url = m.get("highlights")
            hl_html = f'<br><a href="{hl_url}">Video-Highlights</a>' if hl_url else ""
            detail_url = f"https://www.ice.hockey/spiele-ergebnisse/spiel-detail?gameId={mid}"
            link_url = hl_url if hl_url else detail_url

            items.append({
                "guid": f"icehl-team-{mid}-{sc}",
                "title": f"[ICEHL] {t_name}: {score_line}",
                "link": link_url,
                "description": (
                    f"<b>win2day ICE Hockey League – Runde {round_str} ({gdate}):</b><br>"
                    f"{score_line}{hl_html}"
                ),
                "image_url": None,
                "image_type": None,
                "pubDate": format_rss_date(gdate),
                "sort_date": m.get("start_date", gdate)
            })

    if icehl_cfg.get("include_matchdays", False):
        by_date = defaultdict(list)
        for m in matches:
            d = m.get("start_date", "").split(" ")[0]
            if d and d != "0000-00-00":
                by_date[d].append(m)

        completed_days = []
        for d in sorted(by_date.keys(), reverse=True):
            day_games = by_date[d]
            done_games = [g for g in day_games if g.get("status") == "AFTER_MATCH"]
            if done_games:
                completed_days.append((d, day_games, done_games))

        md_lookback = icehl_cfg.get("lookback_matchdays", 2)
        for d, day_games, done_games in completed_days[:md_lookback]:
            day_games.sort(key=lambda x: x.get("start_date", ""))
            lines = []
            for g in day_games:
                if g.get("status") == "AFTER_MATCH":
                    lines.append(f"• <b>{format_icehl_score_line(g)}</b>")
                else:
                    t_part = g.get("start_date", "").split(" ")[1][:5]
                    lines.append(f"• {g.get('home_name')} vs. {g.get('guest_name')} (ab {t_part})")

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

    if icehl_cfg.get("include_all_games", False):
        all_lookback = icehl_cfg.get("lookback_all_games", 10)
        for m in finished[:all_lookback]:
            mid = m["match_id"]
            gdate = m["start_date"].split(" ")[0]
            round_str = str(m.get("round", "")).lstrip("\ufeff")
            score_line = format_icehl_score_line(m)

            hl_url = m.get("highlights")
            hl_html = f'<br><a href="{hl_url}">Video-Highlights</a>' if hl_url else ""
            detail_url = f"https://www.ice.hockey/spiele-ergebnisse/spiel-detail?gameId={mid}"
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
                "sort_date": m.get("start_date", gdate)
            })

    return items


# ==========================================
# 4. ELITE PROSPECTS (TRANSFERS & RUMOURS)
# ==========================================
def parse_ep_pubdate(pub_str):
    try:
        dt = parsedate_to_datetime(pub_str)
        return dt.strftime("%Y-%m-%d"), pub_str
    except Exception:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return today, format_rss_date(today)


def get_eliteprospects_items(ep_cfg):
    if not ep_cfg:
        return []

    items = []
    lookback = ep_cfg.get("lookback_items", 5)
    only_rumours = ep_cfg.get("only_rumours", False)

    for t_cfg in ep_cfg.get("team_feeds", []):
        tid = t_cfg["team_id"]
        t_name = t_cfg["name"]
        rss_url = f"https://www.eliteprospects.com/rss/team/{tid}"

        try:
            req = urllib.request.Request(rss_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                xml_bytes = resp.read()
            root = ET.fromstring(xml_bytes)
        except Exception as e:
            print(f"Hinweis: EP-Feed {rss_url} nicht erreichbar ({e})")
            continue

        count = 0
        for item in root.findall("./channel/item"):
            if count >= lookback:
                break
            raw_title = (item.findtext("title") or "").strip()
            default_link = f"https://www.eliteprospects.com/team/{tid}"
            link = (item.findtext("link") or default_link).strip()
            desc = (item.findtext("description") or "").strip()
            raw_pub = (item.findtext("pubDate") or "").strip()
            guid_raw = (item.findtext("guid") or link or raw_title).strip()

            is_rumour = "rumour" in raw_title.lower() or "rumour" in desc.lower()
            if only_rumours and not is_rumour:
                continue

            tag = "[EP Rumour]" if is_rumour else "[EP Transfer]"
            sort_date, pub_date = parse_ep_pubdate(raw_pub)

            items.append({
                "guid": f"ep-team-{tid}-{guid_raw}",
                "title": f"{tag} {t_name}: {raw_title}",
                "link": link,
                "description": f"<b>Elite Prospects ({t_name}):</b><br>{desc}",
                "image_url": None,
                "image_type": None,
                "pubDate": pub_date,
                "sort_date": sort_date
            })
            count += 1

    keywords = [k.lower() for k in ep_cfg.get("rumour_keywords", [])]
    if keywords:
        rumour_url = "https://www.eliteprospects.com/rss/transfers/rumour"
        try:
            req = urllib.request.Request(rumour_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                xml_bytes = resp.read()
            root = ET.fromstring(xml_bytes)

            for item in root.findall("./channel/item"):
                raw_title = (item.findtext("title") or "").strip()
                desc = (item.findtext("description") or "").strip()
                combined = f"{raw_title} {desc}".lower()

                if any(kw in combined for kw in keywords):
                    default_r = "https://www.eliteprospects.com/transfers/rumour"
                    link = (item.findtext("link") or default_r).strip()
                    raw_pub = (item.findtext("pubDate") or "").strip()
                    guid_raw = (item.findtext("guid") or link or raw_title).strip()
                    sort_date, pub_date = parse_ep_pubdate(raw_pub)

                    items.append({
                        "guid": f"ep-rumour-{guid_raw}",
                        "title": f"[EP Rumour] {raw_title}",
                        "link": link,
                        "description": f"<b>Elite Prospects Gerücht:</b><br>{desc}",
                        "image_url": None,
                        "image_type": None,
                        "pubDate": pub_date,
                        "sort_date": sort_date
                    })
        except Exception as e:
            print(f"Hinweis: EP-Rumours {rumour_url} nicht erreichbar ({e})")

    return items


# ==========================================
# 5. ATP & WTA TENNIS (ESPN + TENNIS ABSTRACT)
# ==========================================
def fetch_sackmann_matches(tour, year):
    repo = "tennis_atp" if tour == "atp" else "tennis_wta"
    base = "https://raw.githubusercontent.com/JeffSackmann"
    url = f"{base}/{repo}/master/{tour}_matches_{year}.csv"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        return list(csv.DictReader(io.StringIO(text)))
    except Exception as e:
        print(f"Hinweis: Sackmann CSV {tour.upper()} {year} noch nicht verfügbar ({e})")
        return []


def normalize_tennis_name(name):
    nfkd = unicodedata.normalize("NFKD", name or "")
    ascii_str = "".join(c for c in nfkd if not unicodedata.combining(c))
    return " ".join(ascii_str.lower().replace("-", " ").split())


def calc_pct(num_str, den_str):
    try:
        num = float(num_str)
        den = float(den_str)
        if den <= 0:
            return "-"
        pct = round((num / den) * 100)
        return f"{pct}% ({int(num)}/{int(den)})"
    except Exception:
        return "-"


def find_sackmann_stat_block(rows, winner_name, loser_name, match_date_str):
    if not rows:
        return ""

    w_norm = normalize_tennis_name(winner_name)
    l_norm = normalize_tennis_name(loser_name)
    w_last = w_norm.split(" ")[-1] if w_norm else ""
    l_last = l_norm.split(" ")[-1] if l_norm else ""

    try:
        target_dt = datetime.strptime(match_date_str, "%Y-%m-%d")
    except Exception:
        target_dt = None

    for row in reversed(rows):
        rw = normalize_tennis_name(row.get("winner_name", ""))
        rl = normalize_tennis_name(row.get("loser_name", ""))

        w_match = bool(w_last and w_last in rw)
        l_match = bool(l_last and l_last in rl)
        if not (w_match and l_match):
            continue

        t_date_raw = row.get("tourney_date", "")
        if target_dt and len(t_date_raw) == 8:
            try:
                t_dt = datetime.strptime(t_date_raw, "%Y%m%d")
                diff_days = (target_dt - t_dt).days
                if diff_days < -2 or diff_days > 16:
                    continue
            except Exception:
                pass

        w_ace = row.get("w_ace", "-")
        l_ace = row.get("l_ace", "-")
        w_df = row.get("w_df", "-")
        l_df = row.get("l_df", "-")

        w_1st_in = calc_pct(row.get("w_1stIn"), row.get("w_svpt"))
        l_1st_in = calc_pct(row.get("l_1stIn"), row.get("l_svpt"))

        w_1st_won = calc_pct(row.get("w_1stWon"), row.get("w_1stIn"))
        l_1st_won = calc_pct(row.get("l_1stWon"), row.get("l_1stIn"))

        w_bp = calc_pct(row.get("w_bpSaved"), row.get("w_bpFaced"))
        l_bp = calc_pct(row.get("l_bpSaved"), row.get("l_bpFaced"))

        mins = row.get("minutes", "")
        dur_str = f" | Dauer: {mins} Min." if mins and mins.isdigit() else ""
        surface = row.get("surface", "")
        surf_str = f"Belag: {surface}" if surface else ""
        meta = f" ({surf_str}{dur_str})" if (surf_str or dur_str) else ""

        return (
            f"<br><br><b>Match-Statistiken (Tennis Abstract):</b>{meta}<br>"
            f"• <b>Asse:</b> {winner_name} {w_ace} – {l_ace} {loser_name}<br>"
            f"• <b>Doppelfehler:</b> {winner_name} {w_df} – {l_df} {loser_name}<br>"
            f"• <b>1. Aufschlag im Feld:</b> {w_1st_in} vs. {l_1st_in}<br>"
            f"• <b>Punkte bei 1. Aufschlag:</b> {w_1st_won} vs. {l_1st_won}<br>"
            f"• <b>Abgewehrte Breakbälle:</b> {w_bp} vs. {l_bp}"
        )

    return ""


def get_tennis_items(tennis_cfg):
    if not tennis_cfg:
        return []

    tours = [t.lower() for t in tennis_cfg.get("tours", ["atp", "wta"])]
    tracked = [p.lower() for p in tennis_cfg.get("players", [])]
    include_late = tennis_cfg.get("include_late_rounds_all", False)
    use_sackmann = tennis_cfg.get("include_sackmann_stats", True)
    late_kws = ("quarterfinal", "semifinal", "final")
    current_year = datetime.now(timezone.utc).year

    items = []
    for tour in tours:
        url = f"https://site.api.espn.com/apis/site/v2/sports/tennis/{tour}/scoreboard"
        data = fetch_json(url)
        if not data or "events" not in data:
            continue

        sackmann_rows = fetch_sackmann_matches(tour, current_year) if use_sackmann else []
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

                    stats_html = ""
                    if use_sackmann:
                        stats_html = find_sackmann_stat_block(
                            sackmann_rows, name1, name2, gdate
                        )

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
                        f"{stats_html}"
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
# 6. RSS-FEED GENERIEREN & SPEICHERN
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
    if "eliteprospects" in cfg:
        all_items.extend(get_eliteprospects_items(cfg["eliteprospects"]))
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
    ET.SubElement(channel, "description").text = "Post-Game Ergebnisse, Spieler-Stats & Transfers"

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
