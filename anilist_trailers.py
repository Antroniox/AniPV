#!/usr/bin/env python3
"""
Consulta la API GraphQL de AniList y envía notificaciones a Discord
cuando detecta tráileres de animes de la SIGUIENTE temporada exacta
según el reloj interno, descartando temporadas lejanas y fechas sin confirmar.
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

ORDER_TO_SEASON = {v: k for k, v in SEASON_ORDER.items()}

SEASON_LABELS = {
    "WINTER": "Invierno (WINTER)",
    "SPRING": "Primavera (SPRING)",
    "SUMMER": "Verano (SUMMER)",
    "FALL": "Otoño (FALL)",
}

FORMAT_LABELS = {
    "TV": "TV",
    "TV_SHORT": "TV Corto",
    "MOVIE": "Película",
    "SPECIAL": "Especial",
    "OVA": "OVA",
    "ONA": "ONA",
    "MUSIC": "Música",
}

MONTH_LABELS = {
    1: "enero",
    2: "febrero",
    3: "marzo",
    4: "abril",
    5: "mayo",
    6: "junio",
    7: "julio",
    8: "agosto",
    9: "septiembre",
    10: "octubre",
    11: "noviembre",
    12: "diciembre",
}

# Añadimos startDate y genres para enriquecer el embed sin hacer más llamadas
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
      startDate {
        year
        month
        day
      }
      format
      episodes
      genres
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
    """Calcula la temporada y el año actuales usando el reloj interno en UTC."""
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


def get_next_season(current_season, current_year):
    """Devuelve (siguiente_temporada, año_siguiente_temporada)."""
    order = SEASON_ORDER[current_season]
    if order < 4:
        return ORDER_TO_SEASON[order + 1], current_year
    return "WINTER", current_year + 1


def season_rank(season, year):
    """Devuelve (año, orden_temporada) si están definidos, o None si falta alguno."""
    s = (season or "").strip().upper()
    if s not in SEASON_ORDER or not year:
        return None
    try:
        y = int(year)
    except (TypeError, ValueError):
        return None
    return (y, SEASON_ORDER[s])


def is_exact_next_season(media, target_rank):
    """Devuelve True solo si el anime está por estrenar y pertenece exactamente a target_rank."""
    if media.get("status") != "NOT_YET_RELEASED":
        return False

    med_rank = season_rank(media.get("season"), media.get("seasonYear"))
    if med_rank is None:
        return False

    return med_rank == target_rank


def format_season_text(season, year):
    """Formatea la temporada y el año en un texto legible."""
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


def format_format_and_episodes(media):
    """Devuelve un texto compacto con formato y número de episodios si está disponible."""
    fmt_raw = (media.get("format") or "").strip().upper()
    fmt_text = FORMAT_LABELS.get(fmt_raw, fmt_raw or "Por confirmar")
    episodes = media.get("episodes")

    if episodes:
        return f"{fmt_text} · {episodes} ep."
    return fmt_text


def format_start_date(media):
    """Formatea la fecha de estreno si está disponible en AniList."""
    sd = media.get("startDate") or {}
    year = sd.get("year")
    month = sd.get("month")
    day = sd.get("day")

    if year and month and day:
        month_name = MONTH_LABELS.get(int(month), str(month))
        return f"{int(day)} de {month_name} de {int(year)}"
    if year and month:
        month_name = MONTH_LABELS.get(int(month), str(month))
        return f"{month_name.capitalize()} de {int(year)}"
    if year:
        return str(int(year))
    return None


def fetch_anilist_page(page=1):
    """Solicita una página de resultados a la API GraphQL de AniList."""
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
    """Recorre varias páginas de AniList respetando una breve pausa entre peticiones."""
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
    """Construye y envía el mensaje embed a Discord validando límites y URLs."""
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
    embed_title = f"{main_title}{subtitle}"[:256]

    studios = [
        n["name"].strip()
        for n in ((media.get("studios") or {}).get("nodes") or [])
        if (n.get("name") or "").strip()
    ]
    studio_text = ", ".join(studios)[:300] if studios else "Estudio no especificado"
    season_text = format_season_text(media.get("season"), media.get("seasonYear"))
    format_text = format_format_and_episodes(media)
    start_date_text = format_start_date(media)

    genres = [
        g.strip()
        for g in (media.get("genres") or [])
        if isinstance(g, str) and g.strip()
    ][:3]
    genres_text = ", ".join(genres)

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

    lines = [
        f"**Temporada:** {season_text}",
        f"**Estudio:** {studio_text}",
        f"**Formato:** {format_text}",
    ]
    if start_date_text:
        lines.append(f"**Estreno:** {start_date_text}")
    if genres_text:
        lines.append(f"**Géneros:** {genres_text}")
    lines.append(f"**Enlaces:** {' · '.join(links)}")

    description = "\n".join(lines)[:4096]

    embed = {
        "title": embed_title,
        "url": trailer_url,
        "description": description,
        "color": 0x02A9FF,
    }

    if cover_url.startswith(("http://", "https://")):
        embed["image"] = {"url": cover_url}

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
    """Carga el historial de tráileres vistos desde el archivo JSON."""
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


def prune_irrelevant_entries(seen_entries, target_rank):
    """
    Elimina del JSON las entradas que no pertenecen a la siguiente temporada
    (incluyendo temporadas anteriores/actuales, temporadas más lejanas o sin fecha).
    """
    kept = {}
    removed = 0

    for key, rank_val in seen_entries.items():
        if isinstance(rank_val, (list, tuple)) and len(rank_val) == 2:
            try:
                r = (int(rank_val[0]), int(rank_val[1]))
            except (TypeError, ValueError):
                r = None
        else:
            r = None

        if r != target_rank:
            removed += 1
            continue

        kept[str(key)] = [r[0], r[1]]

    if len(kept) > 500:
        trimmed_keys = list(kept.keys())[-500:]
        removed += len(kept) - len(trimmed_keys)
        kept = {k: kept[k] for k in trimmed_keys}

    return kept, removed


def save_state(state):
    """Guarda el estado en disco de forma atómica usando un archivo temporal."""
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def main():
    if not WEBHOOK_URL:
        sys.exit("Falta la variable de entorno DISCORD_WEBHOOK_URL.")

    current_season, current_year = get_current_season_clock()
    next_season, next_year = get_next_season(current_season, current_year)
    target_rank = (next_year, SEASON_ORDER[next_season])

    print(
        f"Reloj interno -> Actual: {format_season_text(current_season, current_year)} · "
        f"Siguiente temporada objetivo: {format_season_text(next_season, next_year)}"
    )

    state = load_state()
    seen_entries, removed_count = prune_irrelevant_entries(
        state.get("seen_entries") or {}, target_rank
    )
    changed = removed_count > 0

    media_list = fetch_all_media(max_pages=2)
    sent = 0

    target_media = [m for m in media_list if is_exact_next_season(m, target_rank)]

    print(f"=== Temporada objetivo: {format_season_text(next_season, next_year)} ===")

    for media in target_media:
        trailer = media.get("trailer") or {}
        if trailer.get("site") != "youtube" or not trailer.get("id"):
            continue

        key = f"{media['id']}:{trailer['id']}"
        if key in seen_entries:
            continue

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

        seen_entries[key] = [target_rank[0], target_rank[1]]
        changed = True
        sent += 1
        time.sleep(1.2)

    if changed:
        seen_entries, extra_removed = prune_irrelevant_entries(seen_entries, target_rank)
        removed_count += extra_removed
        state["seen_entries"] = seen_entries
        save_state(state)

    print(
        f"Revisados {len(media_list)} animes · siguiente temporada: {len(target_media)} · "
        f"enviados: {sent} · limpiados del JSON: {removed_count}"
    )


if __name__ == "__main__":
    main()
