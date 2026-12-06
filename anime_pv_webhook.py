#!/usr/bin/env python3
"""
Avisa en Discord (vía webhook) cuando un canal oficial de anime en YouTube
sube un PV / trailer / teaser.

- Sin dependencias: solo la librería estándar de Python 3.8+.
- Usa los feeds RSS de YouTube (no hace falta API key).
- El webhook se lee SIEMPRE de la variable de entorno DISCORD_WEBHOOK_URL
  (en GitHub: Settings > Secrets and variables > Actions). No lo pegues aquí.

Uso:
    python anime_pv_webhook.py --once     # una pasada y sale (modo GitHub Actions / cron)
    python anime_pv_webhook.py            # bucle infinito, revisa cada 5 min (PC / VPS)
    python anime_pv_webhook.py --test     # manda un mensaje de prueba al webhook
    python anime_pv_webhook.py --check    # comprueba que los feeds responden (no envía nada)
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

# ----------------------------------------------------------------------------
# CONFIGURACIÓN
# ----------------------------------------------------------------------------

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

# Nombre que quieras mostrar -> ID del canal de YouTube (empieza por "UC", 24 caracteres).
# Todos estos IDs se comprobaron contra la página real de cada canal (dic 2026).
CHANNELS = {
    # --- Japón (aquí salen los PV/teasers primero) ---
    "KADOKAWA Anime":                "UCY5fcqgSrQItPAX_Z5Frmwg",
    "TOHO animation":                "UC14Yc2Qv92DMuyNRlHvpo2Q",
    "Aniplex":                       "UC14QT5j2nQI8lKBCGtrrBQA",
    "Bandai Namco Filmworks":        "UCQ5URCSs1f5Cz9rh-cDGxNQ",
    "Toei Animation (JP)":           "UCLhgIX2L5ZCaWdlaxR_oTAg",
    # --- Internacionales / en inglés ---
    "Aniplex USA":                   "UCDb0peSmF5rLX7BvuTcJfCw",
    "Toei Animation (Global/LatAm)": "UCQYYekTKCb1y12sas08T6gQ",
    "Crunchyroll":                   "UC6pGDc4bFGD1_36IKv3FnYg",
    "Muse Asia":                     "UCGbshtvS9t-8CW11W7TooQg",
    "Ani-One Asia":                  "UC0wNSTMWIL3qaorLx0jie6A",
    "Netflix Anime":                 "UCBSs9x2KzSLhyyA9IKyt4YA",
    # --- En español ---
    "Crunchyroll en Español":        "UC-5MT-BUxTzkPTWMediyV0w",
    "SelectaVisión (España)":        "UCwUeTOXP3DD9DIvHttowuSA",
}

# Qué títulos se consideran "promo". Edítalo a tu gusto.
#  - PV solo cuenta en mayúsculas y como palabra suelta o pegada a japonés ("第2弾PV")
#  - trailer / tráiler / teaser no distinguen mayúsculas
#  - 予告 (aviso/trailer), 特報 (anuncio especial), ティザー (teaser)
# Si también quieres los CM / spots de TV, añade  |(?<![A-Za-z])CM(?![A-Za-z])
# (ojo: los canales japoneses suben muchos CM de venta de Blu-ray).
KEYWORDS = re.compile(
    r"(?<![A-Za-z])PV(?![A-Za-z])"
    r"|(?i:trailer|tráiler|teaser)"
    r"|予告|特報|ティザー"
)

# Títulos que se descartan aunque encajen arriba (avances del siguiente episodio, etc.)
EXCLUDE = re.compile(r"次回予告|(?i:next\s+episode)")

# No avisar de vídeos publicados hace más de X horas. Es una red de seguridad:
# si se borra el estado o GitHub se salta varias ejecuciones, no te inunda de avisos viejos.
# IMPORTANTE: tiene que ser MAYOR que el intervalo entre ejecuciones, si no se descartan
# PV legítimos. Se puede fijar con la variable de entorno MAX_AGE_HOURS (ver anime-pv.yml).
MAX_AGE_HOURS = int(os.environ.get("MAX_AGE_HOURS") or 72)

# Solo para el modo bucle local (sin --once): segundos entre revisiones.
# Ej.: CHECK_INTERVAL_SECONDS=86400 para una vez cada 24 h.
CHECK_INTERVAL_SECONDS = int(os.environ.get("CHECK_INTERVAL_SECONDS") or 300)
STATE_FILE = Path(__file__).with_name("seen_videos.json")

# ----------------------------------------------------------------------------

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}
FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
YT_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; anime-pv-webhook/1.0)"}
# Discord/Cloudflare suele bloquear el User-Agent por defecto de urllib
DISCORD_HEADERS = {
    "User-Agent": "DiscordBot (https://example.com, 1.0) anime-pv-webhook",
    "Content-Type": "application/json",
}
CHANNEL_ID_RE = re.compile(r"^UC[\w-]{22}$")


def parse_feed(xml_bytes):
    """Devuelve una lista de vídeos (el más reciente primero, como en el feed)."""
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
    """Descarga el feed con reintentos (YouTube a veces falla puntualmente)."""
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
        if e.code == 429 and retry:  # rate limit: esperamos lo que diga Discord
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
        return False  # si no podemos leer la fecha, no lo descartamos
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


def check_all(state, announce_existing=False):
    """
    Revisa todos los canales.

    El estado guarda SOLO los PV/trailers ya procesados (no todos los vídeos).
    Así seen_videos.json solo cambia cuando hay un aviso nuevo y en GitHub
    se generan muy pocos commits.
    """
    res = {"changed": False, "feed_errors": 0, "send_errors": 0, "sent": 0}

    for name, cid in CHANNELS.items():
        if not CHANNEL_ID_RE.match(cid):
            print(f"[!] {name}: ID de canal no válido ({cid}), lo salto.")
            res["feed_errors"] += 1
            continue
        try:
            videos = fetch_feed(cid)
        except Exception as e:
            print(f"[!] {name}: no pude leer el feed ({e})")
            res["feed_errors"] += 1
            continue

        announced = state.get(cid)
        first_run = announced is None  # primera vez que vemos este canal
        announced = list(announced or [])
        known = set(announced)
        if first_run:
            res["changed"] = True  # hay que guardar la "marca" de canal inicializado

        for v in reversed(videos):  # del más antiguo al más nuevo
            if not v["id"] or v["id"] in known or not is_promo(v["title"]):
                continue

            # Primera ejecución: solo memorizamos lo que ya existe, sin avisar,
            # para no inundar el canal con PV antiguos.
            if first_run and not announce_existing:
                announced.append(v["id"])
                known.add(v["id"])
                continue

            if is_too_old(v["published"]):
                continue

            print(f"[+] {name}: {v['title']}")
            try:
                # Poner solo el enlace hace que Discord muestre el reproductor
                send_to_discord(f"🎬 **{name}**\n{v['title']}\n{v['url']}")
            except Exception as e:
                print(f"[!] Error enviando a Discord: {e}")
                res["send_errors"] += 1
                continue  # no se marca como avisado: se reintenta en la próxima pasada

            announced.append(v["id"])
            known.add(v["id"])
            res["changed"] = True
            res["sent"] += 1
            time.sleep(1)  # no saturar el webhook

        state[cid] = announced[-100:]

    return res


def check_feeds():
    """Comprueba que cada feed responde y muestra el último vídeo (no envía nada)."""
    for name, cid in CHANNELS.items():
        try:
            videos = fetch_feed(cid)
            last = videos[0]["title"] if videos else "(sin vídeos)"
            print(f"[OK]  {name}: {len(videos)} vídeos, último: {last}")
        except Exception as e:
            print(f"[ERR] {name} ({cid}): {e}")


def main():
    parser = argparse.ArgumentParser(description="PV/trailers de anime -> Discord")
    parser.add_argument("--once", action="store_true", help="una sola pasada y salir")
    parser.add_argument("--test", action="store_true", help="enviar mensaje de prueba")
    parser.add_argument("--check", action="store_true", help="comprobar que los feeds funcionan")
    parser.add_argument(
        "--announce-existing",
        action="store_true",
        help=f"en la primera ejecución, avisar también de los PV de las últimas {MAX_AGE_HOURS} h",
    )
    args = parser.parse_args()

    if args.check:  # no necesita webhook
        check_feeds()
        return

    if not WEBHOOK_URL:
        sys.exit(
            "Falta la variable de entorno DISCORD_WEBHOOK_URL.\n"
            "  - En GitHub Actions: guárdala como Secret con ese nombre.\n"
            "  - En local:  export DISCORD_WEBHOOK_URL='https://discord.com/api/webhooks/...'"
        )

    if args.test:
        send_to_discord("✅ Webhook funcionando. Aquí llegarán los PV/trailers de anime.")
        print("Mensaje de prueba enviado.")
        return

    state = load_state()
    while True:
        res = check_all(state, announce_existing=args.announce_existing)
        if res["changed"]:
            save_state(state)
        print(f"Revisados {len(CHANNELS)} canales · avisos enviados: {res['sent']}")

        if args.once:
            # Salir con error hace que GitHub te avise por email si algo va mal
            if res["feed_errors"] == len(CHANNELS):
                sys.exit("Ningún feed de YouTube respondió.")
            if res["send_errors"]:
                sys.exit("Hubo errores al enviar a Discord (revisa el webhook).")
            break
        time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
