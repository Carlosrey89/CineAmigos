"""Lectura de los CSV que exporta Netflix (ViewingActivity y similares).

Detecta automáticamente las columnas en inglés o español, agrupa los
episodios por serie y devuelve un título por programa visto.
"""
import csv
import io
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher

HEADER_ALIASES = {
    "title": {"title", "titulo", "name", "nombre", "show", "serie", "series",
              "movie", "pelicula", "programa", "contenido"},
    "date": {"start time", "start date", "fecha", "fecha de inicio", "hora de inicio",
             "watch date", "date", "fecha de visionado", "inicio", "fecha y hora"},
    "season": {"season number", "season", "temporada", "numero de temporada",
               "numero temporada"},
    "episode": {"episode number", "episode", "episodio", "numero de episodio",
                "numero episodio"},
    "duration": {"duration", "duracion"},
    "profile": {"profile name", "profile", "perfil", "nombre de perfil"},
}

DATE_FORMATS = [
    "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M", "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M", "%d/%m/%y %H:%M:%S", "%m/%d/%y %H:%M:%S",
    "%d/%m/%y %H:%M", "%m/%d/%y %H:%M",
    "%d/%m/%Y", "%m/%d/%Y", "%Y-%m-%d",
]

# Netflix suele poner el capítulo dentro del propio título:
# "Vikingos: Temporada 6: El profeta" -> "Vikingos"
EPISODE_SUFFIX = re.compile(
    r"\s*[:\-–]\s*(?:temporada|season|cap[ií]tulo|episodio|episode|"
    r"parte|volumen|volume|serie)\s+\d+.*$",
    re.IGNORECASE,
)
MINISERIE_SUFFIX = re.compile(r"\s*:\s*miniserie(?:\s*:.*)?$", re.IGNORECASE)
SERIES_MARKER = re.compile(
    r"\bminiserie\b|\bserie\b|\btemporada\b|\bseason\b|\bcap[ií]tulo\b|"
    r"\bepisodio\b|\bepisode\b|\bparte\b|\bvolumen\b|\bvolume\b",
    re.IGNORECASE,
)
# "Bárbaros II: Cautivo" -> "Bárbaros"
ROMAN_SEQUEL = re.compile(r"\b(?:ii|iii|iv|v|vi|vii|viii|ix|x)\b\.?$", re.IGNORECASE)


def normalize(value):
    """Quita acentos y deja solo letras, números y espacios."""
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = re.sub(r"[^a-zA-Z0-9]+", " ", value.lower())
    return re.sub(r"\s+", " ", value).strip()


def title_key(title):
    return normalize(title)


def clean_title(title):
    """Quita el sufijo de temporada/capítulo/miniserie para agrupar por serie."""
    value = str(title or "").strip()
    previous = None
    while previous != value:
        previous = value
        value = EPISODE_SUFFIX.sub("", value).strip()
        value = MINISERIE_SUFFIX.sub("", value).strip()
    return value


def _parts(title):
    return [part.strip() for part in str(title or "").split(":") if part.strip()]


def _series_base(title):
    """Título canónico de la serie a partir del título original del CSV."""
    parts = _parts(title)
    if len(parts) < 2:
        return title

    # El primer marcador (Temporada, Miniserie, Parte, Serie II...) separa la
    # serie del capítulo. "The Witcher: El origen de la sangre: Miniserie: ..."
    # se queda con sus dos primeras partes; "Caleidoscopio: Miniserie: ..."
    # solo con la primera.
    for index, part in enumerate(parts):
        if SERIES_MARKER.search(part) or ROMAN_SEQUEL.search(part):
            if index == 0:
                return part
            return ": ".join(parts[:index])

    if len(parts) >= 3:
        return ": ".join(parts[:2])

    # Títulos de dos partes: se decidirá en collapse_series según cuántos
    # hermanos compartan el prefijo.
    return title


def collapse_series(results):
    """Une grupos que son episodios de una misma serie.

    Solo agrupa cuando hay señales claras: marcador de temporada/miniserie,
    tres o más partes en el título, o varios títulos con el mismo prefijo.
    Así se evita confundir películas distintas de una saga.
    """
    if len(results) < 2:
        return results

    first_counts = Counter()
    bases = {}
    for group in results:
        title = group["title"]
        bases[id(group)] = _series_base(title)
        parts = _parts(title)
        if parts:
            first_counts[normalize(parts[0])] += 1

    final = {}
    for group in results:
        title = group["title"]
        base = bases[id(group)]
        parts = _parts(title)
        first = parts[0] if parts else title
        if normalize(base) != normalize(title):
            # Hay un marcador claro (Temporada, Miniserie, Parte...) o tres
            # partes: "The Witcher: El origen de la sangre" no se mezcla con
            # "The Witcher", ni "Colmenares" con "Colosio".
            target = base
        elif len(parts) == 2 and first_counts[normalize(first)] >= 3:
            # "Hit & Run: ..." (9 títulos), "Freud: ..." (8), etc.
            target = first
        else:
            # "Spider-Man: Homecoming" y "Spider-Man: Lejos de casa" siguen
            # siendo dos películas: solo dos hermanos no basta para unirlos.
            target = title
        final[id(group)] = target

    buckets = defaultdict(list)
    for group in results:
        target = final[id(group)]
        buckets[normalize(target)].append((group, target))

    merged = []
    for key, members in buckets.items():
        if len(members) == 1:
            merged.append(members[0][0])
            continue
        merged.append(_merge_group(members, key))
    return merged


