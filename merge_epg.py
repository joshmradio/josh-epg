"""Builds guide.xml.gz: the listings for the channels in target_ids.txt, from the EPGShare files (and a few others).

What happened on 24 Oct 2026: EPGShare stopped updating on 21 Oct, its listings ran out at 1 AM ET, and the guide
went blank for most channels (locals included) with no warning, because every run still "succeeded". Now:
  * every file is downloaded fresh (past Cloudflare's 4-hour cache) and must actually hold listings; if not, it is
    downloaded again a couple of minutes later, up to 4 times;
  * a channel the new downloads leave without listings keeps its still-useful listings from the previous guide;
  * if the new guide would cover clearly fewer channels than the one already published, it is not published;
  * guide-status.json says how far ahead the listings go and when each source last updated, and the workflow's
    last step fails (so GitHub emails you) when most channels have less than a day of listings left.
"""
import json
import re
import copy
import gzip
import io
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

SOURCES = [
    "https://vcicio.github.io/US-EPG/merged_epg.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_US_LOCALS1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_US_SPORTS1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_CA2.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_CH1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_PLEX1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_FANDUEL1.xml.gz",   # FanDuel TV
    # Roku's free channels: only the ids in target_ids.txt are kept (ESPN8 The Ocho, Saved by the Bell)
    "https://raw.githubusercontent.com/matthuisman/i.mjh.nz/master/Roku/all.xml.gz",
]
# Free (FAST) channel guides: every channel in these files goes into the guide, so a Pluto TV or Plex channel added
# to the playlist later has listings without editing target_ids.txt. The playlist's tvg-ids are these files' ids.
FAST_SOURCES = [
    "https://raw.githubusercontent.com/matthuisman/i.mjh.nz/master/PlutoTV/us.xml.gz",
    "https://raw.githubusercontent.com/matthuisman/i.mjh.nz/master/Plex/us.xml.gz",
]
# Backup guides for free channels: when a Pluto TV or Plex channel's own listings run out (Plex often has under a day),
# the same channel's listings from another free service (matched by name) fill in after them. SNL Vault: Plex's
# listings stop early, Samsung TV Plus has the rest of the day.
BACKUP_SOURCES = [
    "https://raw.githubusercontent.com/matthuisman/i.mjh.nz/master/SamsungTVPlus/us.xml.gz",
    "https://raw.githubusercontent.com/matthuisman/i.mjh.nz/master/Roku/all.xml.gz",
]
BACKUP_WHEN_H = 12      # a free channel whose listings end within this many hours gets the backup's listings after them
# Sources the guide can't do without: if one of these still has no listings after every retry, nothing is published.
REQUIRED = {
    "https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_US_LOCALS1.xml.gz",
}
OUTPUT = "guide.xml.gz"
ROKU_OUTPUT = "guide-roku.xml"          # plain (not .gz) and only the next day or so: for the Roku app
# Old channel id in target_ids.txt -> the id a source uses now.
CHANNEL_ID_ALIASES = {
    "SkyPremiereHD.uk": "Sky.Premiere.uk",
    "AMCThrillers.us@SD": "plex.tv.AMC.Thrillers.plex",
    "Sky.ScFi/HorHD.uk": "Sky.Sci-Fi.HD.uk",
}
# Channels no guide lists (Music Choice): the guide shows the channel's name as a 3-hour "show", so the row isn't
# blank. The ids are the playlist's tvg-ids.
FILLER_IDS = ["MC: 70s", "MC: 80s", "MC: 90s", "MC: Adult Alternative", "MC: Alternative", "MC: Classic Rock",
              "MC: Dance/EDM", "MC: Hip-Hop and R&B", "MC: Hip-Hop Classics", "MC: Hit List", "MC: Love Songs",
              "MC: Pop Energy", "MC: Pop Hits", "MC: R&B Classics", "MC: R&B Soul", "MC: Rap", "MC: Rock",
              "MC: Rock Hits", "MC: Soft Rock", "MC: Solid Gold Oldies", "MC: Tailgate Party", "MC: Teen Beats",
              "MC: Throwback Jamz", "MC: Today's Hits", "MC: Y2K"]
