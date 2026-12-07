# AniPV — Discord Trailer & PV Bot

> Bot automatizado en **Python** + **GitHub Actions** que consulta la **API GraphQL de AniList** (la base de datos detrás de AniChart) y envía a **Discord** los tráileres de los **animes de la siguiente temporada**. La temporada se calcula con un reloj interno y el historial se limpia solo al cambiar de temporada.

---

## Qué hace

* **Solo la siguiente temporada:** calcula con el reloj (UTC) la temporada actual (`WINTER`, `SPRING`, `SUMMER`, `FALL`) y pide a AniList únicamente los animes `NOT_YET_RELEASED` de la siguiente que ya tengan tráiler de YouTube.
* **Fichas ricas en Discord:** envía *embeds* por webhook con título, temporada, estudio, formato, fecha de estreno, géneros, portada y enlaces a YouTube, AniList y MyAnimeList.
* **Historial auto-limpiable (`seen_anilist_trailers.json`):** guarda qué tráileres ya se avisaron para no repetirlos y borra las entradas que no son de la temporada objetivo, por lo que el archivo se mantiene pequeño. Si un anime cambia de tráiler, se avisa del nuevo.
* **A prueba de errores:** reintenta ante fallos temporales de AniList (`429`, `5xx`, red) y ante el límite de Discord (`429`), y aísla los fallos por título. Si algún aviso no se puede enviar, la ejecución termina en rojo (GitHub avisa por email) y se reintenta en la siguiente.
* **100 % automatizado y gratis:** se ejecuta en **GitHub Actions** y guarda el estado con commits automáticos en el propio repositorio.

---

## Estructura del repositorio

```text
.
├── .github/
│   └── workflows/
│       └── anilist-trailers.yml   # Programación automática (cron) y guardado de estado
├── anilist_trailers.py            # Lógica principal: consulta AniList, filtros y webhook
└── seen_anilist_trailers.json     # Estado persistente de tráileres vistos (auto-gestionado)
```

---

## Configuración

1. En Discord: *Ajustes del servidor → Integraciones → Webhooks → Nuevo webhook* y copia la URL.
2. En GitHub: *Settings → Secrets and variables → Actions → New repository secret*, con nombre `DISCORD_WEBHOOK_URL` y la URL como valor. **Nunca** escribas la URL en el código ni en archivos del repositorio.
3. En *Actions → AniList Trailers a Discord → Run workflow* puedes lanzarlo a mano.

## Frecuencia

En `.github/workflows/anilist-trailers.yml` hay cinco líneas `cron` (1, 3, 6, 12 y 24 horas, en hora UTC). Deja activa **solo una** y comenta las demás con `#`. Cualquier frecuencia es segura: AniList devuelve la temporada completa, así que no se pierde ningún tráiler por espaciar las ejecuciones.

## Notas

* Al cambiar de temporada (1 de enero, abril, julio y octubre) se avisa de todos los tráileres que ya existan de la nueva temporada objetivo.
* Solo se avisa de tráileres alojados en YouTube.