def _merge_group(members, key):
    """Fusiona varios grupos de resultados en una sola serie."""
    titles = Counter()
    for group, target in members:
        titles[target] += group.get("rows", 1)
    display = titles.most_common(1)[0][0]

    dates = sorted({date for group, _ in members for date in group.get("dates", [])})
    profiles = sorted({p for group, _ in members for p in group.get("profiles", [])})
    return {
        "key": key,
        "title": display,
        "dates": dates,
        "has_season": any(group.get("has_season") for group, _ in members),
        "episodes": sum(group.get("episodes", 0) for group, _ in members),
        "profiles": profiles,
        "rows": sum(group.get("rows", 0) for group, _ in members),
    }


def parse_date(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    # Netflix también exporta fechas ISO tipo 2024-05-14T22:15:00Z.
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    candidates = [raw]
    if len(raw) >= 10:
        candidates.append(raw[:10])
    for candidate in candidates:
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(candidate, fmt).date().isoformat()
            except ValueError:
                continue
    return None


def detect_columns(fieldnames):
    found = {}
    normalized = {normalize(name): name for name in fieldnames if name}
    for key, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                found[key] = normalized[alias]
                break
    return found


def _read_text(file_storage):
    data = file_storage.read()
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_files(file_storages, profile_filter=""):
    """Devuelve (títulos agrupados, estadísticas)."""
    grouped = defaultdict(lambda: {
        "titles": Counter(), "dates": [], "has_season": False,
        "episodes": 0, "profiles": set(), "rows": 0,
    })
    stats = {"files": 0, "rows": 0, "skipped": 0,
             "errors": [], "warnings": []}
    wanted_profile = normalize(profile_filter)

    for file_storage in file_storages:
        stats["files"] += 1
        name = getattr(file_storage, "filename", "CSV")
        try:
            text = _read_text(file_storage)
            sample = text[:4096]
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
            except csv.Error:
                delimiter = ","
            reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
            columns = detect_columns(reader.fieldnames or [])
            # Si el CSV no trae perfil, no podemos filtrar por él: se ignorará
            # el filtro en ese archivo en lugar de descartar todas sus filas.
            file_profile_filter = wanted_profile
            if wanted_profile and "profile" not in columns:
                file_profile_filter = ""
                stats["warnings"].append(
                    "{}: no tiene columna de perfil; se importa completo.".format(name)
                )
            if "title" not in columns:
                stats["errors"].append(
                    "{}: no encontré columna de título (cabeceras: {}).".format(
                        name, ", ".join(reader.fieldnames or [])
                    )
                )
                continue
        except Exception as exc:  # archivo corrupto o no CSV
            stats["errors"].append("{}: {}".format(name, exc))
            continue

        for row in reader:
            stats["rows"] += 1
            title = clean_title(row.get(columns["title"]))
            if not title or title.lower() in ("title", "titulo"):
                stats["skipped"] += 1
                continue

            profile = (row.get(columns.get("profile", "")) or "").strip()
            if file_profile_filter and file_profile_filter not in normalize(profile):
                stats["skipped"] += 1
                continue

            key = title_key(title)
            if not key:
                stats["skipped"] += 1
                continue

            group = grouped[key]
            group["titles"][title] += 1
            group["rows"] += 1
            if profile:
                group["profiles"].add(profile)

            date = parse_date(row.get(columns.get("date", "")))
            if date:
                group["dates"].append(date)

            season = (row.get(columns.get("season", "")) or "").strip()
            episode = (row.get(columns.get("episode", "")) or "").strip()
            if season.isdigit() and int(season) > 0:
                group["has_season"] = True
            if episode:
                group["episodes"] += 1

    results = []
    for key, group in grouped.items():
        dates = sorted(set(group["dates"]))
        results.append({
            "key": key,
            "title": group["titles"].most_common(1)[0][0],
            "dates": dates,
            "has_season": group["has_season"],
            "episodes": group["episodes"],
            "profiles": sorted(group["profiles"]),
            "rows": group["rows"],
        })
    return collapse_series(results), stats


def choose_match(title, has_season, results):
    """Elige el resultado de TMDB más probable para un título importado."""
    if not results:
        return None
    key = title_key(title)
    pool = [r for r in results if title_key(r["title"]) == key] or list(results)

    wanted = "tv" if has_season else "movie"
    preferred = [r for r in pool if r["media_type"] == wanted]
    if preferred:
        pool = preferred

    best = max(pool, key=lambda r: SequenceMatcher(None, key, title_key(r["title"])).ratio())
    if SequenceMatcher(None, key, title_key(best["title"])).ratio() < 0.62:
        return None
    return best
