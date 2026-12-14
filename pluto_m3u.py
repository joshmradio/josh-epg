"""Pluto TV playlists with working links.

Pluto's stream links need a session token that lasts 24 hours, so a saved playlist stops working after a day
(the links in other people's Pluto playlists are usually expired). This runs with the guide (every 2 hours) and
writes fresh playlists, so the links in them always work.

Each channel gets its own small stream file, pluto/<channel id>.m3u8, rewritten every run with fresh links. The
playlists point at those files, so a playlist (or one line copied from it into your own playlist) never expires.

pluto-comedy.m3u: Pluto TV's US Comedy channels, in Pluto's order and numbering. The tvg-ids are Pluto's channel
ids, the same ids as the guide (guide.xml.gz), so every channel has its listings.
"""
import os
import re
import json
import sys
import urllib.parse
import urllib.request
import uuid

BOOT = "https://boot.pluto.tv/v4/start"
CHANNELS = "https://service-channels.clusters.pluto.tv/v2/guide/channels"
CATEGORIES = "https://service-channels.clusters.pluto.tv/v2/guide/categories"
GUIDE = "https://raw.githubusercontent.com/joshmradio/josh-epg/main/guide.xml.gz"
# file -> Pluto categories in it (as Pluto names them on pluto.tv/us/watch/live-tv)
PLAYLISTS = {"pluto-comedy.m3u": ["Comedy"]}
RAW = "https://raw.githubusercontent.com/joshmradio/josh-epg/main/pluto/"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def get(url, token=None):
    h = {"User-Agent": UA, "Origin": "https://pluto.tv", "Referer": "https://pluto.tv/"}
    if token:
        h["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
        return json.load(r)


def fetch_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Origin": "https://pluto.tv", "Referer": "https://pluto.tv/"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8")


def write_master(cid, url):
    """The channel's Pluto master playlist with its links made absolute (they carry the day-long token)."""
    text = fetch_text(url)
    if "#EXT-X-STREAM-INF" not in text:
        raise RuntimeError("not a master playlist")
    out = []
    for line in text.splitlines():
        if line and not line.startswith("#"):
            line = urllib.parse.urljoin(url, line)
        elif 'URI="' in line:
            line = re.sub(r'URI="([^"]+)"', lambda m: 'URI="' + urllib.parse.urljoin(url, m.group(1)) + '"', line)
        out.append(line)
    os.makedirs("pluto", exist_ok=True)
    with open(f"pluto/{cid}.m3u8", "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def main():
    q = urllib.parse.urlencode({
        "appName": "web", "appVersion": "9.0.0", "deviceVersion": "131.0.0", "deviceModel": "web",
        "deviceMake": "chrome", "deviceType": "web", "clientID": str(uuid.uuid4()), "clientModelNumber": "1.0.0",
        "serverSideAds": "false"})
    boot = get(f"{BOOT}?{q}")
    token, params, stitcher = boot["sessionToken"], boot["stitcherParams"], boot["servers"]["stitcher"]
    cats = get(CATEGORIES, token)
    cats = cats.get("data", cats) if isinstance(cats, dict) else cats
    by_name = {c["name"]: c.get("channelIDs", []) for c in cats}
    for fname, wanted in PLAYLISTS.items():
        lines = [f'#EXTM3U url-tvg="{GUIDE}"']
        n = 0
        for cat in wanted:
            ids = by_name.get(cat)
            if not ids:
                print(f"WARNING Pluto has no category {cat!r}; it has {sorted(by_name)}")
                continue
            chs = get(f"{CHANNELS}?channelIds={','.join(ids)}&offset=0&limit=1000&sort=number:asc", token)
            chs = chs.get("data", chs) if isinstance(chs, dict) else chs
            for c in chs:
                cid, name = c["id"], c["name"]
                logo = f"https://images.pluto.tv/channels/{cid}/colorLogoPNG.png"
                url = (f"{stitcher}/v2/stitch/hls/channel/{cid}/master.m3u8?{params}"
                       f"&jwt={token}&masterJWTPassthrough=true")
                lines.append(f'#EXTINF:-1 tvg-id="{cid}" tvg-chno="{c.get("number", "")}" tvg-name="{name}" '
                             f'tvg-logo="{logo}" group-title="{cat}",{name}')
                try:
                    write_master(cid, url)
                except Exception as e:
                    print(f"WARNING {name}: {e}")
                    if not os.path.exists(f"pluto/{cid}.m3u8"):
                        continue
                lines.append(RAW + cid + ".m3u8")
                n += 1
        if n == 0:
            print(f"WARNING {fname}: no channels, left as it was")
            continue
        with open(fname, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"{fname}: {n} channels")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:          # the guide still publishes; yesterday's playlist stays until the next run
        print(f"WARNING Pluto playlists not updated: {e}")
        sys.exit(0)