FILLER_BLOCK_H = 3
# The 24/7 channels no guide lists: the guide shows the channel's own name in 3-hour blocks. The ids are the
# playlist's tvg-ids, which for these channels are the channel names themselves.
FILLER_247 = [
    'AMERICAN PIE 24/7',
    'ARCHER 24/7',
    'AUSTIN POWERS MOVIES 24/7',
    'AVENGERS MOVIES 24/7',
    'BACK TO THE FUTURE MOVIES 24/7',
    'BETTER CALL SAUL 24/7',
    "BOB'S BURGERS 24/7",
    'BOJACK HORSEMAN 24/7',
    'BREAKING BAD 24/7',
    "CHAPPELLE'S SHOW 24/7",
    'CURB YOUR ENTHUSIASM 24/7',
    'DREW CAREY SHOW 24/7',
    'FRESH PRINCE OF BEL AIR 24/7',
    'FRIENDS 24/7',
    'FUTURAMA 24/7',
    'GOLDEN GIRLS 24/7',
    'IN LIVING COLOR 24/7',
    "IT'S ALWAYS SUNNY IN PHILADELPHIA 24/7",
    'KING OF THE HILL 24/7',
    'LETTERKENNY 24/7',
    'LOST 24/7',
    'M*A*S*H* 24/7',
    'MASTER CHEF 24/7',
    'PARKS & RECREATION 24/7',
    'RICK & MORTY 24/7',
    'SEINFELD 24/7',
    'SNL 24/7',
    'SOUTH PARK 24/7',
    'SPIDER-MAN MOVIES 24/7',
    'STAR WARS 24/7',
    'MARVEL CINEMATIC UNIVERSE 24/7',
    'SUPERMAN MOVIES 24/7',
    'TERMINATOR MOVIES 24/7',
    'THE OFFICE 24/7',
    'THE SIMPSONS 24/7',
    'THE SOPRANOS 24/7',
    'TOY STORY MOVIES 24/7',
    'WHOSE LINE IS IT ANYWAY 24/7',
    'AMERICAN DAD 24/7',
    'ANIMANIACS 24/7',
]
# West feeds no guide lists: the guide gives them the East feed's listings, this many hours later, under a new id.
# New id (the playlist's tvg-id) -> (East feed's id, hours later).
SHIFTED_IDS = {
    "Cinemax.Action.West.us2": ("Cinemax.Action.us2", 3),
    "Cinemax.Hits.West.us2": ("Cinemax.Hits.us2", 3),
    "HBO.Hits.West.us2": ("HBO.Hits.us2", 3),
    # MOM AND SPORTS playlist
    "E!.Entertainment.Television.HD.West.us2": ("E!.Entertainment.Television.HD.us2", 3),
    "Food.Network.HD.West.us2": ("Food.Network.HD.us2", 3),
    "Freeform.HD.West.us2": ("Freeform.HD.us2", 3),
    "Home.and.Garden.Television.HD.West.us2": ("Home.and.Garden.Television.HD.us2", 3),
    "VH1.HD.West.us2": ("VH1.HD.us2", 3),
    "Oprah.Winfrey.Network.HD.West.us2": ("Oprah.Winfrey.Network.HD.us2", 3),
    "POP.HD.West.us2": ("POP.HD.us2", 3),
}
# Channels to look for in every source (by display name, all the words): any found are listed in guide-status.json
# ("found"), so their ids can be added to target_ids.txt. Empty when there's nothing to look for.
LOOK_FOR = []
FOUND = {}
# Some IPTV apps stop reading a guide after roughly 40 MB, so the playlist's own channels go first in the file and
# the free (FAST) channels after them, with their listings kept to the next 36 hours and no cast lists.
FAST_AHEAD_H = 36
FILLER_DAYS = 3
# NHL Center Ice game channels ("NHL GAME 01" … "NHL GAME 16" in the playlist; the ids are the channel names). The
# provider puts each night's games on them in start-time order, so the guide does the same from the NHL's schedule:
# the 1st game of the night on NHL GAME 01, the 2nd on 02, and so on. Hours with no game say so.
NHL_GAME_IDS = [f"NHL GAME {i:02d}" for i in range(1, 17)]
NHL_SCHEDULE = "https://api-web.nhle.com/v1/schedule/now"
NHL_GAME_H = 3
# OMNI NFL game channels ("NFL.2 01" … "NFL.2 20" in the playlist; the ids are those names, set in the playlist
# builder, because the channel names themselves change every week). The provider puts the week's games on them in
# kickoff order (Thursday night first, Monday night last; games at the same time by away team, A-Z) and names them
# "Away vs. Home", so the guide does the same from the NFL schedule. Each channel shows its game's name all week,
# with the game itself at kickoff. NFL RedZone uses NFL.RedZone.HD.us2's own listings.
NFL_GAME_IDS = [f"NFL.2 {i:02d}" for i in range(1, 21)]
NFL_SCHEDULE = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
NFL_GAME_H = 3.5
# NBA League Pass game channels: two sets in the playlist, "NBA GAME 01" … "NBA GAME 20" and "NBA 01" … "NBA 13" (the
# ids are those names, set in the playlist builder, because the channel names change every day). The provider puts each
# day's games on them in tip-off order (games at the same time by away team, A-Z), so the guide does the same from the
# NBA schedule: game 1 of the day on 01, game 2 on 02, … Both sets get the same listings. Each channel shows its game's
# name all day, with the game itself at tip-off; channels with no game that day show their own name.
NBA_GAME_IDS = [[f"NBA GAME {i:02d}", f"NBA {i:02d}" if i <= 13 else None] for i in range(1, 21)]
NBA_SCHEDULE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={}"
NBA_GAME_H = 2.5
# Paramount+ event channels ("PARAMOUNT+ 01" … "PARAMOUNT+ 100" in the playlist; the ids are those names). The
# provider renames these channels for each event, e.g. "US - PARAMOUNT 03 : ARSENAL VS REAL MADRID – 2:30 PM ET / 7:30 PM
# UK", so the guide reads the provider's current channel names every run and lists each event at the time it gives.
# The provider login is the repository secret PARAMOUNT_XTREAM ("server username password", e.g.
# "http://example.net user pass"), never written into this public repository. Without it, or when the provider can't
# be reached, the channels keep the listings from the previous guide (or show their own names).
PARAMOUNT_COUNT = 100
PARAMOUNT_IDS = [f"PARAMOUNT+ {i:02d}" for i in range(1, PARAMOUNT_COUNT + 1)]
PARAMOUNT_CATEGORY = "PARAMOUNT"   # the provider category whose name contains this
PARAMOUNT_EVENT_H = 3
# Peacock event channels ("PEACOCK 01" … "PEACOCK 100" in the playlist; the ids are those names), named by the
# provider just like the Paramount+ ones, e.g. "US - PEACOCK 09 : LIVERPOOL VS SPURS – 12:30 PM ET / 5:30 PM UK".
# The login is the repository secret PEACOCK_XTREAM ("server username password"); without it the Paramount+ login is
# tried (the same provider panel also carries the Peacock list). peacock-events-seed.txt holds the provider's names
# as of the day the channels were added, used only if neither login can be read.
PEACOCK_COUNT = 100
PEACOCK_IDS = [f"PEACOCK {i:02d}" for i in range(1, PEACOCK_COUNT + 1)]
PEACOCK_SEED = "peacock-events-seed.txt"
# The event channels of the doubleclicktv provider (Peacock Events, ESPN+, Paramount+). The playlist gives them the ids
# "EVT PEACOCK 01", "EVT ESPN+ 01", "EVT PARAMOUNT+ 01" … by slot. The provider renames each slot for its event, e.g.
# "Arsenal v Ipswich Town @ Jan 2 09:50 AM :Peacock Event  03", so every run reads its current names and lists each
# event at the time it gives (Eastern time). The login is the repository secret DCTV_XTREAM ("server username
# password", "username password" for the usual server, or any one channel link); without it, dctv-events-seed.txt
# (the names from the last playlist) is used.
DCTV_KINDS = [  # (provider category contains, slot word in the name, id prefix, slots, label)
    ("peacock", r"Peacock\s*Event", "EVT PEACOCK", 50, "Peacock Event"),
    ("espn", r"ESPN\+", "EVT ESPN+", 399, "ESPN+"),
    ("paramount", r"Paramount\s*\+", "EVT PARAMOUNT+", 100, "Paramount+"),
]
DCTV_IDS = [f"{pre} {n:02d}" for _, _, pre, cnt, _ in DCTV_KINDS for n in range(1, cnt + 1)]
DCTV_SEED = "dctv-events-seed.txt"
DCTV_EVENT_H = 3
TRIES = 4
RETRY_WAIT_S = 120
KEEP_ENDED_H = 6          # listings carried over from the previous guide: keep those that ended less than this ago
MIN_COVERAGE_RATIO = 0.85  # the new guide must cover at least this share of what the published one covers now


