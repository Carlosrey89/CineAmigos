"""Busqueda de peliculas y series.

Usa TMDB si hay una clave API configurada. Si no, busca en Wikipedia
(sin clave) para que la app funcione desde el primer momento.
"""
import os
import re
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "tmdb_api_key.txt")


def _load_key():
    key = os.environ.get("TMDB_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(KEY_FILE, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


API_KEY = _load_key()
UA = {"User-Agent": "CineAmigos/1.0 (app personal para valorar peliculas y series)"}

TMDB_GENRES = {
    28: "Acción", 12: "Aventura", 16: "Animación", 35: "Comedia", 80: "Crimen",
    99: "Documental", 18: "Drama", 10751: "Familia", 14: "Fantasía",
    36: "Historia", 27: "Terror", 10402: "Música", 9648: "Misterio",
    10749: "Romance", 878: "Ciencia ficción", 10770: "TV Movie", 53: "Thriller",
    10752: "Bélica", 37: "Western", 10759: "Acción y aventura", 10762: "Infantil",
    10763: "Noticias", 10764: "Realidad", 10765: "Ciencia ficción y fantasía",
    10766: "Telenovela", 10767: "Entrevistas", 10768: "Guerra y política",
}

WIKI_GENRE_WORDS = [
    ("ciencia ficción", "science fiction"), ("terror", "horror"),
    ("comedia", "comedy"), ("drama", "drama"), ("thriller", "thriller"),
    ("animación", "animated"), ("documental", "documentary"),
    ("romance", "romance"), ("misterio", "mystery"),
]

# Solo aceptamos articulos que describan claramente un film o una serie
# en la primera frase. Descarta "Interstellar travel", bandas sonoras, libros...
MEDIA_RE = re.compile(
    r"\b(?:is|was|are|were)\s+(?:a|an|the)\s+[^.]{0,65}?\b"
    r"(film|movie|television series|tv series|animated series|animated film|"
    r"documentary|miniseries|sitcom|soap opera|web series)\b",
    re.IGNORECASE,
)
QUALIFIER_RE = re.compile(r"\s*\([^)]*\)$")


def using_tmdb():
    return bool(API_KEY)


def _clean_year(value):
    m = re.search(r"(?:19|20)\d{2}", str(value or ""))
    return int(m.group(0)) if m else None


def _normalize_tmdb(item):
    media = item.get("media_type") or ("tv" if item.get("name") else "movie")
    if media not in ("movie", "tv"):
        return None
    title = item.get("title") or item.get("name")
    if not title:
        return None
    poster_path = item.get("poster_path")
    genres = [TMDB_GENRES[g] for g in item.get("genre_ids", []) if g in TMDB_GENRES]
    return {
        "source": "tmdb",
        "source_id": str(item["id"]),
        "media_type": media,
        "title": title,
        "year": _clean_year(item.get("release_date") or item.get("first_air_date")),
        "overview": item.get("overview") or "",
        "genres": ", ".join(genres[:4]),
        "poster_url": ("https://image.tmdb.org/t/p/w500" + poster_path) if poster_path else "",
        "score": item.get("vote_average"),
    }


_TRENDING_CACHE = {}
_TRENDING_TTL = 60 * 60 * 3  # 3 horas
_DISCOVER_CACHE = {}

# Géneros para Descubrir. Los IDs cambian entre película y serie en TMDB.
DISCOVER_GENRES = [
    {"slug": "accion-aventura", "name": "Acción y aventura", "movie": "28|12", "tv": "10759"},
    {"slug": "animacion", "name": "Animación", "movie": "16", "tv": "16"},
    {"slug": "comedia", "name": "Comedia", "movie": "35", "tv": "35"},
    {"slug": "crimen", "name": "Crimen", "movie": "80", "tv": "80"},
    {"slug": "documental", "name": "Documental", "movie": "99", "tv": "99"},
    {"slug": "drama", "name": "Drama", "movie": "18", "tv": "18"},
    {"slug": "familia", "name": "Familia", "movie": "10751", "tv": "10751"},
    {"slug": "misterio", "name": "Misterio", "movie": "9648", "tv": "9648"},
    {"slug": "ciencia-ficcion-fantasia", "name": "Ciencia ficción y fantasía", "movie": "878|14", "tv": "10765"},
    {"slug": "guerra", "name": "Guerra", "movie": "10752", "tv": "10768"},
    {"slug": "romance", "name": "Romance", "movie": "10749", "tv": "10749"},
    {"slug": "terror", "name": "Terror", "movie": "27", "tv": None},
    {"slug": "thriller", "name": "Suspense", "movie": "53", "tv": None},
    {"slug": "western", "name": "Western", "movie": "37", "tv": "37"},
]


def _search_tmdb(query):
    response = requests.get(
        "https://api.themoviedb.org/3/search/multi",
        params={"api_key": API_KEY, "query": query, "include_adult": "false", "language": "es-ES"},
        headers=UA, timeout=12,
    )
    response.raise_for_status()
    items = response.json().get("results", [])
    results = [r for r in (_normalize_tmdb(i) for i in items) if r]
    return results[:20]


def trending(media_type="all", window="week"):
    """Tendencias TMDB. media_type: all|movie|tv. window: day|week."""
    if not API_KEY:
        return []
    media_type = media_type if media_type in ("all", "movie", "tv") else "all"
    window = window if window in ("day", "week") else "week"
    import time
    key = (media_type, window)
    cached = _TRENDING_CACHE.get(key)
    now = time.time()
    if cached and now - cached[0] < _TRENDING_TTL:
        return cached[1]
    try:
        response = requests.get(
            "https://api.themoviedb.org/3/trending/{}/{}".format(media_type, window),
            params={"api_key": API_KEY, "language": "es-ES"},
            headers=UA, timeout=12,
        )
        response.raise_for_status()
        items = response.json().get("results", [])
        results = [r for r in (_normalize_tmdb(i) for i in items) if r]
        results = results[:18]
        _TRENDING_CACHE[key] = (now, results)
        return results
    except requests.RequestException:
        return cached[1] if cached else []


def discover_genres(media_type="all"):
    """Géneros disponibles para el tipo elegido (movie|tv|all)."""
    if media_type not in ("movie", "tv"):
        return [{"slug": g["slug"], "name": g["name"]} for g in DISCOVER_GENRES]
    return [{"slug": g["slug"], "name": g["name"]}
            for g in DISCOVER_GENRES if g.get(media_type)]


def discover(media_type="all", genre_slug=""):
    """Descubre títulos por género (TMDB). Si genre_slug está vacío, usa trending."""
    genre = next((g for g in DISCOVER_GENRES if g["slug"] == genre_slug), None)
    if not genre:
        return trending(media_type)
    if not API_KEY:
        return []
    media_type = media_type if media_type in ("all", "movie", "tv") else "all"
    import time
    key = (media_type, genre["slug"])
    cached = _DISCOVER_CACHE.get(key)
    now = time.time()
    if cached and now - cached[0] < _TRENDING_TTL:
        return cached[1]

    kinds = ["movie", "tv"] if media_type == "all" else [media_type]
    by_kind = {}
    try:
        for kind in kinds:
            genre_id = genre.get(kind)
            if not genre_id:
                continue
            response = requests.get(
                "https://api.themoviedb.org/3/discover/{}".format(kind),
                params={
                    "api_key": API_KEY,
                    "language": "es-ES",
                    "include_adult": "false",
                    "sort_by": "popularity.desc",
                    "with_genres": genre_id,
                    "vote_count.gte": 100,
                },
                headers=UA, timeout=12,
            )
            response.raise_for_status()
            items = []
            for item in response.json().get("results", []):
                item.setdefault("media_type", kind)
                normalized = _normalize_tmdb(item)
                if normalized:
                    items.append(normalized)
            by_kind[kind] = items

        # Intercala películas y series para que "Todo" muestre una mezcla.
        results = []
        sequences = [by_kind.get(kind, []) for kind in kinds]
        while len(results) < 18 and any(sequences):
            for sequence in sequences:
                if sequence and len(results) < 18:
                    results.append(sequence.pop(0))
        _DISCOVER_CACHE[key] = (now, results)
        return results
    except requests.RequestException:
        return cached[1] if cached else []


def watch_providers(source_id, media_type, region="ES"):
    """Nombres de plataformas donde ver un título (sólo con clave TMDB)."""
    if not API_KEY or not source_id or media_type not in ("movie", "tv"):
        return []
    path = "/{}/{}".format("movie" if media_type == "movie" else "tv", source_id)
    try:
        response = requests.get(
            "https://api.themoviedb.org/3" + path + "/watch/providers",
            params={"api_key": API_KEY}, headers=UA, timeout=12,
        )
        response.raise_for_status()
        data = response.json().get("results", {}).get(region, {})
        names = []
        for kind in ("flatrate", "free", "ads", "rent", "buy"):
            for provider in data.get(kind) or []:
                name = (provider.get("provider_name") or "").strip()
                if name and name not in names:
                    names.append(name)
        return names
    except requests.RequestException:
        return []


def _infer_genres(extract):
    text = extract[:500].lower()
    return ", ".join(name for name, word in WIKI_GENRE_WORDS if word in text)


def _search_wikipedia(query):
    session = requests.Session()
    session.headers.update(UA)
    first = session.get(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "format": "json", "list": "search",
                "srsearch": query, "srlimit": 20},
        timeout=12,
    )
    first.raise_for_status()
    hits = first.json().get("query", {}).get("search", [])
    if not hits:
        return []
    pageids = "|".join(str(h["pageid"]) for h in hits)
    second = session.get(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "format": "json", "pageids": pageids,
                "prop": "extracts|pageimages", "exintro": 1, "explaintext": 1,
                "exsentences": 3, "piprop": "thumbnail", "pithumbsize": 400},
        timeout=12,
    )
    second.raise_for_status()
    pages = second.json().get("query", {}).get("pages", {})
    results = []
    for hit in hits:
        page = pages.get(str(hit["pageid"]), {})
        extract = page.get("extract", "") or ""
        if not extract or "refer to:" in extract.lower() or "may refer to" in extract.lower():
            continue
        match = MEDIA_RE.search(extract[:320])
        if not match:
            continue
        media = "tv" if re.search(r"series|sitcom|soap", match.group(1), re.I) else "movie"
        title = re.sub(r"<[^>]+>", "", page.get("title", hit["title"]))
        title = QUALIFIER_RE.sub("", title) or title
        if title.lower().startswith("list of"):
            continue
        if re.search(r"\b(?:episode|finale)\b", extract[:320], re.I):
            continue
        results.append({
            "source": "wiki",
            "source_id": str(hit["pageid"]),
            "media_type": media,
            "title": title,
            "year": _clean_year(extract[:300]),
            "overview": extract[:400],
            "genres": _infer_genres(extract),
            "poster_url": (page.get("thumbnail") or {}).get("source", ""),
            "score": None,
        })
        if len(results) >= 12:
            break
    return results


def search(query):
    """Devuelve una lista de resultados normalizados para el titulo buscado."""
    query = (query or "").strip()
    if len(query) < 2:
        return []
    if API_KEY:
        try:
            return _search_tmdb(query)
        except requests.RequestException:
            pass
    try:
        return _search_wikipedia(query)
    except requests.RequestException:
        return []
