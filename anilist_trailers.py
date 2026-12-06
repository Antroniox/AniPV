#!/usr/bin/env python3
"""
Consulta la API de AniList (base de datos de AniChart) y avisa por Discord
cuando detecta tráileres de animes próximos o en emisión.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
STATE_FILE = Path(__file__).with_name("seen_anilist_trailers.json")
ANILIST_URL = "https://graphql.anilist.co"

# Consultamos animes próximos a estrenar y en emisión que tengan tráiler
QUERY = """
query ($page: Int) {
  Page(page: $page, perPage: 50) {
    pageInfo {
      hasNextPage
    }
    media(
      type: ANIME
      status_in: [NOT_YET_RELEASED, RELEASING]
      sort: [POPULARITY_DESC, ID_DESC]
    ) {
      id
      title {
        romaji
        english
        native
      }
      season
      seasonYear
      format
      episodes
      coverImage {
        large
      }
      studios(isMain: true) {
        nodes {
          name
        }
      }
      trailer {
        id
        site
        thumbnail
      }
      siteUrl
    }
  }
}
"""

DISCORD_HEADERS = {
    "User-Agent": "DiscordBot (https://example.com, 1.0) anilist-trailer-bot",
    "Content-Type": "application/json",
}


def fetch_anilist_page(page=1):
    payload = json.dumps({"query": QUERY, "variables": {"page": page}}).encode("utf-8")
    req = urllib.request.Request(
        ANILIST_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; anilist-trailer-bot/1.0)",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_all_media(max_pages=2):
    items = []
    for page in range(1, max_pages + 1):
        data = fetch_anilist_page(page=page)
        page_data = (data.get("data") or {}).get("Page") or {}
        media_list = page_data.get("media") or []
        items.extend(media_list)
        if not (page_data.get("pageInfo") or {}).get("hasNextPage"):
            break
        time.sleep(0.8)
    return items


def send_discord_embed(media, retry=True):
    trailer = media.get("trailer") or {}
    if trailer.get("site") != "youtube" or not trailer.get("id"):
        return False

    title_obj = media.get("title") or {}
    main_title = (
        title_obj.get("english")
        or title_obj.get("romaji")
        or title_obj.get("native")
        or "Anime"
    ).strip()
    romaji_title = (title_obj.get("romaji") or "").strip()
    subtitle = (
        f" ({romaji_title})"
        if romaji_title and romaji_title.lower() != main_title.lower()
        else ""
    )
    embed_title = f"🎬 {main_title}{subtitle}"[:256]

    studios = [
        n["name"].strip()
        for n in ((media.get("studios") or {}).get("nodes") or [])
        if (n.get("name") or "").strip()
    ]
    studio_text = ", ".join(studios)[:300] if studios else "Estudio no especificado"

    season = (media.get("season") or "").strip()
    year = str(media.get("seasonYear") or "").strip()
    season_text = f"{season} {year}".strip() or "Por confirmar"

    trailer_id = trailer["id"].strip()
    trailer_url = f"https://www.youtube.com/watch?v={trailer_id}"
    raw_anilist_url = (media.get("siteUrl") or "https://anilist.co").strip()
    anilist_url = raw_anilist_url if raw_anilist_url.startswith(("http://", "https://")) else "https://anilist.co"
    cover_url = ((media.get("coverImage") or {}).get("large") or "").strip()

    description = (
        f"**Estudio:** {studio_text}\n"
        f"**Temporada:** {season_text}\n"
        f"**Tráiler:** [Ver en YouTube]({trailer_url}) · [Ficha en AniList]({anilist_url})"
    )[:4096]

    embed = {
        "title": embed_title,
        "url": trailer_url,
        "description": description,
        "color": 0x02A9FF,
    }
    if cover_url.startswith(("http://", "https://")):
        embed["thumbnail"] = {"url": cover_url}

    payload = {
        "username": "AniChart / AniList Bot",
        "content": trailer_url[:2000],
        "embeds": [embed],
    }

    req = urllib.request.Request(
        WEBHOOK_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers=DISCORD_HEADERS,
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=20).close()
        return True
    except urllib.error.HTTPError as e:
        if e.code == 429 and retry:
            try:
                wait = float(json.loads(e.read()).get("retry_after", 2))
            except Exception:
                wait = 2
            time.sleep(wait + 0.5)
            return send_discord_embed(media, retry=False)
        raise


def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {"seen_keys": []}


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(STATE_FILE)


def main():
    if not WEBHOOK_URL:
        sys.exit("Falta la variable de entorno DISCORD_WEBHOOK_URL.")

    state = load_state()
    seen = set(state.get("seen_keys") or [])

    media_list = fetch_all_media(max_pages=2)
    sent = 0
    changed = False

    # Recorremos en orden inverso para avisar de los más recientes/populares con orden lógico
    for media in reversed(media_list):
        trailer = media.get("trailer") or {}
        if trailer.get("site") != "youtube" or not trailer.get("id"):
            continue

        # Guardamos la combinación anime_id + trailer_id por si un anime cambia de tráiler
        key = f"{media['id']}:{trailer['id']}"
        if key in seen:
            continue

        title_obj = media.get("title") or {}
        anime_title = title_obj.get("english") or title_obj.get("romaji") or title_obj.get("native") or key
        print(f"Trailer [{anime_title}]")

        try:
            send_discord_embed(media)
        except Exception as e:
            print(f"[!] Error enviando {anime_title}: {e}")
            time.sleep(1.2)
            continue

        seen.add(key)
        changed = True
        sent += 1
        time.sleep(1.2)

    if changed:
        state["seen_keys"] = sorted(seen)[-500:]
        save_state(state)

    print(f"Revisados {len(media_list)} animes · tráileres enviados: {sent}")


if __name__ == "__main__":
    main()
