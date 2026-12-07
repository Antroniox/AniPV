#!/usr/bin/env python3
"""
Avisa en Discord de los tráileres de los animes de la SIGUIENTE temporada
(datos de la API GraphQL de AniList).

- Sin dependencias: solo la librería estándar de Python 3.8+.
- La temporada actual se calcula con el reloj (UTC); la objetivo es la siguiente.
- Estado en seen_anilist_trailers.json: guarda solo los tráileres ya avisados de la
  temporada objetivo, así que al cambiar de temporada se limpia solo.
- El webhook se lee de la variable de entorno DISCORD_WEBHOOK_URL.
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
MAX_PAGES = 10  # tope de seguridad (50 animes por página); casi nunca se alcanza
EMBED_COLOR = 0x02A9FF

SEASONS = ("WINTER", "SPRING", "SUMMER", "FALL")  # su posición (1-4) se guarda en el JSON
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
MONTHS = dict(enumerate(
    "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(),
    start=1,
))

# El filtro por temporada se hace en el servidor: así se reciben TODOS los animes de la
# temporada objetivo (no solo los más populares de todas las fechas futuras).
QUERY = """
query ($season: MediaSeason, $year: Int, $page: Int) {
  Page(page: $page, perPage: 50) {
    pageInfo { hasNextPage }
    media(
      type: ANIME
      status: NOT_YET_RELEASED
      season: $season
      seasonYear: $year
      sort: [POPULARITY_DESC, ID_DESC]
    ) {
      id
      idMal
      title { romaji english native }
      season
      seasonYear
      startDate { year month day }
      format
      episodes
      genres
      coverImage { large }
      studios(isMain: true) { nodes { name } }
      trailer { id site }
      siteUrl
    }
  }
}
"""

ANILIST_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "User-Agent": "Mozilla/5.0 (compatible; anilist-trailer-bot/1.0)",
}
# Discord/Cloudflare suele bloquear el User-Agent por defecto de urllib
DISCORD_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "DiscordBot (https://example.com, 1.0) anilist-trailer-bot",
}


# --------------------------------------------------------------------------- temporada

def target_season(now=None):
    """Devuelve (temporada, año) de la SIGUIENTE temporada según el reloj UTC."""
    now = now or datetime.now(timezone.utc)
    current = (now.month - 1) // 3  # 0 = invierno ... 3 = otoño
    year = now.year + 1 if current == 3 else now.year
    return SEASONS[(current + 1) % 4], year


# ----------------------------------------------------------------------------- AniList

def retry_after(error, default):
    """Segundos a esperar según la cabecera Retry-After (máximo 60)."""
    try:
        return min(float(error.headers.get("Retry-After")), 60)
    except (TypeError, ValueError):
        return default


def anilist_page(season, year, page, attempts=3):
    """Pide una página a AniList, con reintentos ante fallos temporales (429, 5xx, red)."""
    body = json.dumps({
        "query": QUERY,
        "variables": {"season": season, "year": year, "page": page},
    }).encode("utf-8")

    for attempt in range(attempts):
        req = urllib.request.Request(ANILIST_URL, data=body, headers=ANILIST_HEADERS, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                payload = json.load(resp)
            if payload.get("errors"):
                raise RuntimeError(f"AniList devolvió errores: {payload['errors']}")
            return payload["data"]["Page"]
        except urllib.error.HTTPError as e:
            if (e.code != 429 and e.code < 500) or attempt == attempts - 1:
                raise  # error nuestro (consulta mal formada...) o reintentos agotados
            wait = retry_after(e, 2 * (attempt + 1))
        except OSError:  # sin red, timeout...
            if attempt == attempts - 1:
                raise
            wait = 2 * (attempt + 1)
        time.sleep(wait)


def fetch_season(season, year):
    """Descarga todos los animes por estrenar de esa temporada, de más a menos populares."""
    items = []
    for page in range(1, MAX_PAGES + 1):
        data = anilist_page(season, year, page)
        items += data.get("media") or []
        if not (data.get("pageInfo") or {}).get("hasNextPage"):
            break
        time.sleep(0.8)  # cortesía con el límite de peticiones de AniList
    return items


# ----------------------------------------------------------------------------- Discord

def anime_title(media):
    names = media.get("title") or {}
    return (names.get("english") or names.get("romaji") or names.get("native") or "Anime").strip()


def format_text(media):
    """Ej.: 'TV · 12 ep.' (o solo el formato si no se sabe el nº de episodios)."""
    fmt = media.get("format")
    label = FORMAT_LABELS.get(fmt, fmt or "Por confirmar")
    episodes = media.get("episodes")
    return f"{label} · {episodes} ep." if episodes else label


def start_date_text(media):
    """Fecha de estreno con la precisión que tenga AniList (día, mes o solo año)."""
    date = media.get("startDate") or {}
    year, month, day = date.get("year"), date.get("month"), date.get("day")
    if year and month and day:
        return f"{day} de {MONTHS.get(month, month)} de {year}"
    if year and month:
        return f"{str(MONTHS.get(month, month)).capitalize()} de {year}"
    return str(year) if year else None


def build_embed(media, season_text):
    """Construye el embed de Discord de un anime que ya tiene tráiler de YouTube."""
    title = anime_title(media)
    romaji = ((media.get("title") or {}).get("romaji") or "").strip()
    if romaji and romaji.lower() != title.lower():
        title += f" ({romaji})"

    nodes = (media.get("studios") or {}).get("nodes") or []
    studios = ", ".join(n["name"].strip() for n in nodes if (n.get("name") or "").strip())

    trailer_url = f"https://www.youtube.com/watch?v={media['trailer']['id'].strip()}"
    links = [f"[YouTube]({trailer_url})", f"[AniList]({media.get('siteUrl') or 'https://anilist.co'})"]
    if media.get("idMal"):
        links.append(f"[MyAnimeList](https://myanimelist.net/anime/{media['idMal']})")

    lines = [
        f"**Temporada:** {season_text}",
        f"**Estudio:** {studios[:300] or 'Estudio no especificado'}",
        f"**Formato:** {format_text(media)}",
    ]
    start_date = start_date_text(media)
    if start_date:
        lines.append(f"**Estreno:** {start_date}")
    genres = ", ".join((media.get("genres") or [])[:3])
    if genres:
        lines.append(f"**Géneros:** {genres}")
    lines.append(f"**Enlaces:** {' · '.join(links)}")

    embed = {
        "title": title[:256],
        "url": trailer_url,
        "description": "\n".join(lines)[:4096],
        "color": EMBED_COLOR,
    }
    cover = (media.get("coverImage") or {}).get("large")
    if cover:
        embed["image"] = {"url": cover}
    return embed


def send_embed(embed, retry=True):
    """Envía el embed al webhook; si Discord responde 429 espera y reintenta una vez."""
    body = json.dumps({"username": "AniChart / AniList Bot", "embeds": [embed]}).encode("utf-8")
    req = urllib.request.Request(WEBHOOK_URL, data=body, headers=DISCORD_HEADERS, method="POST")
    try:
        urllib.request.urlopen(req, timeout=20).close()
    except urllib.error.HTTPError as e:
        if e.code != 429 or not retry:
            raise
        try:
            wait = float(json.loads(e.read()).get("retry_after", 2))
        except Exception:
            wait = 2
        time.sleep(wait + 0.5)
        send_embed(embed, retry=False)


# ------------------------------------------------------------------------------ estado

def load_seen():
    """Lee {"idAnime:idTráiler": [año, nº_temporada]} del JSON de estado."""
    try:
        seen = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("seen_entries")
    except (FileNotFoundError, json.JSONDecodeError, AttributeError):
        return {}
    return seen if isinstance(seen, dict) else {}


def save_seen(seen):
    """Guarda el estado de forma atómica (archivo temporal + renombrado)."""
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"seen_entries": seen}, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


# ------------------------------------------------------------------------------- main

def main():
    if not WEBHOOK_URL:
        sys.exit("Falta la variable de entorno DISCORD_WEBHOOK_URL.")

    season, year = target_season()
    rank = [year, SEASONS.index(season) + 1]
    season_text = f"{SEASON_LABELS[season]} {year}"
    print(f"Temporada objetivo: {season_text}")

    stored = load_seen()
    seen = {key: value for key, value in stored.items() if value == rank}  # borra otras temporadas
    cleaned = len(stored) - len(seen)
    changed = cleaned > 0

    media_list = fetch_season(season, year)
    # Doble comprobación por si la API devolviera algo de otra temporada
    candidates = [m for m in media_list if m.get("season") == season and m.get("seasonYear") == year]

    sent = errors = 0
    for media in candidates:
        trailer = media.get("trailer") or {}
        if trailer.get("site") != "youtube" or not trailer.get("id"):
            continue
        key = f"{media['id']}:{trailer['id']}"
        if key in seen:
            continue

        print(f"Tráiler: {anime_title(media)}")
        try:
            send_embed(build_embed(media, season_text))
        except Exception as e:
            errors += 1
            print(f"[!] Error enviando {key}: {e}")  # se reintentará en la próxima ejecución
        else:
            seen[key] = rank
            changed = True
            sent += 1
        time.sleep(1.2)  # respeta el límite de Discord

    if changed:
        save_seen(seen)
    print(
        f"Revisados {len(media_list)} animes · de la temporada objetivo: {len(candidates)} · "
        f"enviados: {sent} · limpiados del JSON: {cleaned}"
    )
    if errors:  # salir con error hace que GitHub te avise por email
        sys.exit(f"{errors} aviso(s) no se pudieron enviar a Discord.")


if __name__ == "__main__":
    main()