def nhl_games():
    """This week's NHL games from the league's public schedule, by day: [(date, [game, …]), …]. [] if it can't be read."""
    try:
        req = urllib.request.Request(NHL_SCHEDULE, headers={"User-Agent": "josh-epg/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        return [(d.get("date", ""), d.get("games") or []) for d in data.get("gameWeek") or []]
    except Exception as e:
        log(f"NHL schedule unavailable: {e}")
        return []


def nhl_listings(now, xt):
    """{channel id: [programme, …]} for the NHL GAME channels: each night's games in start-time order, then filler."""
    def team(t):
        return f"{(t.get('placeName') or {}).get('default', '')} {(t.get('commonName') or {}).get('default', '')}".strip() or t.get("abbrev", "")
    def short(t):
        return (t.get("commonName") or {}).get("default") or t.get("abbrev", "")
    games = {cid: [] for cid in NHL_GAME_IDS}
    for day, lst in nhl_games():
        lst = sorted((g for g in lst if g.get("startTimeUTC")), key=lambda g: (g["startTimeUTC"], g.get("id", 0)))
        for k, g in enumerate(lst[:len(NHL_GAME_IDS)]):
            try:
                start = int(datetime.strptime(g["startTimeUTC"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
            except ValueError:
                continue
            away, home = g.get("awayTeam") or {}, g.get("homeTeam") or {}
            tv = ", ".join(b.get("network", "") for b in g.get("tvBroadcasts") or [] if b.get("network"))
            venue = (g.get("venue") or {}).get("default", "")
            desc = f"{team(away)} at {team(home)}" + (f" · {venue}" if venue else "") + (f" · TV: {tv}" if tv else "") + \
                f" · Game {k + 1} of {len(lst)} on {day}."
            games[NHL_GAME_IDS[k]].append((start, start + NHL_GAME_H * 3600, f"{short(away)} at {short(home)}", desc))
    out = {}
    block = FILLER_BLOCK_H * 3600
    first, end = int(now // block) * block - block, int(now) + FILLER_DAYS * 86400
    for cid in NHL_GAME_IDS:
        lst, t = [], first
        for start, stop, title, desc in sorted(games[cid]) + [(end, end, None, None)]:
            if stop <= t:
                continue
            while t < start:                                   # no game: fill the gap in blocks
                e = min(start, (t // block + 1) * block)
                p = ET.Element("programme", {"channel": cid, "start": xt(t), "stop": xt(e)})
                ET.SubElement(p, "title").text = "NHL Center Ice"
                ET.SubElement(p, "desc").text = "No game on this channel right now."
                ET.SubElement(p, "category").text = "Sports"
                lst.append(p); t = e
            if title is None:
                break
            p = ET.Element("programme", {"channel": cid, "start": xt(max(start, t)), "stop": xt(stop)})
            ET.SubElement(p, "title").text = title
            ET.SubElement(p, "desc").text = desc
            ET.SubElement(p, "category").text = "Sports"
            ET.SubElement(p, "category").text = "Ice Hockey"
            lst.append(p); t = stop
        out[cid] = lst
    return out


def nfl_games():
    """This week's NFL games from ESPN's public scoreboard: [(kickoff, away, home, desc), …] in the provider's order."""
    try:
        req = urllib.request.Request(NFL_SCHEDULE, headers={"User-Agent": "josh-epg/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
    except Exception as e:
        log(f"NFL schedule unavailable: {e}")
        return []
    try:
        from zoneinfo import ZoneInfo
        eastern = ZoneInfo("America/New_York")
    except Exception:
        eastern = timezone.utc
    games = []
    for ev in data.get("events") or []:
        try:
            comp = (ev.get("competitions") or [{}])[0]
            sides = {c.get("homeAway"): (c.get("team") or {}) for c in comp.get("competitors") or []}
            away = sides["away"].get("shortDisplayName") or sides["away"].get("abbreviation", "")
            home = sides["home"].get("shortDisplayName") or sides["home"].get("abbreviation", "")
            start = int(datetime.strptime(ev["date"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).timestamp())
        except (KeyError, ValueError, TypeError):
            continue
        local = datetime.fromtimestamp(start, eastern)
        kick = local.strftime("%a %b %d, %I:%M %p").replace(" 0", " ") + (" ET" if eastern is not timezone.utc else " UTC")
        venue = (comp.get("venue") or {}).get("fullName", "")
        tv = ", ".join(n for b in comp.get("broadcasts") or [] for n in b.get("names") or [])
        desc = f"{sides['away'].get('displayName', away)} at {sides['home'].get('displayName', home)} · Kickoff {kick}" + \
            (f" · {venue}" if venue else "") + (f" · TV: {tv}" if tv else "")
        games.append((start, away, home, desc))
    return sorted(games, key=lambda g: (g[0], g[1].lower()))


def nfl_listings(now, xt):
    """{channel id: [programme, …]} for the NFL.2 channels: the game's name all week, the game itself at kickoff."""
    games = nfl_games()
    block = FILLER_BLOCK_H * 3600
    first, end = int(now // block) * block - block, int(now) + FILLER_DAYS * 86400
    out = {}
    for k, cid in enumerate(NFL_GAME_IDS):
        lst, t = [], first
        def add(a, b, title, desc, live=False):
            p = ET.Element("programme", {"channel": cid, "start": xt(a), "stop": xt(b)})
            ET.SubElement(p, "title").text = title
            ET.SubElement(p, "desc").text = desc
            ET.SubElement(p, "category").text = "Sports"
            if live:
                ET.SubElement(p, "category").text = "Football"
                ET.SubElement(p, "live")
            lst.append(p)
        if k < len(games):
            start, away, home, desc = games[k]
            name, stop = f"{away} vs. {home}", start + int(NFL_GAME_H * 3600)
        else:
            start = stop = end
            name, desc = cid, "No game on this channel this week."
        while t < end:
            if start <= t < stop:
                add(t, stop, name, desc, live=True); t = stop
                continue
            e = min(end, (t // block + 1) * block, start if t < start else end)
            add(t, e, name, desc if k < len(games) else "No game on this channel this week."); t = e
        out[cid] = lst
    return out


def espn_time(s):
    for f in ("%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return int(datetime.strptime(s, f).replace(tzinfo=timezone.utc).timestamp())
        except (ValueError, TypeError):
            pass
    return None


def nba_listings(now, xt):
    """{channel id: [programme, …]} for the NBA game channels: each day's games in tip-off order, then filler."""
    from datetime import timedelta
    try:
        from zoneinfo import ZoneInfo
        eastern = ZoneInfo("America/New_York")
    except Exception:
        eastern = timezone(timedelta(hours=-5))
    today = datetime.fromtimestamp(now, eastern).date()
    block = FILLER_BLOCK_H * 3600
    slots = {k: [] for k in range(len(NBA_GAME_IDS))}          # k -> [(day_start, day_end, game or None)]
    for d in range(-1, FILLER_DAYS):
        day = today + timedelta(days=d)
        d0 = int(datetime(day.year, day.month, day.day, tzinfo=eastern).timestamp())
        d1 = int(datetime.combine(day + timedelta(days=1), datetime.min.time(), eastern).timestamp())
        games = []
        try:
            req = urllib.request.Request(NBA_SCHEDULE.format(day.strftime("%Y%m%d")),
                                         headers={"User-Agent": "josh-epg/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
            for ev in data.get("events") or []:
                comp = (ev.get("competitions") or [{}])[0]
                sides = {c.get("homeAway"): (c.get("team") or {}) for c in comp.get("competitors") or []}
                start = espn_time(ev.get("date"))
                if start is None or "away" not in sides or "home" not in sides:
                    continue
                away = sides["away"].get("shortDisplayName") or sides["away"].get("abbreviation", "")
                home = sides["home"].get("shortDisplayName") or sides["home"].get("abbreviation", "")
                tip = datetime.fromtimestamp(start, eastern).strftime("%a %b %d, %I:%M %p ET").replace(" 0", " ")
                venue = (comp.get("venue") or {}).get("fullName", "")
                tv = ", ".join(n for b in comp.get("broadcasts") or [] for n in b.get("names") or [])
                desc = f"{sides['away'].get('displayName', away)} at {sides['home'].get('displayName', home)} · Tip-off {tip}" + \
                    (f" · {venue}" if venue else "") + (f" · TV: {tv}" if tv else "")
                games.append((start, away, home, desc))
        except Exception as e:
            log(f"NBA schedule unavailable for {day}: {e}")
        games.sort(key=lambda g: (g[0], g[1].lower()))
        for k in slots:
            slots[k].append((d0, d1, games[k] if k < len(games) else None))
    out = {}
    for k, ids in enumerate(NBA_GAME_IDS):
        lst, t = [], int(now // block) * block - block
        def add(a, b, title, desc, live=False):
            p = ET.Element("programme", {"channel": ids[0], "start": xt(a), "stop": xt(b)})
            ET.SubElement(p, "title").text = title
            ET.SubElement(p, "desc").text = desc
            ET.SubElement(p, "category").text = "Sports"
            if live:
                ET.SubElement(p, "category").text = "Basketball"
                ET.SubElement(p, "live")
            lst.append(p)
        for d0, d1, g in slots[k]:
            if g:
                start, away, home, desc = g
                name, stop = f"{away} at {home}", start + int(NBA_GAME_H * 3600)
            else:
                start = stop = d1
                name, desc = ids[0], "No game on this channel today."
            end = max(d1, stop)
            while t < end:
                if start <= t < stop:
                    add(t, stop, name, desc, live=True); t = stop
                    continue
                e = min(end, (t // block + 1) * block, start if t < start else end)
                add(t, e, name, desc); t = e
        out[ids[0]] = lst
        if ids[1]:
            twin = []
            for p in lst:
                p = copy.deepcopy(p); p.set("channel", ids[1])
                if p.findtext("title") == ids[0]:
                    p.find("title").text = ids[1]
                twin.append(p)
            out[ids[1]] = twin
    return out


def event_name_re(word):
    """'US - PEACOCK 09 : LIVERPOOL VS SPURS – 12:30 PM ET / 5:30 PM UK' -> slot 9, rest."""
    return re.compile(r"^\s*(?:[A-Z]{2,3}\s*[-|:]\s*)?" + word + r"\+?\s*(\d{1,3})\b\s*[:\-–]?\s*(.*)$", re.I)


PARAMOUNT_NAME = event_name_re("PARAMOUNT")
PEACOCK_NAME = event_name_re("PEACOCK")
EVENT_WHEN = re.compile(r"(?:\b([A-Z]{3})\s+(\d{1,2})\s*[–-]\s*)?\b(\d{1,2}):(\d{2})\s*([AP]M)\s*ET\b", re.I)
PARAMOUNT_WHEN = EVENT_WHEN
MONTHS = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}


def eastern_tz():
    from datetime import timedelta
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/New_York")
    except Exception:
        return timezone(timedelta(hours=-5))


# Real schedules used to date "TEAM VS TEAM" events that the provider lists without a date (ESPN's public scoreboards,
# one ET day per request).
ESPN_LEAGUES = ["football/nfl", "basketball/nba", "hockey/nhl", "soccer/eng.1", "soccer/eng.fa", "soccer/eng.league_cup",
                "soccer/uefa.champions", "soccer/eng.2", "soccer/eng.3", "soccer/eng.4", "soccer/esp.1", "soccer/esp.2",
                "soccer/ita.1", "soccer/sco.1", "soccer/aus.1", "soccer/usa.1", "hockey/mens-college-hockey",
                "hockey/womens-college-hockey", "basketball/mens-college-basketball", "basketball/womens-college-basketball",
                "football/college-football"]
ESPN_BOARD = "https://site.api.espn.com/apis/site/v2/sports/{}/scoreboard?dates={}&limit=500{}"
TEAM_ALIASES = {"MU": "MAN UTD", "MUN": "MAN UTD", "GSW": "GS", "SAS": "SA", "NYK": "NY", "UTA": "UTAH", "WAS": "WSH",
                "NOP": "NO", "PHO": "PHX"}
_espn_cache = {}


def team_key(s):
    s = re.sub(r"[.'’]", "", (s or "").upper()).replace("&", "AND")
    s = re.sub(r"\bUNITED\b", "UTD", s)          # "Man United" / "Man Utd"
    return re.sub(r"\s+", " ", s).strip()


def espn_games(day):
    """[(start, [{names of team 1}, {names of team 2}]), …] for every league's games on this ET day."""
    if day in _espn_cache:
        return _espn_cache[day]
    from concurrent.futures import ThreadPoolExecutor
    def one(lg):
        extra = {"basketball/mens-college-basketball": "&groups=50", "basketball/womens-college-basketball": "&groups=50",
                 "football/college-football": "&groups=80"}.get(lg, "")
        try:
            req = urllib.request.Request(ESPN_BOARD.format(lg, day.strftime("%Y%m%d"), extra),
                                         headers={"User-Agent": "josh-epg/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.load(r)
        except Exception:
            return []
        games = []
        for e in data.get("events") or []:
            try:
                start = int(datetime.strptime(e["date"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).timestamp())
            except (KeyError, ValueError):
                continue
            teams = []
            for c in (e.get("competitions") or [{}])[0].get("competitors") or []:
                t = c.get("team") or {}
                teams.append({team_key(t.get(k)) for k in ("displayName", "shortDisplayName", "name", "location",
                                                           "abbreviation", "nickname") if t.get(k)})
            if len(teams) == 2:
                st = (((e.get("status") or {}).get("type")) or {}).get("state", "")
                games.append((start, teams, lg, st))
        return games
    with ThreadPoolExecutor(6) as pool:
        out = [g for lst in pool.map(one, ESPN_LEAGUES) for g in lst]
    _espn_cache[day] = out
    return out


def matchup(title):
    """'PERFORMANCE VIEW ARS VS MU' -> ('ARS', 'MAN UNITED'); None if it isn't one team against another."""
    m = re.match(r"^(?:PERFORMANCE VIEW|ACTION CAMS?|ALT(?:ERNATE)? CAST)?\s*(.+?)\s+(?:VS?\.?|AT|@)\s+(.+)$", title or "", re.I)
    if not m:
        return None
    a, b = (team_key(x) for x in m.groups())
    return TEAM_ALIASES.get(a, a), TEAM_ALIASES.get(b, b)


def find_game(teams, hm, lo, hi, games_on):
    """The ET date of the game between these teams nearest the listed time, from lo to hi (inclusive), or None."""
    from datetime import timedelta
    eastern = eastern_tz()
    best = None
    d = lo
    while d <= hi:
        for start, (x, y), *_ in games_on(d):
            if (teams[0] in x and teams[1] in y) or (teams[0] in y and teams[1] in x):
                t = datetime.fromtimestamp(start, eastern)
                if t.date() != d:
                    continue
                diff = abs(t.hour * 60 + t.minute - (hm[0] * 60 + hm[1]))
                if diff <= 120 and (best is None or diff < best[0]):
                    best = (diff, d)
        if best is not None:
            return best[1]
        d += timedelta(days=1)
    return None


def event_channel_events(names, now, name_re, event_h, games_on=None):
    """{slot number: (title, start or None, when-text)} from the provider's channel names.

    The provider writes a date only when the US and UK dates differ ("DEC 19 – 8:30 PM ET / DEC 20 – 1:30 AM UK");
    otherwise just the time. Its list runs in date order, a day at a time, each day in time order, so an event
    without a date is on the same day as the dated event after it (or before it), one day earlier (or later) for
    every time the clock goes backwards in between (e.g. 1:00 PM then 4:30 AM = the next day)."""
    from datetime import timedelta
    eastern = eastern_tz()
    today = datetime.fromtimestamp(now, eastern).date()
    rows = []
    for name in names:
        m = name_re.match(name or "")
        if not m:
            continue
        n, rest = int(m.group(1)), m.group(2).strip()
        w = EVENT_WHEN.search(rest)
        title = (rest[:w.start()] if w else rest).strip(" -–:/") or ""
        if not w:
            rows.append([n, title, None, None, ""]); continue
        mon, day, hh, mm, ap = w.groups()
        hm = (int(hh) % 12 + (12 if ap.upper() == "PM" else 0), int(mm))
        date = None
        if mon and mon.upper() in MONTHS:
            year = today.year + (1 if MONTHS[mon.upper()] < today.month - 6 else 0)
            try:
                date = datetime(year, MONTHS[mon.upper()], int(day)).date()
            except ValueError:
                date = None
        rows.append([n, title, hm, date, rest[w.start():].strip()])
    rows.sort(key=lambda r: r[0])
    # day number of each timed row, counting a new day whenever the time goes backwards
    timed = [r for r in rows if r[2]]
    dayno, d, prev = {}, 0, None
    for r in timed:
        if prev is not None and r[2] < prev:
            d += 1
        dayno[r[0]] = d; prev = r[2]
    # Team against team without a date: that game's day in the real schedule, searched from the last known day to
    # the next dated event's day. Each one found becomes a known day too.
    games_on = games_on or espn_games
    known = {r[0]: r[3] for r in timed if r[3]}
    last, found = today, 0
    for r in timed:
        n, title, hm, date = r[0], r[1], r[2], r[3]
        if date:
            last = max(last, date); continue
        teams = matchup(title)
        if not teams:
            continue
        nxt = [known[k] for k in sorted(known) if k > n]
        hi = nxt[0] if nxt else last + timedelta(days=45)
        if hi < last:
            hi = last
        g = find_game(teams, hm, last, min(hi, today + timedelta(days=45)), games_on)
        if g:
            known[n] = g; last = g; found += 1
    if found:
        log(f"Event channels: {found} undated games dated from the real schedules")
    anchors = [(k, d) for k, d in sorted(known.items())]
    out = {}
    for n, title, hm, date, when in rows:
        start = None
        if hm:
            if date is None and n in known:
                date = known[n]
            if date is None and anchors:
                after = [a for a in anchors if a[0] > n]
                before = [a for a in anchors if a[0] < n]
                if after:   # the next known day, one day earlier for each time the clock went back in between
                    date = after[0][1] - timedelta(days=dayno[after[0][0]] - dayno[n])
                    if before and date < before[-1][1]:
                        date = before[-1][1]
                else:
                    date = before[-1][1] + timedelta(days=dayno[n] - dayno[before[-1][0]])
                if re.search(r"\bSUPERCROSS RD\b|\bRACE DAY LIVE\b", title, re.I) and date.weekday() != 5:
                    # Supercross races are on Saturdays: the Saturday before, unless that's before the last known day
                    sat = date - timedelta(days=(date.weekday() - 5) % 7)
                    date = sat if not before or sat >= before[-1][1] else sat + timedelta(days=7)
            if date is None:   # no dated event anywhere: the next time it's on
                date = today
                if datetime(date.year, date.month, date.day, *hm, tzinfo=eastern).timestamp() + event_h * 3600 < now:
                    date += timedelta(days=1)
            start = int(datetime(date.year, date.month, date.day, *hm, tzinfo=eastern).timestamp())
            if start + event_h * 3600 < now or start > now + 45 * 86400:   # over, or a date that can't be right
                if start + event_h * 3600 < now:
                    title, when = "", ""
                start = None
        if title or start:
            out[n] = (title, start, when)
    return out


def paramount_events(names, now):
    return event_channel_events(names, now, PARAMOUNT_NAME, PARAMOUNT_EVENT_H)


DEFAULT_XTREAM_SERVER = {"PEACOCK_XTREAM": "http://ernstan.online", "DCTV_XTREAM": "http://doubleclicktv.live:80"}   # used when the secret is just "username password"


def parse_xtream_login(raw, default_server=None):
    """(server, username, password) from 'http://server user pass', 'server user pass', a stream link
    'http://server/live/user/pass/123.ts' (also /user/pass/123), or a player_api / get.php link. None if it isn't one."""
    raw = (raw or "").strip().strip('"\'')
    if not raw:
        return None
    m = re.search(r"(https?://[^/\s]+)/(?:live/|movie/|series/)?([^/\s]+)/([^/\s]+)/\d+(?:\.\w+)?\b", raw)
    if m:
        return m.group(1), urllib.parse.unquote(m.group(2)), urllib.parse.unquote(m.group(3))
    m = re.search(r"(https?://[^/\s?]+)[^\s?]*\?\S*", raw)
    if m:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(m.group(0)).query)
        if q.get("username") and q.get("password"):
            return m.group(1), q["username"][0], q["password"][0]
    parts = [p for p in re.split(r"[\s,;]+", raw) if p]
    if len(parts) == 3:
        base = parts[0] if "://" in parts[0] else "http://" + parts[0]
        return base.rstrip("/"), parts[1], parts[2]
    if len(parts) == 2 and default_server and "://" not in raw:
        return default_server, parts[0], parts[1]
    return None


def provider_channel_names(label, env_names, category):
    """The provider's current names for the channels in its categories named like `category`, or None."""
    for env in env_names:
        login = parse_xtream_login(os.environ.get(env) or "", DEFAULT_XTREAM_SERVER.get(env))
        if not login:
            raw = (os.environ.get(env) or "").strip()
            log(f"{label}: no usable {env} secret" + (f" ({len(re.split(r'[\s,;]+', raw))} parts, "
                f"{'with' if '://' in raw else 'no'} server address; expected 'http://server username password' "
                f"or a stream link)" if raw else ""))
            continue
        base, user, pw = login
        if label == "Peacock":   # shape only (server, lengths), never the login itself
            log(f"{label}: {env} = server {urllib.parse.urlsplit(base).netloc or base[:30]!r}, "
                f"username {len(user)} characters, password {len(pw)} characters")
        api = f"{base}/player_api.php?username={urllib.parse.quote(user)}&password={urllib.parse.quote(pw)}"
        for ua in ("VLC/3.0.20 LibVLC/3.0.20", "IPTVSmartersPro", "okhttp/4.12.0"):
            try:
                def get(q):
                    req = urllib.request.Request(api + q, headers={"User-Agent": ua, "Accept": "application/json"})
                    with urllib.request.urlopen(req, timeout=60) as r:
                        return json.load(r)
                def items(v, what):
                    """The provider's list, whether it sends a list or a {id: item} object; explains anything else."""
                    if isinstance(v, dict):
                        if "user_info" in v:
                            ui = v.get("user_info") or {}
                            raise RuntimeError(f"{what}: the provider refused the login (auth={ui.get('auth')}, "
                                               f"status={ui.get('status')}, message={str(ui.get('message', ''))[:80]!r})")
                        v = list(v.values())
                    if not isinstance(v, list):
                        raise RuntimeError(f"{what}: unexpected reply {type(v).__name__}: {str(v)[:120]!r}")
                    return [x for x in v if isinstance(x, dict)]
                cats = [c for c in items(get("&action=get_live_categories"), "categories")
                        if category.lower() in str(c.get("category_name", "")).lower()]
                names = []
                for c in cats:
                    names += [str(x.get("name", "")) for x in
                              items(get(f"&action=get_live_streams&category_id={c.get('category_id')}"), "channels")]
                if names:
                    log(f"{label}: {len(names)} channel names from {len(cats)} provider categories ({env})")
                    return names
                log(f"{label}: the {env} provider has no channels in a category named like {category!r}")
                break
            except Exception as e:
                err = str(e).replace(user, "…").replace(pw, "…")
                log(f"{label}: couldn't read the {env} provider's channel list as {ua}: {err}")
    return None


def paramount_channel_names():
    return provider_channel_names("Paramount+", ["PARAMOUNT_XTREAM"], PARAMOUNT_CATEGORY)


def peacock_channel_names():
    names = provider_channel_names("Peacock", ["PEACOCK_XTREAM", "PARAMOUNT_XTREAM"], "PEACOCK")
    seed = []
    try:
        seed = [l.strip() for l in open(PEACOCK_SEED, encoding="utf-8") if l.strip()]
    except OSError:
        pass
    if names and seed:   # say whether the provider's list is the one in the playlist (same names on the same slots)
        a = {m.group(1): m.group(2) for m in map(PEACOCK_NAME.match, names) if m}
        b = {m.group(1): m.group(2) for m in map(PEACOCK_NAME.match, seed) if m}
        both = set(a) & set(b)
        log(f"Peacock: {sum(a[k] == b[k] for k in both)} of {len(both)} slots match the playlist's names")
    if not names and seed:
        log(f"Peacock: using the {len(seed)} names in {PEACOCK_SEED}")
        names = seed
    return names


# How long a game is on, by sport (ESPN league path starts with it), for the event channels
GAME_HOURS = {"football": 3.5, "basketball": 2.25, "hockey": 2.75, "soccer": 2.0}


def real_game(title, listed, now):
    """(start, stop) of the real game this event is, from ESPN's schedules, or None. listed: the provider's time."""
    from datetime import timedelta
    t = re.sub(r"^[^:]{2,40}:\s*", "", title or "")                      # "NHL: …", "LALIGA 2: …"
    t = re.sub(r"\(.*?\)|\bMatchday\s*#?\d+|\bFecha\s*#?\d+|\bEn Espa[ñn]ol\b|#\d+|\bQuarterfinals?\b|\bSemifinals?\b", " ", t, flags=re.I)
    t = re.sub(r"\s+[AB]$", "", re.sub(r"\s+", " ", t).strip())          # "… Houston Christian A" (two feeds)
    m = matchup(t)
    if not m:
        return None
    def hit(name, names):
        return name in names or any(name == n or (len(n) > 3 and (name.endswith(" " + n) or n.endswith(" " + name))) for n in names)
    eastern = eastern_tz(); ref = listed or now
    day = datetime.fromtimestamp(ref, eastern).date(); best = None
    for d in (day, day - timedelta(days=1), day + timedelta(days=1)):
        for start, (x, y), lg, *st in espn_games(d):
            if (hit(m[0], x) and hit(m[1], y)) or (hit(m[0], y) and hit(m[1], x)):
                diff = abs(start - ref)
                if diff <= 8 * 3600 and (best is None or diff < best[0]):
                    best = (diff, start, lg, (st or [""])[0])
    if not best:
        return None
    start, stop, state = best[1], best[1] + int(GAME_HOURS.get(best[2].split("/")[0], 3) * 3600), best[3]
    # the game's own status: still going past its usual length → keep it on; over → take it off now
    if state == "in" and stop < now + 45 * 60:
        stop = int(now + 75 * 60)
    elif state == "post" and start < now:
        stop = min(stop, int(now))
    return start, stop


def dctv_events(names, now):
    """{id: (title, start, when)} from names like 'Arsenal v Ipswich Town @ Jan 2 09:50 AM :Peacock Event  03'."""
    eastern = eastern_tz(); today = datetime.fromtimestamp(now, eastern).date(); out = {}
    for name in names:
        for _, word, pre, cnt, _ in DCTV_KINDS:
            m = re.match(r"^(.*?)\s*:\s*" + word + r"\s+(\d{1,3})\s*$", (name or "").strip(), re.I)
            if not m:
                continue
            n = int(m.group(2))
            if n > cnt:
                break
            body = m.group(1).strip(); title, start, when = body, None, ""
            w = re.search(r"\s*@\s*([A-Za-z]{3})\s+(\d{1,2})\s+(\d{1,2}):(\d{2})\s*([AP]M)?\s*$", body)
            if w:
                title = body[:w.start()].strip()
                mon, day, hh, mm, ap = w.groups(); hh = int(hh)
                if ap and hh <= 12: hh = hh % 12 + (12 if ap.upper() == "PM" else 0)
                mo = MONTHS.get(mon.upper())
                if mo:
                    year = today.year + (1 if mo < today.month - 6 else 0) - (1 if mo > today.month + 6 else 0)
                    try:
                        start = datetime(year, mo, int(day), hh, int(mm), tzinfo=eastern).timestamp()
                        when = w.group(0).strip(" @")
                    except ValueError:
                        start = None
            stop = start + DCTV_EVENT_H * 3600 if start else None
            real = real_game(title, start, now) if title else None
            if real:
                start, stop = real
                when = datetime.fromtimestamp(start, eastern).strftime("%b %-d %-I:%M %p").upper() + " ET (the game's real start)"
            if start and stop < now:
                title, start, stop, when = "", None, None, ""    # over: the slot waits for its next event
            out[f"{pre} {n:02d}"] = (title, start, when, stop)
            break
    return out


def dctv_listings(now, xt):
    """{channel id: [programme, …]} for the doubleclicktv event channels, or {} if no names could be read."""
    names = []
    for cat, _, _, _, label in DCTV_KINDS:
        names += provider_channel_names(label, ["DCTV_XTREAM"], cat) or []
    if not names:
        try:
            names = [l.strip() for l in open(DCTV_SEED, encoding="utf-8") if l.strip()]
            log(f"Event channels: using the {len(names)} names in {DCTV_SEED}")
        except OSError:
            return {}
    ev = dctv_events(names, now)
    eastern = eastern_tz()
    block = FILLER_BLOCK_H * 3600
    first, end = int(now // block) * block - block, int(now) + FILLER_DAYS * 86400
    out = {}
    for _, _, pre, cnt, label in DCTV_KINDS:
        for n in range(1, cnt + 1):
            cid = f"{pre} {n:02d}"
            title, start, when, stop = ev.get(cid, ("", None, "", None))
            lst = []
            def add(a, b, t, d, live=False):
                if b <= a:
                    return
                p = ET.Element("programme", {"channel": cid, "start": xt(a), "stop": xt(b)})
                ET.SubElement(p, "title").text = t
                ET.SubElement(p, "desc").text = d
                ET.SubElement(p, "category").text = "Sports"
                if live:
                    ET.SubElement(p, "live")
                lst.append(p)
            # only the game itself is listed, while it's on; around it the slot shows nothing on (the next game in
            # the description, so you can see what's coming)
            if start:
                at = datetime.fromtimestamp(start, eastern).strftime("%-I:%M %p")
                idle_before = (f"Nothing on yet", f"Next on {label} {n:02d}: {title} at {at} ET.")
            else:
                idle_before = (f"Nothing on", f"No event listed on {label} {n:02d} right now.")
            idle_after = ("Nothing on", f"No event listed on {label} {n:02d} right now.")
            t = first
            s0, s1 = (start, min(stop, end)) if start else (end, end)
            while t < end:
                if s0 <= t < s1:
                    add(t, s1, title, f"{title} · {when}", live=True); t = s1; continue
                e = min(end, (t // block + 1) * block, s0 if t < s0 else end)
                add(t, e, *(idle_before if t < s0 else idle_after)); t = e
            out[cid] = lst
    return out


def event_channel_listings(ids, events, now, xt, event_h, blank=None):
    """{channel id: [programme, …]}: each channel's event at its time, titled with the event all around it."""
    block = FILLER_BLOCK_H * 3600
    first, end = int(now // block) * block - block, int(now) + FILLER_DAYS * 86400
    out = {}
    for k, cid in enumerate(ids, 1):
        title, start, when = events.get(k, ("", None, ""))
        name = title or (blank(cid) if blank else cid)
        desc = (f"{title} · {when} (time as listed by the provider)" if when else title) or "No event listed on this channel."
        stop = start + event_h * 3600 if start else end
        if not start:
            start = stop = end
        lst, t = [], first
        def add(a, b, live=False):
            p = ET.Element("programme", {"channel": cid, "start": xt(a), "stop": xt(b)})
            ET.SubElement(p, "title").text = name
            ET.SubElement(p, "desc").text = desc
            ET.SubElement(p, "category").text = "Sports"
            if live:
                ET.SubElement(p, "live")
            lst.append(p)
        while t < end:
            if start <= t < stop:
                add(t, min(stop, end), live=True); t = min(stop, end)
                continue
            e = min(end, (t // block + 1) * block, start if t < start else end)
            add(t, e); t = e
        out[cid] = lst
    return out


def paramount_listings(now, xt):
    """{channel id: [programme, …]} for the Paramount+ event channels, or {} if the provider couldn't be read."""
    names = paramount_channel_names()
    if names is None:
        return {}
    return event_channel_listings(PARAMOUNT_IDS, paramount_events(names, now), now, xt, PARAMOUNT_EVENT_H)


def peacock_listings(now, xt):
    """{channel id: [programme, …]} for the Peacock event channels, or {} if no names could be read."""
    names = peacock_channel_names()
    if not names:
        return {}
    return event_channel_listings(PEACOCK_IDS, event_channel_events(names, now, PEACOCK_NAME, PARAMOUNT_EVENT_H),
                                  now, xt, PARAMOUNT_EVENT_H)


def log(*a):
    print(*a, flush=True)


def xmltv_time(s):
    """'20261024163000 +0000' -> UTC datetime (None if unreadable)."""
    try:
        s = (s or "").strip()
        t = datetime.strptime(s[:14], "%Y%m%d%H%M%S")
        off = s[14:].strip()
        if off:
            sign = -1 if off[0] == "-" else 1
            mins = int(off[1:3]) * 60 + int(off[3:5])
            return (t.replace(tzinfo=timezone.utc).timestamp() - sign * mins * 60)
        return t.replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return None


def xmltv_stamp(t):
    """UTC timestamp -> '20261024163000 +0000'."""
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%d%H%M%S +0000")


def download(url):
    sep = "&" if "?" in url else "?"
    fresh = f"{url}{sep}nocache={int(time.time())}"      # past Cloudflare's cache, which can hold a half-written file
    req = urllib.request.Request(fresh, headers={"User-Agent": "Josh-EPG/2.0", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=300) as r:
        data = r.read()
        modified = r.headers.get("Last-Modified", "")
    if len(data) < 1000:
        raise RuntimeError(f"download too small ({len(data)} bytes)")
    LAST_MODIFIED[url] = modified
    return data


LAST_MODIFIED = {}


def read_source(data, want):
    """Streams one XMLTV file. Returns (channels for ids in `want`, programmes for those ids, total programmes,
    ACC Network candidate ids). Everything else is skipped, so the big locals file needs little memory."""
    channels, progs, total, acc = {}, {}, 0, []
    raw = gzip.GzipFile(fileobj=io.BytesIO(data)) if data[:2] == b"\x1f\x8b" else io.BytesIO(data)
    for _, el in ET.iterparse(raw, events=("end",)):
        if el.tag == "programme":
            total += 1
            cid = el.get("channel")
            if cid in want or cid in acc:
                progs.setdefault(cid, []).append(el)
            else:
                el.clear()
        elif el.tag == "channel":
            cid = el.get("id") or ""
            raw_names = [(n.text or "") for n in el.findall("display-name")]
            for words in LOOK_FOR:
                if any(all(w in rn.upper() for w in words) for rn in raw_names):
                    FOUND.setdefault(cid, raw_names[:2])
            names = ["".join(c for c in (n.text or "").upper() if c.isalnum()) for n in el.findall("display-name")]
            flat = "".join(c for c in cid.upper() if c.isalnum())
            if "ACCNETWORK" in names or "ACCN" in names or "ACCNETWORK" in flat:
                acc.append(cid)
                channels.setdefault(cid, el)
            elif cid in want:
                channels.setdefault(cid, el)
    return channels, progs, total, acc


def fetch_source(url, want):
    last_err = None
    for attempt in range(1, TRIES + 1):
        try:
            data = download(url)
            chans, progs, total, acc = read_source(data, want)
            wanted_here = [c for c in chans if c in want]
            with_listings = [c for c in wanted_here if progs.get(c)]
            log(f"  try {attempt}: {len(data):,} bytes, {total:,} listings in the file, "
                f"{len(with_listings)}/{len(wanted_here)} of our channels have listings")
            # A file that names our channels but has no listings for them is mid-rewrite (or broken): try again
            if total == 0 or (len(wanted_here) >= 3 and not with_listings):
                raise RuntimeError("the file has channels but (almost) no listings")
            return chans, progs, acc, total
        except Exception as e:
            last_err = e
            log(f"  try {attempt} failed: {e}")
            if attempt < TRIES:
                time.sleep(RETRY_WAIT_S)
    raise RuntimeError(f"{url}: {last_err}")


def load_previous():
    """The guide published now, for carrying listings over and for the coverage check."""
    if not os.path.exists(OUTPUT):
        return {}, {}
    try:
        chans, progs, _, _ = read_source(open(OUTPUT, "rb").read(), _AnyId())
        return chans, progs
    except Exception as e:
        log(f"WARNING couldn't read the previous {OUTPUT}: {e}")
        return {}, {}


class _AnyId:
    def __contains__(self, _):
        return True


def coverage(progs, ids, now):
    """How many of `ids` have something on now or in the next 6 hours."""
    n = 0
    for cid in ids:
        for p in progs.get(cid, ()):
            start, stop = xmltv_time(p.get("start")), xmltv_time(p.get("stop"))
            if start is not None and stop is not None and stop > now and start < now + 6 * 3600:
                n += 1
                break
    return n


def main():
    now = time.time()
    with open("target_ids.txt", "r", encoding="utf-8") as f:
        target_ids = {line.strip() for line in f if line.strip() and not line.startswith("#")}
    want = set(target_ids) | set(CHANNEL_ID_ALIASES.values())

    channels, programmes, acc_candidates, broken, source_info = {}, {}, [], [], {}
    fast_ids = set()
    for url in SOURCES + FAST_SOURCES:
        fast = url in FAST_SOURCES
        log(f"Downloading {url}")
        try:
            chans, progs, acc, total = fetch_source(url, _AnyId() if fast else want)
            if fast:
                fast_ids |= set(chans)
                acc = []
        except Exception as e:
            log(f"WARNING {e}")
            broken.append(url)
            source_info[url] = {"ok": False, "error": str(e)[:300]}
            continue
        source_info[url] = {"ok": True, "last_modified": LAST_MODIFIED.get(url, ""), "listings_in_file": total}
        for cid, el in chans.items():
            channels.setdefault(cid, el)
        for cid, lst in progs.items():
            programmes.setdefault(cid, []).extend(lst)
        acc_candidates += [c for c in acc if c not in acc_candidates]

    missing_required = [u for u in broken if u in REQUIRED]
    if missing_required:
        log(f"ERROR required sources had no listings after {TRIES} tries: {missing_required}")
        log("The published guide is left as it is.")
        sys.exit(1)

    # Old ids that a source renamed
    for legacy_id, current_id in CHANNEL_ID_ALIASES.items():
        if current_id in channels:
            alias = copy.deepcopy(channels[current_id]); alias.set("id", legacy_id)
            channels[legacy_id] = alias
            programmes[legacy_id] = programmes.get(current_id, [])
            log(f"EPG_ALIAS {legacy_id} -> {current_id}")
        else:
            log(f"WARNING alias source missing: {current_id}")

    # ACC Network has different ids in different guides: publish ACC.Network.us from whichever has the most listings
    acc_source = max(acc_candidates, key=lambda c: len(programmes.get(c, [])), default=None)
    if acc_source and programmes.get(acc_source):
        alias = copy.deepcopy(channels[acc_source]); alias.set("id", "ACC.Network.us")
        channels["ACC.Network.us"] = alias
        programmes["ACC.Network.us"] = programmes[acc_source]
        target_ids.add("ACC.Network.us")
        log(f"EPG_ALIAS ACC.Network.us -> {acc_source} ({len(programmes[acc_source])} listings)")
    else:
        log(f"WARNING ACC Network has no listings upstream; candidates={acc_candidates}")

    # West feeds: the East feed's listings, shifted later
    for west_id, (east_id, hours) in SHIFTED_IDS.items():
        if east_id not in channels or not programmes.get(east_id):
            log(f"WARNING shifted source missing: {east_id} (for {west_id})")
            continue
        ch = copy.deepcopy(channels[east_id]); ch.set("id", west_id)
        for dn in ch.findall("display-name"):
            dn.text = f"{dn.text or ''} West".strip()
        shifted = []
        for p in programmes[east_id]:
            start, stop = xmltv_time(p.get("start")), xmltv_time(p.get("stop"))
            if start is None or stop is None:
                continue
            q = copy.deepcopy(p)
            q.set("channel", west_id)
            q.set("start", xmltv_stamp(start + hours * 3600)); q.set("stop", xmltv_stamp(stop + hours * 3600))
            shifted.append(q)
        channels[west_id] = ch
        programmes[west_id] = shifted
        target_ids.add(west_id)
        log(f"EPG_SHIFT {west_id} = {east_id} +{hours}h ({len(shifted)} listings)")

    # Free channels whose own listings run out soon: continue them from another free service's guide (same name)
    def name_key(el):
        n = el.find("display-name")
        return "".join(c for c in (n.text or "").upper() if c.isalnum()) if n is not None else ""
    def last_stop(cid):
        return max((xmltv_time(p.get("stop")) or 0 for p in programmes.get(cid, ())), default=0)
    short = {}
    for cid in fast_ids:
        if cid in channels and last_stop(cid) < now + BACKUP_WHEN_H * 3600:
            k = name_key(channels[cid])
            if k:
                short.setdefault(k, []).append(cid)
    if short:
        log(f"{sum(len(v) for v in short.values())} free channels run out within {BACKUP_WHEN_H}h; looking in the backup guides")
        filled = []
        for url in BACKUP_SOURCES:
            try:
                bchans, bprogs, _, _ = read_source(download(url), _AnyId())
            except Exception as e:
                log(f"WARNING backup {url}: {e}")
                continue
            for bid, bel in bchans.items():
                for cid in short.get(name_key(bel), ()):
                    after = last_stop(cid)
                    extra = []
                    for p in bprogs.get(bid, ()):
                        start, stop = xmltv_time(p.get("start")), xmltv_time(p.get("stop"))
                        if start is None or stop is None or stop <= max(after, now - 3600):
                            continue
                        q = copy.deepcopy(p); q.set("channel", cid)
                        if start < after:
                            q.set("start", xmltv_stamp(after))
                        extra.append(q)
                    if extra:
                        programmes.setdefault(cid, []).extend(extra)
                        filled.append(f"{cid} +{len(extra)} from {url.split('/')[-2]}")
        log(f"BACKUP filled {len(filled)}: {', '.join(filled[:30])}")

    # Carry over: a channel left without anything current keeps the previous guide's still-useful listings
    prev_chans, prev_progs = load_previous()
    # FAST channels: this run's, plus the ones published last time (so a FAST source that fails keeps its listings)
    target_ids |= fast_ids | (set(prev_chans) - want)
    carried = []
    for cid in sorted(target_ids):
        if coverage(programmes, [cid], now):
            continue
        keep = [p for p in prev_progs.get(cid, ()) if (xmltv_time(p.get("stop")) or 0) > now - KEEP_ENDED_H * 3600]
        if keep:
            programmes[cid] = keep
            if cid not in channels and cid in prev_chans:
                channels[cid] = prev_chans[cid]
            carried.append(cid)
    if carried:
        log(f"CARRIED {len(carried)} channels from the previous guide: {', '.join(carried[:20])}{' …' if len(carried) > 20 else ''}")

    # Filler listings for channels no guide covers
    def xt(t):
        return datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%d%H%M%S +0000")
    block = FILLER_BLOCK_H * 3600
    first = int(now // block) * block - block
    fillers = [(cid, cid.replace("MC: ", "Music Choice "), "Non-stop music videos.", "Music") for cid in FILLER_IDS]
    fillers += [(cid, cid, "Around-the-clock movies." if "MOVIES" in cid or "STAR WARS" in cid or "AMERICAN PIE" in cid
                 or "MARVEL" in cid else "Around-the-clock episodes.", "Movie" if "MOVIES" in cid else "Series")
                for cid in FILLER_247]
    for cid, name, desc, cat in fillers:
        ch = ET.Element("channel", {"id": cid}); ET.SubElement(ch, "display-name").text = name
        channels[cid] = ch
        lst = []
        for t in range(first, int(now) + FILLER_DAYS * 86400, block):
            p = ET.Element("programme", {"channel": cid, "start": xt(t), "stop": xt(t + block)})
            ET.SubElement(p, "title").text = name
            ET.SubElement(p, "desc").text = desc
            ET.SubElement(p, "category").text = cat
            lst.append(p)
        programmes[cid] = lst
        target_ids.add(cid)
    paramount = paramount_listings(now, xt)
    paramount.update(peacock_listings(now, xt))
    paramount.update(dctv_listings(now, xt))
    # Event channels the provider couldn't fill this time: keep what the previous guide had, or show their names
    for cid in PARAMOUNT_IDS + PEACOCK_IDS + DCTV_IDS:
        if cid in paramount or coverage(programmes, [cid], now):
            continue
        lst = []
        for t in range(first, int(now) + FILLER_DAYS * 86400, block):
            p = ET.Element("programme", {"channel": cid, "start": xt(t), "stop": xt(t + block)})
            ET.SubElement(p, "title").text = cid
            ET.SubElement(p, "desc").text = ("Peacock" if "PEACOCK" in cid else "ESPN+" if "ESPN+" in cid else "Paramount+") + " events."
            ET.SubElement(p, "category").text = "Sports"
            lst.append(p)
        paramount[cid] = lst
    for cid, lst in list(nhl_listings(now, xt).items()) + list(nfl_listings(now, xt).items()) + \
            list(nba_listings(now, xt).items()) + list(paramount.items()):
        ch = ET.Element("channel", {"id": cid}); ET.SubElement(ch, "display-name").text = cid
        channels[cid] = ch
        programmes[cid] = lst
        target_ids.add(cid)

    # The playlist's own channels first (including the shifted West feeds and Music Choice fillers, which are not in
    # target_ids.txt), the free (FAST) channels last: apps that stop reading after ~40 MB then only lose FAST listings.
    found = sorted((cid for cid in target_ids if cid in channels), key=lambda c: (c in fast_ids and c not in want, c))
    for cid in sorted(target_ids - set(found)):
        log(f"MISSING_ID {cid}")

    # Checks before publishing
    new_cov = coverage(programmes, found, now)
    old_cov = coverage(prev_progs, target_ids, now)
    blank = [cid for cid in found if not coverage(programmes, [cid], now)]
    log(f"Target IDs: {len(target_ids)}; found: {len(found)}; with listings now or soon: {new_cov} "
        f"(published guide: {old_cov})")
    if blank:
        log(f"BLANK now: {', '.join(blank[:40])}{' …' if len(blank) > 40 else ''}")
    total = sum(len(programmes.get(cid, [])) for cid in found)
    if len(found) < 50 or total < 1000:
        raise RuntimeError(f"Filtered guide unexpectedly small: {len(found)} channels, {total} listings")
    if old_cov and new_cov < old_cov * MIN_COVERAGE_RATIO:
        raise RuntimeError(f"New guide covers {new_cov} channels, the published one {old_cov}: not publishing")

    out = ET.Element("tv", {"generator-info-name": "Josh EPG Filtered Merge"})
    for cid in found:
        out.append(channels[cid])
    count = 0
    for cid in found:
        fast = cid in fast_ids
        keep = []
        for p in programmes.get(cid, ()):
            t0, t1 = xmltv_time(p.get("start")), xmltv_time(p.get("stop"))
            if t0 is None or t1 is None or t1 <= t0:
                continue
            if fast and t0 > now + FAST_AHEAD_H * 3600:
                continue
            keep.append((t0, t1, p))
        # One show at a time: some sources list two shows at the same start, or shows that overlap (the NHL team
        # channels do both), and apps then stack boxes on top of each other. Same start: the shorter one stays.
        # Overlap: the earlier one ends where the next begins.
        keep.sort(key=lambda x: (x[0], x[1]))
        tidy = []
        for t0, t1, p in keep:
            if tidy:
                l0, l1, lp = tidy[-1]
                if t0 == l0:
                    continue
                if t0 < l1:
                    tidy[-1] = (l0, t0, lp)
            tidy.append((t0, t1, p))
        for t0, t1, p in tidy:
            for cr in p.findall("credits"):
                p.remove(cr)
            if p.get("channel") != cid or xmltv_time(p.get("stop")) != t1:
                p = copy.deepcopy(p); p.set("channel", cid)
                if xmltv_time(p.get("stop")) != t1:
                    p.set("stop", xmltv_stamp(t1))
            out.append(p); count += 1
    xml_bytes = ET.tostring(out, encoding="utf-8", xml_declaration=True)
    tmp = OUTPUT + ".tmp"
    with gzip.open(tmp, "wb", compresslevel=9) as f:
        f.write(xml_bytes)
    os.replace(tmp, OUTPUT)
    log(f"Published FILTERED {OUTPUT}: {len(found)} channels, {count} listings, {new_cov} with listings now or soon")

    # Roku apps can't unzip .gz guides, so they get a small plain copy: each show's channel, times, title and
    # description, from 3 hours ago to 30 hours ahead (this runs every 2 hours, so that's always enough).
    roku = ET.Element("tv")
    kept = 0
    for el in out:
        if el.tag != "programme":
            continue
        t0, t1 = xmltv_time(el.get("start")), xmltv_time(el.get("stop"))
        if t0 is None or t1 is None or t1 < now - 3 * 3600 or t0 > now + 30 * 3600:
            continue
        p = ET.SubElement(roku, "programme", {"start": el.get("start"), "stop": el.get("stop"), "channel": el.get("channel")})
        for tag in ("title", "desc"):
            v = el.find(tag)
            if v is not None and (v.text or "").strip():
                ET.SubElement(p, tag).text = v.text.strip()
        kept += 1
    tmp = ROKU_OUTPUT + ".tmp"
    with open(tmp, "wb") as f:
        f.write(ET.tostring(roku, encoding="utf-8", xml_declaration=True))
    os.replace(tmp, ROKU_OUTPUT)
    log(f"Published {ROKU_OUTPUT} for Roku: {kept} listings")

    # How far ahead the listings go: the workflow warns you when they are running out
    ends = {}
    for cid in found:
        stops = [xmltv_time(p.get("stop")) or 0 for p in programmes.get(cid, ())]
        if stops:
            ends[cid] = max(stops)
    day_ahead = sum(1 for cid, e in ends.items() if e > now + 24 * 3600)
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="minutes")
    status = {
        **({"found": {k: v for k, v in sorted(FOUND.items()) if len(k) < 80}} if FOUND else {}),
        "generated_at": iso(now),
        "channels": len(found),
        "with_listings_now_or_soon": new_cov,
        "with_a_day_of_listings_left": day_ahead,
        "listings_end_for_most_channels": iso(sorted(ends.values())[len(ends) // 2]) if ends else None,
        "carried_from_previous_guide": carried,
        "blank_now": blank,
        "sources": source_info,
    }
    with open("guide-status.json", "w", encoding="utf-8") as f:
        json.dump(status, f, indent=2)
    log(f"Channels with at least a day of listings left: {day_ahead} of {new_cov}")


if __name__ == "__main__":
    main()
