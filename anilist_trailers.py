#!/usr/bin/env python3
"""
Consulta la API GraphQL de AniList y envía notificaciones a Discord
cuando detecta tráileres de animes por estrenar, ordenados por temporada
mediante un reloj interno y limpiando del JSON la temporada actual y anteriores.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
STATE_FILE = Path(__file__).with_name("seen_anilist_trailers.json")
ANILIST_URL = "https://graphql.anilist.co"

SEASON_ORDER = {
    "WINTER": 1,
    "SPRING": 2,
    "SUMMER": 3,
    "FALL": 4,
}

SEASON_LABELS = {
    "WINTER": "Invierno (WINTER)",
    "SPRING": "Primavera (SPRING)",
    "SUMMER": "Verano (SUMMER)",
    "FALL": "Otoño (FALL)",
}

# Añadimos idMal para generar el enlace directo a MyAnimeList sin llamadas extra
QUERY = """
query ($page: Int) {
  Page(page: $page, perPage: 50) {
    pageInfo {
      hasNextPage
    }
    media(
      type: ANIME
      status: NOT_YET_RELEASED
      sort: [POPULARITY_DESC, ID_DESC]
    ) {
      id
      idMal
      title {
        romaji
        english
        native
      }
      status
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


def get_current_season_clock():
    now = datetime.now(timezone.utc)
    month = now.month
    year = now.year

    if month <= 3:
        season = "WINTER"
    elif month <= 6:
        season = "SPRING"
    elif month <= 9:
        season = "SUMMER"
    else:
        season = "FALL"

    return season, year


def season_rank(season, year):
    if not season or not year or season not in SEASON_ORDER:
        return (9999, 99)
    return (int(year), SEASON_ORDER[season])


def is_strictly_future_season(media, current_season, current_year):
    if media.get("status") != "NOT_YET_RELEASED":
        return False

    cur_rank = season_rank(current_season, current_year)
    med_rank = season_rank(media.get("season"), media.get("seasonYear"))

    if med_rank != (9999, 99):
        return med_rank > cur_rank

    return True


def format_season_text(season, year):
    s = (season or "").strip().upper()
    y = str(year or "").strip()
    season_name = SEASON_LABELS.get(s, s)

    if season_name and y:
        return f"{season_name} {y}"
    if season_name:
        return season_name
    if y:
        return y
    return "Temporada por confirmar"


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
    # Título sin emoji de película, limitado a 256 caracteres
    embed_title = f"{main_title}{subtitle}"[:256]

    studios = [
        n["name"].strip()
        for n in ((media.get("studios") or {}).get("nodes") or [])
        if (n.get("name") or "").strip()
    ]
    studio_text = ", ".join(studios)[:300] if studios else "Estudio no especificado"
    season_text = format_season_text(media.get("season"), media.get("seasonYear"))

    trailer_id = trailer["id"].strip()
    trailer_url = f"https://www.youtube.com/watch?v={trailer_id}"

    raw_anilist_url = (media.get("siteUrl") or "https://anilist.co").strip()
    anilist_url = (
        raw_anilist_url
        if raw_anilist_url.startswith(("http://", "https://"))
        else "https://anilist.co"
    )

    links = [f"[YouTube]({trailer_url})", f"[AniList]({anilist_url})"]
    mal_id = media.get("idMal")
    if mal_id:
        links.append(f"[MyAnimeList](https://myanimelist.net/anime/{mal_id})")

    cover_url = ((media.get("coverImage") or {}).get("large") or "").strip()

    description = (
        f"**Temporada:** {season_text}\n"
        f"**Estudio:** {studio_text}\n"
        f"**Enlaces:** {' · '.join(links)}"
    )[:4096]

    embed = {
        "title": embed_title,
        "url": trailer_url,
        "description": description,
        "color": 0x02A9FF,
    }

    # Imagen grande en el embed en lugar de miniatura lateral
    if cover_url.startswith(("http://", "https://")):
        embed["image"] = {"url": cover_url}

    # Sin "content" arriba para que solo se muestre el embed limpio
    payload = {
        "username": "AniChart / AniList Bot",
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
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {"seen_entries": {}}

    if isinstance(raw.get("seen_entries"), dict):
        return {"seen_entries": raw["seen_entries"]}

    seen_entries = {}
    for k in raw.get("seen_keys") or []:
        seen_entries[str(k)] = [9999, 99]
    return {"seen_entries": seen_entries}


def prune_old_entries(seen_entries, current_season, current_year):
    cur_rank = season_rank(current_season, current_year)
    kept = {}
    removed = 0

    for key, rank_val in seen_entries.items():
        if isinstance(rank_val, (list, tuple)) and len(rank_val) == 2:
            r = (int(rank_val[0]), int(rank_val[1]))
        else:
            r = (9999, 99)

        if r != (9999, 99) and r <= cur_rank:
            removed += 1
            continue

        kept[str(key)] = [r[0], r[1]]

    if len(kept) > 500:
        trimmed_keys = list(kept.keys())[-500:]
        removed += len(kept) - len(trimmed_keys)
        kept = {k: kept[k] for k in trimmed_keys}

    return kept, removed


def save_state(state):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def main():
    if not WEBHOOK_URL:
        sys.exit("Falta la variable de entorno DISCORD_WEBHOOK_URL.")

    current_season, current_year = get_current_season_clock()
    print(f"Reloj interno -> Temporada actual: {format_season_text(current_season, current_year)}")

    state = load_state()
    seen_entries, removed_count = prune_old_entries(
        state.get("seen_entries") or {}, current_season, current_year
    )
    changed = removed_count > 0

    media_list = fetch_all_media(max_pages=2)
    sent = 0

    future_media = [
        m for m in media_list if is_strictly_future_season(m, current_season, current_year)
    ]
    ordered_media = sorted(
        future_media,
        key=lambda m: season_rank(m.get("season"), m.get("seasonYear")),
    )

    last_group = None
    for media in ordered_media:
        trailer = media.get("trailer") or {}
        if trailer.get("site") != "youtube" or not trailer.get("id"):
            continue

        key = f"{media['id']}:{trailer['id']}"
        if key in seen_entries:
            continue

        med_rank = season_rank(media.get("season"), media.get("seasonYear"))
        season_label = format_season_text(media.get("season"), media.get("seasonYear"))
        if med_rank != last_group:
            print(f"=== Temporada: {season_label} ===")
            last_group = med_rank

        title_obj = media.get("title") or {}
        anime_title = (
            title_obj.get("english")
            or title_obj.get("romaji")
            or title_obj.get("native")
            or key
        )
        print(f"Trailer [{anime_title}]")

        try:
            send_discord_embed(media)
        except Exception as e:
            print(f"[!] Error enviando {anime_title}: {e}")
            time.sleep(1.2)
            continue

        seen_entries[key] = [med_rank[0], med_rank[1]]
        changed = True
        sent += 1
        time.sleep(1.2)

    if changed:
        seen_entries, extra_removed = prune_old_entries(
            seen_entries, current_season, current_year
        )
        removed_count += extra_removed
        state["seen_entries"] = seen_entries
        save_state(state)

    print(
        f"Revisados {len(media_list)} animes · futuros: {len(future_media)} · "
        f"enviados: {sent} · limpiados del JSON: {removed_count}"
    )


if __name__ == "__main__":
    main()
