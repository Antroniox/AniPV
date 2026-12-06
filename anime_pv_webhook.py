#!/usr/bin/env python3
"""
Avisa en Discord (vía webhook) cuando un canal oficial de anime en YouTube
sube un PV / trailer / teaser.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

CHANNELS = {
    "KADOKAWA Anime":                "UCY5fcqgSrQItPAX_Z5Frmwg",
    "TOHO animation":                "UC14Yc2Qv92DMuyNRlHvpo2Q",
    "Aniplex":                       "UC14QT5j2nQI8lKBCGtrrBQA",
    "Bandai Namco Filmworks":        "UCQ5URCSs1f5Cz9rh-cDGxNQ",
    "Toei Animation (JP)":           "UCLhgIX2L5ZCaWdlaxR_oTAg",
    "Aniplex USA":                   "UCDb0peSmF5rLX7BvuTcJfCw",
    "Toei Animation (Global/LatAm)": "UCQYYekTKCb1y12sas08T6gQ",
    "Crunchyroll":                   "UC6pGDc4bFGD1_36IKv3FnYg",
    "Muse Asia":                     "UCGbshtvS9t-8CW11W7TooQg",
    "Ani-One Asia":                  "UC0wNSTMWIL3qaorLx0jie6A",
    "Netflix Anime":                 "UCBSs9x2KzSLhyyA9IKyt4YA",
    "Crunchyroll en Español":        "UC-5MT-BUxTzkPTWMediyV0w",
    "SelectaVisión (España)":        "UCwUeTOXP3DD9DIvHttowuSA",
}

KEYWORDS = re.compile(
    r"(?<![A-Za-z])PV(?![A-Za-z])"
    r"|(?i:trailer|tráiler|teaser)"
    r"|予告|特報|ティザー"
)

EXCLUDE = re.compile(r"次回予告|(?i:next\s+episode)")
MAX_AGE_HOURS = int(os.environ.get("MAX_AGE_HOURS") or 72)
CHECK_INTERVAL_SECONDS = int(os.environ.get("CHECK_INTERVAL_SECONDS") or 300)
STATE_FILE = Path(__file__).with_name("seen_videos.json")

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}
FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
YT_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; anime-pv-webhook/1.0)"}
DISCORD_HEADERS = {
    "User-Agent": "DiscordBot (https://example.com, 1.0) anime-pv-webhook",
    "Content-Type": "application/json",
}
CHANNEL_ID_RE = re.compile(r"^UC[\w-]{22}$")


def parse_feed(xml_bytes):
    root = ET.fromstring(xml_bytes)
    videos = []
    for entry in root.findall("atom:entry", NS):
        link = entry.find("atom:link", NS)
        videos.append(
            {
                "id": entry.findtext("yt:videoId", default="", namespaces=NS),
                "title": entry.findtext("atom:title", default="", namespaces=NS),
                "url": link.get("href") if link is not None else "",
                "published": entry.findtext("atom:published", default="", namespaces=NS),
            }
        )
    return videos


def fetch_feed(channel_id, attempts=3):
    req = urllib.request.Request(FEED_URL.format(channel_id), headers=YT_HEADERS)
    for i in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return parse_feed(resp.read())
        except Exception:
            if i == attempts - 1:
                raise
            time.sleep(2 * (i + 1))


def send_to_discord(content, retry=True):
    data = json.dumps({"content": content, "username": "Anime PV Bot"}).encode()
    req = urllib.request.Request(WEBHOOK_URL, data=data, headers=DISCORD_HEADERS, method="POST")
    try:
        urllib.request.urlopen(req, timeout=20).close()
    except urllib.error.HTTPError as e:
        if e.code == 429 and retry:
            try:
                wait = float(json.loads(e.read()).get("retry_after", 2))
            except Exception:
                wait = 2
            time.sleep(wait + 0.5)
            return send_to_discord(content, retry=False)
        raise


def is_promo(title):
    return bool(KEYWORDS.search(title)) and not EXCLUDE.search(title)


def is_too_old(published):
    try:
        dt = datetime.fromisoformat(published)
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - dt > timedelta(hours=MAX_AGE_HOURS)


def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(STATE_FILE)


def force_latest_pvs(state):
    """Fuerza el envío del PV/trailer más reciente de cada canal que tenga alguno."""
    res = {"changed": False, "feed_errors": 0, "send_errors": 0, "sent": 0}
    for name, cid in CHANNELS.items():
        try:
            videos = fetch_feed(cid)
        except Exception as e:
            print(f"[!] {name}: error leyendo feed ({e})")
            res["feed_errors"] += 1
            continue

        promos = [v for v in videos if v["id"] and is_promo(v["title"])]
        announced = list(state.get(cid) or [])
        known = set(announced)

        # Guardamos todos los promos actuales como vistos para no repetirlos luego
        for p in promos:
            if p["id"] not in known:
                announced.append(p["id"])
                known.add(p["id"])
                res["changed"] = True

        # Enviamos el más reciente de este canal (si existe)
        if promos:
            latest = promos[0]
            print(f"[FORZADO] {name}: {latest['title']}")
            try:
                send_to_discord(f"🎬 **{name}**\n{latest['title']}\n{latest['url']}")
                res["sent"] += 1
                time.sleep(1.5)
            except Exception as e:
                print(f"[!] Error enviando a Discord: {e}")
                res["send_errors"] += 1

        state[cid] = announced[-100:]
    return res


def check_all(state):
    res = {"changed": False, "feed_errors": 0, "send_errors": 0, "sent": 0}
    for name, cid in CHANNELS.items():
        if not CHANNEL_ID_RE.match(cid):
            res["feed_errors"] += 1
            continue
        try:
            videos = fetch_feed(cid)
        except Exception as e:
            print(f"[!] {name}: no pude leer el feed ({e})")
            res["feed_errors"] += 1
            continue

        announced = state.get(cid)
        first_run = announced is None
        announced = list(announced or [])
        known = set(announced)
        if first_run:
            res["changed"] = True

        for v in reversed(videos):
            if not v["id"] or v["id"] in known or not is_promo(v["title"]):
                continue
            if first_run:
                announced.append(v["id"])
                known.add(v["id"])
                continue
            if is_too_old(v["published"]):
                continue

            print(f"[+] {name}: {v['title']}")
            try:
                send_to_discord(f"🎬 **{name}**\n{v['title']}\n{v['url']}")
            except Exception as e:
                print(f"[!] Error enviando a Discord: {e}")
                res["send_errors"] += 1
                continue

            announced.append(v["id"])
            known.add(v["id"])
            res["changed"] = True
            res["sent"] += 1
            time.sleep(1)

        state[cid] = announced[-100:]
    return res


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--force-latest", action="store_true")
    args = parser.parse_args()

    if not WEBHOOK_URL:
        sys.exit("Falta DISCORD_WEBHOOK_URL.")

    state = load_state()

    if args.force_latest:
        res = force_latest_pvs(state)
        if res["changed"]:
            save_state(state)
        print(f"Forzado completado · avisos enviados: {res['sent']}")
        return

    while True:
        res = check_all(state)
        if res["changed"]:
            save_state(state)
        print(f"Revisados {len(CHANNELS)} canales · avisos enviados: {res['sent']}")
        if args.once:
            if res["feed_errors"] == len(CHANNELS):
                sys.exit("Ningún feed respondió.")
            if res["send_errors"]:
                sys.exit("Error enviando a Discord.")
            break
        time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
