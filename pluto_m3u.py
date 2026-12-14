"""Pluto TV playlists with working links.

Pluto's stream links need a session token that lasts 24 hours, so a saved playlist stops working after a day
(the links in other people's Pluto playlists are usually expired). This runs with the guide (every 2 hours) and
writes fresh playlists, so the links in them always work.

The links are Pluto's own (each player opens its own stream with them). Josh IPTV reloads this list every
2 hours, so they never run out.

pluto-comedy.m3u: Pluto TV's US Comedy channels, in Pluto's order and numbering. The tvg-ids are Pluto's channel
ids, the same ids as the guide (guide.xml.gz), so every channel has its listings.
"""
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
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def get(url, token=None):
    h = {"User-Agent": UA, "Origin": "https://pluto.tv", "Referer": "https://pluto.tv/"}
    if token:
        h["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
        return json.load(r)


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
                lines.append(url)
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
