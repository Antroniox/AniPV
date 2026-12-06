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

# URL del webhook de Discord obtenida desde las variables de entorno / GitHub Secrets
WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

# Archivo JSON en el mismo directorio para guardar el estado y evitar duplicados
STATE_FILE = Path(__file__).with_name("seen_anilist_trailers.json")

# Endpoint público de la API GraphQL de AniList
ANILIST_URL = "https://graphql.anilist.co"

# Orden numérico de las temporadas para poder compararlas cronológicamente
SEASON_ORDER = {
    "WINTER": 1,
    "SPRING": 2,
    "SUMMER": 3,
    "FALL": 4,
}

# Etiquetas legibles para mostrar la temporada en logs y embeds
SEASON_LABELS = {
    "WINTER": "Invierno (WINTER)",
    "SPRING": "Primavera (SPRING)",
    "SUMMER": "Verano (SUMMER)",
    "FALL": "Otoño (FALL)",
}

# Consulta GraphQL: pide solo animes aún no estrenados (NOT_YET_RELEASED)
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

# Cabeceras HTTP para enviar el payload JSON al webhook de Discord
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


def season_rank(season, year):
    """Devuelve una tupla (año, orden_temporada) para ordenar o comparar fechas."""
    if not season or not year or season not in SEASON_ORDER:
        # Si aún no tiene temporada/año asignados, se envía al final
        return (9999, 99)
    return (int(year), SEASON_ORDER[season])


def is_strictly_future_season(media, current_season, current_year):
    """Comprueba que el anime esté por estrenar y pertenezca a una temporada futura."""
    if media.get("status") != "NOT_YET_RELEASED":
        return False

    cur_rank = season_rank(current_season, current_year)
    med_rank = season_rank(media.get("season"), media.get("seasonYear"))

    # Si tiene temporada y año definidos, excluimos temporada actual y anteriores
    if med_rank != (9999, 99):
        return med_rank > cur_rank

    # Si aún no tiene temporada confirmada pero está pendiente de estreno, se admite
    return True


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

    # Priorizamos título en inglés, luego romaji y por último nativo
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
    # Discord limita el título del embed a 256 caracteres
    embed_title = f"🎬 {main_title}{subtitle}"[:256]

    # Obtenemos estudios principales y limitamos longitud
    studios = [
        n["name"].strip()
        for n in ((media.get("studios") or {}).get("nodes") or [])
        if (n.get("name") or "").strip()
    ]
    studio_text = ", ".join(studios)[:300] if studios else "Estudio no especificado"
    season_text = format_season_text(media.get("season"), media.get("seasonYear"))

    # Construimos y validamos enlaces
    trailer_id = trailer["id"].strip()
    trailer_url = f"https://www.youtube.com/watch?v={trailer_id}"
    raw_anilist_url = (media.get("siteUrl") or "https://anilist.co").strip()
    anilist_url = (
        raw_anilist_url
        if raw_anilist_url.startswith(("http://", "https://"))
        else "https://anilist.co"
    )
    cover_url = ((media.get("coverImage") or {}).get("large") or "").strip()

    # Discord limita la descripción del embed a 4096 caracteres
    description = (
        f"**Temporada:** {season_text}\n"
        f"**Estudio:** {studio_text}\n"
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
        # Si Discord aplica rate limit (HTTP 429), esperamos lo indicado y reintentamos una vez
