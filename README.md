# 🎬 AniPV — Discord Trailer & PV Bot

> Bot automatizado en **Python** + **GitHub Actions** que vigila la **API GraphQL de AniList** (la base de datos detrás de AniChart) y envía a **Discord** los tráileres de **animes por estrenar**, ordenados por temporada mediante un reloj interno y limpiando automáticamente del historial las temporadas pasadas y la actual.

---

## ✨ Qué hace

* **Solo estrenos futuros (`NOT_YET_RELEASED`):** Filtra series que aún no se han emitido, dejando fuera las que ya están en emisión.
* **Reloj interno por temporadas:** Calcula automáticamente la temporada y el año actuales (`WINTER`, `SPRING`, `SUMMER`, `FALL` en UTC) para filtrar y ordenar los tráileres cronológicamente.
* **Fichas ricas en Discord:** Envía *embeds* por webhook con título, temporada, estudio de animación, portada, enlace directo a YouTube y ficha de AniList.
* **Historial auto-limpiable (`seen_anilist_trailers.json`):** Guarda qué tráileres ya se notificaron para no repetirlos, purga las entradas de la temporada actual y anteriores para mantener el archivo ligero y conserva un tope de seguridad de 500 registros.
* **A prueba de errores:** Valida longitudes de campos y URLs, reintenta ante `HTTP 429` (*rate limit*) y aísla fallos puntuales para que un título no detenga el resto del lote.
* **100 % automatizado y gratis:** Se ejecuta de forma periódica en **GitHub Actions** y persiste el estado mediante commits automáticos en el propio repositorio.

---

## 🗂️ Estructura del repositorio

```text
.
├── .github/
│   └── workflows/
│       └── anilist-trailers.yml   # Programación automática (cron) y guardado de estado
├── anilist_trailers.py            # Lógica principal: consulta AniList, filtros y webhook
└── seen_anilist_trailers.json     # Estado persistente de tráileres vistos (auto-gestionado)
