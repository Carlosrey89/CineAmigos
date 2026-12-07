"""CineAmigos: valoraciones de películas y series con recomendaciones entre amigos."""
import os
import re
import secrets
import sqlite3
from datetime import timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from catalog import (discover as discover_catalog, discover_genres, search as search_catalog,
                     trending as trending_catalog, using_tmdb, watch_providers)
from database import BASE_DIR, get_connection, init_db
from netflix_import import choose_match, parse_files, title_key

app = Flask(__name__)
app.permanent_session_lifetime = timedelta(days=30)

SECRET_FILE = os.path.join(BASE_DIR, ".secret_key")
try:
    with open(SECRET_FILE, "r", encoding="utf-8") as fh:
        secret = fh.read().strip()
except OSError:
    secret = secrets.token_hex(32)
    with open(SECRET_FILE, "w", encoding="utf-8") as fh:
        fh.write(secret)
app.config["SECRET_KEY"] = os.environ.get("CINEAMIGOS_SECRET", secret)

init_db()

STATUSES = ("pendiente", "viendo", "vista", "abandonada")
MEDIA_LABELS = {"movie": "Película", "tv": "Serie"}
STATUS_LABELS = {
    "pendiente": "Pendiente", "viendo": "Viendo",
    "vista": "Vista", "abandonada": "Abandonada",
}

PROVIDER_ALIASES = {
    "disney plus": "Disney+", "disney+": "Disney+", "disney +": "Disney+",
    "prime video": "Amazon Prime", "amazon prime video": "Amazon Prime",
    "amazon prime": "Amazon Prime",
    "hbo max": "Max", "max": "Max", "hbo": "HBO",
    "apple tv": "Apple TV+", "apple tv plus": "Apple TV+", "apple tv+": "Apple TV+",
    "movistar plus": "Movistar Plus+", "movistar plus+": "Movistar Plus+",
    "movistar+": "Movistar Plus+", "movistar +": "Movistar Plus+",
    "paramount plus": "Paramount+", "paramount+": "Paramount+",
    "skyshowtime": "SkyShowtime", "rakuten tv": "Rakuten TV",
}


# ---------- Base de datos y ayuda ----------

def db():
    if "db" not in g:
        g.db = get_connection()
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    return db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            flash("Inicia sesión para continuar.", "info")
            # Sólo guardamos como destino peticiones GET: una ruta POST
            # (por ejemplo /entradas) daría 405 al volver a ella.
            target = request.full_path.rstrip("?") if request.method == "GET" else ""
            return redirect(url_for("login", next=target))
        return view(*args, **kwargs)
    return wrapped


@app.context_processor
def inject_globals():
    user = current_user()
    pending = 0
    if user:
        pending = db().execute(
            "SELECT COUNT(*) FROM recommendations WHERE to_user_id = ? AND read_at IS NULL",
            (user["id"],),
        ).fetchone()[0]
    platforms = db().execute(
        "SELECT * FROM platforms ORDER BY sort_order, name"
    ).fetchall()
    return {
        "user": user,
        "pending_recs": pending,
        "statuses": STATUSES,
        "status_labels": STATUS_LABELS,
        "media_labels": MEDIA_LABELS,
        "using_tmdb": using_tmdb(),
        "platforms": platforms,
    }


def get_entry(entry_id):
    entry = db().execute(
        """SELECT e.*, t.title, t.year, t.overview, t.genres, t.poster_url,
                  t.media_type, t.source, t.source_id
           FROM entries e JOIN titles t ON t.id = e.title_id
           WHERE e.id = ? AND e.user_id = ?""",
        (entry_id, current_user()["id"]),
    ).fetchone()
    if not entry:
        abort(404)
    return entry


def get_friend_ids(user_id):
    rows = db().execute(
        """SELECT CASE WHEN user_id = ? THEN friend_id ELSE user_id END AS other
           FROM friendships
           WHERE (user_id = ? OR friend_id = ?) AND status = 'accepted'""",
        (user_id, user_id, user_id),
    ).fetchall()
    return [r["other"] for r in rows]


def friendship_with(other_id):
    me = current_user()["id"]
    return db().execute(
        """SELECT * FROM friendships
           WHERE (user_id = ? AND friend_id = ?) OR (user_id = ? AND friend_id = ?)""",
        (me, other_id, other_id, me),
    ).fetchall()


def save_entry(title_data, status="pendiente"):
    """Crea/actualiza el título y devuelve la entrada del usuario."""
    conn = db()
    source = title_data.get("source", "manual")
    source_id = title_data.get("source_id") or None
    title_id = None
    if source in ("tmdb", "wiki") and source_id:
        row = conn.execute(
            "SELECT id FROM titles WHERE source = ? AND source_id = ?",
            (source, source_id),
        ).fetchone()
        if row:
            title_id = row["id"]

    if not title_id:
        cur = conn.execute(
            """INSERT INTO titles(source, source_id, media_type, title, year,
                                  overview, genres, poster_url)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                source if source in ("tmdb", "wiki") else "manual",
                source_id,
                title_data.get("media_type", "movie"),
                title_data["title"][:200],
                title_data.get("year"),
                (title_data.get("overview") or "")[:2000],
                (title_data.get("genres") or "")[:300],
                (title_data.get("poster_url") or "")[:1000],
            ),
        )
        title_id = cur.lastrowid

    uid = current_user()["id"]
    conn.execute(
        """INSERT INTO entries(user_id, title_id, status, updated_at)
           VALUES (?, ?, ?, datetime('now'))
           ON CONFLICT(user_id, title_id)
           DO UPDATE SET status = excluded.status, updated_at = datetime('now')""",
        (uid, title_id, status if status in STATUSES else "pendiente"),
    )
    if source == "tmdb" and source_id:
        sync_tmdb_platforms(title_id, source_id, title_data.get("media_type", "movie"))
    conn.commit()
    return conn.execute(
        "SELECT id FROM entries WHERE user_id = ? AND title_id = ?",
        (uid, title_id),
    ).fetchone()["id"]


def user_owned_index(user_id):
    """Índice de lo que el usuario ya tiene: por source/id y por título/año."""
    rows = db().execute(
        """SELECT t.source, t.source_id, t.title, t.year, e.status
           FROM entries e JOIN titles t ON t.id = e.title_id
           WHERE e.user_id = ?""",
        (user_id,),
    ).fetchall()
    by_source = {}
    by_key = {}
    for row in rows:
        if row["source"] in ("tmdb", "wiki") and row["source_id"]:
            by_source[(row["source"], str(row["source_id"]))] = row["status"]
        by_key.setdefault(title_key(row["title"]), []).append((row["year"], row["status"]))
    return by_source, by_key


def owned_status(item, by_source, by_key):
    """Estado de la entrada si el título ya está en la lista del usuario."""
    status = by_source.get((item.get("source"), str(item.get("source_id") or "")))
    if status:
        return status
    for year, status in by_key.get(title_key(item.get("title") or ""), []):
        if not item.get("year") or not year or int(year) == int(item["year"]):
            return status
    return None


def platforms_for_title(title_id):
    return db().execute(
        """SELECT p.* FROM title_platforms tp
           JOIN platforms p ON p.id = tp.platform_id
           WHERE tp.title_id = ? ORDER BY p.sort_order, p.name""",
        (title_id,),
    ).fetchall()


def ensure_platform(name):
    """Busca una plataforma por nombre (con alias) y la crea si no existe."""
    name = (name or "").strip()[:60]
    if not name:
        return None
    canonical = PROVIDER_ALIASES.get(name.lower(), name)
    row = db().execute("SELECT id FROM platforms WHERE name = ?", (canonical,)).fetchone()
    if row:
        return row["id"]
    cur = db().execute(
        "INSERT INTO platforms(name, color, sort_order) VALUES (?, '#7c6cff', 999)",
        (canonical,),
    )
    return cur.lastrowid


def sync_tmdb_platforms(title_id, source_id, media_type):
    """Rellena plataformas desde TMDB (región ES). No hace commit."""
    added = 0
    for name in watch_providers(source_id, media_type):
        platform_id = ensure_platform(name)
        if platform_id:
            cur = db().execute(
                """INSERT OR IGNORE INTO title_platforms(title_id, platform_id, source)
                   VALUES (?, ?, 'tmdb')""",
                (title_id, platform_id),
            )
            added += cur.rowcount
    return added


# ---------- Autenticación ----------

@app.route("/registro", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        display = request.form.get("display_name", "").strip() or username
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,20}", username):
            flash("El usuario debe tener entre 3 y 20 letras, números, puntos, guiones o _.", "error")
        elif len(password) < 6:
            flash("La contraseña debe tener al menos 6 caracteres.", "error")
        elif password != confirm:
            flash("Las contraseñas no coinciden.", "error")
        else:
            try:
                cur = db().execute(
                    "INSERT INTO users(username, password_hash, display_name) VALUES (?, ?, ?)",
                    (username, generate_password_hash(password), display[:60]),
                )
                db().commit()
                session.clear()
                session["user_id"] = cur.lastrowid
                session.permanent = True
                flash("¡Bienvenido a CineAmigos! Ya puedes empezar a añadir títulos.", "success")
                return redirect(url_for("index"))
            except sqlite3.IntegrityError:
                flash("Ese nombre de usuario ya está ocupado.", "error")
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            flash("Usuario o contraseña incorrectos.", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            session.permanent = True
            target = request.form.get("next", "")
            if target.startswith("/") and not target.startswith("//"):
                try:
                    app.url_map.bind("localhost").match(target.split("?", 1)[0], method="GET")
                except Exception:
                    target = ""
            return redirect(target or url_for("index"))
    return render_template("login.html", next=request.args.get("next", ""))


@app.route("/logout", methods=["POST", "GET"])
def logout():
    session.clear()
    flash("Sesión cerrada.", "info")
    return redirect(url_for("index"))


# ---------- Inicio ----------

@app.route("/")
def index():
    user = current_user()
    if not user:
        return render_template("landing.html")
    uid = user["id"]
    counts = dict(db().execute(
        """SELECT status, COUNT(*) AS n FROM entries WHERE user_id = ?
           GROUP BY status""", (uid,)
    ).fetchall())
    stats = {
        "pendientes": counts.get("pendiente", 0),
        "viendo": counts.get("viendo", 0),
        "vistas": counts.get("vista", 0),
        "abandonadas": counts.get("abandonada", 0),
        "media": db().execute(
            "SELECT ROUND(AVG(rating), 1) FROM entries WHERE user_id = ? AND rating IS NOT NULL",
            (uid,),
        ).fetchone()[0],
        "amigos": len(get_friend_ids(uid)),
    }
    recent = db().execute(
        """SELECT e.*, t.title, t.poster_url, t.media_type, t.year
           FROM entries e JOIN titles t ON t.id = e.title_id
           WHERE e.user_id = ? ORDER BY e.updated_at DESC LIMIT 6""", (uid,)
    ).fetchall()
    activity = db().execute(
        """SELECT e.status, e.rating, e.updated_at, t.title, t.poster_url,
                  t.media_type, u.display_name, u.username
           FROM entries e
           JOIN titles t ON t.id = e.title_id
           JOIN users u ON u.id = e.user_id
           JOIN friendships f ON (
               (f.user_id = ? AND f.friend_id = e.user_id)
               OR (f.friend_id = ? AND f.user_id = e.user_id)
           ) AND f.status = 'accepted'
           WHERE e.status IN ('vista', 'viendo')
           GROUP BY e.id
           ORDER BY e.updated_at DESC LIMIT 6""", (uid, uid)
    ).fetchall()
    return render_template("dashboard.html", stats=stats, recent=recent, activity=activity)


# ---------- Catálogo y lista ----------

@app.route("/buscar")
def buscar():
    query = request.args.get("q", "").strip()
    kind = request.args.get("tipo", "")
    results = search_catalog(query) if len(query) >= 2 else []
    def es_documental(item):
        return "documental" in (item.get("genres") or "").lower()

    if kind == "movie":
        results = [item for item in results
                   if item["media_type"] == "movie" and not es_documental(item)]
    elif kind == "tv":
        results = [item for item in results
                   if item["media_type"] == "tv" and not es_documental(item)]
    elif kind == "documental":
        results = [item for item in results if es_documental(item)]

    user = current_user()
    if user:
        by_source, by_key = user_owned_index(user["id"])
        for item in results:
            item["owned_status"] = owned_status(item, by_source, by_key)

    if query and not results:
        flash("No encontramos resultados. Prueba otro título o añádelo a mano.", "info")
    return render_template("buscar.html", query=query, results=results, kind=kind,
                           statuses=STATUSES)


@app.route("/descubrir")
@login_required
def descubrir():
    uid = current_user()["id"]
    kind = request.args.get("tipo", "all")
    if kind not in ("all", "movie", "tv"):
        kind = "all"
    genre = request.args.get("genero", "")
    genres = discover_genres(kind)
    valid_genres = {g["slug"] for g in genres}
    if genre not in valid_genres:
        genre = ""
    raw_trending = discover_catalog(kind, genre)
    active_genre = next((g["name"] for g in genres if g["slug"] == genre), "")

    # Fuera las que ya has visto (o abandonado): en Descubrir solo tiene sentido lo nuevo.
    by_source, by_key = user_owned_index(uid)
    trending = []
    hidden_seen = 0
    for item in raw_trending:
        status = owned_status(item, by_source, by_key)
        if status in ("vista", "abandonada"):
            hidden_seen += 1
            continue
        item["owned_status"] = status
        trending.append(item)

    friend_ids = get_friend_ids(uid)
    top_friends = []
    if friend_ids:
        placeholders = ",".join("?" for _ in friend_ids)
        top_friends = db().execute(
            """SELECT t.id AS title_id, t.title, t.year, t.poster_url, t.media_type, t.genres,
                      ROUND(AVG(e.rating), 1) AS avg_rating, COUNT(*) AS votes
               FROM entries e JOIN titles t ON t.id = e.title_id
               WHERE e.user_id IN ({}) AND e.rating IS NOT NULL
               GROUP BY t.id
               HAVING COUNT(*) >= 2
               ORDER BY avg_rating DESC, votes DESC, t.title
               LIMIT 12""".format(placeholders),
            friend_ids,
        ).fetchall()
    return render_template("descubrir.html", trending=trending, top_friends=top_friends,
                           kind=kind, genre=genre, genres=genres,
                           active_genre=active_genre, hidden_seen=hidden_seen)


@app.route("/entradas", methods=["POST"])
@login_required
def add_entry():
    title = request.form.get("title", "").strip()
    if not title:
        flash("Falta el título.", "error")
        return redirect(url_for("buscar"))
    entry_id = save_entry({
        "source": request.form.get("source", "manual"),
        "source_id": request.form.get("source_id"),
        "media_type": request.form.get("media_type", "movie"),
        "title": title,
        "year": request.form.get("year", type=int),
        "overview": request.form.get("overview", ""),
        "genres": request.form.get("genres", ""),
        "poster_url": request.form.get("poster_url", ""),
    }, request.form.get("status", "pendiente"))
    flash("Guardado en tu lista.", "success")
    return redirect(url_for("entry_detail", entry_id=entry_id))


@app.route("/mi-lista")
@login_required
def mi_lista():
    uid = current_user()["id"]
    clauses = ["e.user_id = ?"]
    params = [uid]
    status = request.args.get("status", "")
    media = request.args.get("tipo", "")
    query = request.args.get("q", "").strip()
    order = request.args.get("orden", "recientes")
    if status in STATUSES:
        clauses.append("e.status = ?")
        params.append(status)
    if media in MEDIA_LABELS:
        clauses.append("t.media_type = ?")
        params.append(media)
    if query:
        clauses.append("LOWER(t.title) LIKE ?")
        params.append("%" + query.lower() + "%")
    platform = request.args.get("plataforma", "")
    if platform.isdigit():
        clauses.append(
            "EXISTS (SELECT 1 FROM title_platforms tp "
            "WHERE tp.title_id = t.id AND tp.platform_id = ?)"
        )
        params.append(int(platform))
    orders = {
        # "Recientes" = cuándo se añadió a tu lista, no cuándo se editó por última vez.
        "recientes": "e.created_at DESC, e.id DESC",
        "vistos": "e.watched_date IS NULL, e.watched_date DESC, e.created_at DESC",
        "actividad": "e.updated_at DESC",
        "valoracion": "e.rating DESC, e.created_at DESC",
        "titulo": "t.title COLLATE NOCASE ASC",
        "anio": "t.year DESC, e.created_at DESC",
    }
    entries = db().execute(
        """SELECT e.*, t.title, t.year, t.poster_url, t.media_type, t.genres
           FROM entries e JOIN titles t ON t.id = e.title_id
           WHERE """ + " AND ".join(clauses) + " ORDER BY " + orders.get(order, orders["recientes"]),
        params,
    ).fetchall()
    platform_rows = db().execute(
        """SELECT tp.title_id, p.name, p.color
           FROM title_platforms tp
           JOIN platforms p ON p.id = tp.platform_id
           JOIN entries e ON e.title_id = tp.title_id
           WHERE e.user_id = ? ORDER BY p.sort_order, p.name""", (uid,)
    ).fetchall()
    by_title = {}
    for item in platform_rows:
        by_title.setdefault(item["title_id"], []).append(item)
    return render_template("milista.html", entries=entries,
                           platforms_by_title=by_title, filters={
        "status": status, "tipo": media, "q": query, "orden": order,
        "plataforma": platform,
    })


@app.route("/entradas/<int:entry_id>", methods=["GET", "POST"])
@login_required
def entry_detail(entry_id):
    entry = get_entry(entry_id)
    if request.method == "POST":
        status = request.form.get("status", entry["status"])
        if status not in STATUSES:
            status = entry["status"]

        # Los formularios rápidos de "Mi lista" sólo envían estado y nota;
        # el resto de campos se conserva si no aparecen en el formulario.
        if "rating" in request.form:
            raw = request.form.get("rating", "").strip()
            rating = int(raw) if raw.isdigit() and 1 <= int(raw) <= 10 else None
        else:
            rating = entry["rating"]

        if "review" in request.form:
            review = request.form.get("review", "").strip()[:3000]
        else:
            review = entry["review"] or ""

        if "watched_date" in request.form:
            date = request.form.get("watched_date", "").strip()
            date = date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else None
        else:
            date = entry["watched_date"]

        if "rewatches" in request.form:
            raw = request.form.get("rewatches", "0")
            rewatches = int(raw) if raw.isdigit() else 0
        else:
            rewatches = entry["rewatches"]

        db().execute(
            """UPDATE entries SET status = ?, rating = ?, review = ?,
                                  watched_date = ?, rewatches = ?, updated_at = datetime('now')
               WHERE id = ? AND user_id = ?""",
            (status, rating, review, date, rewatches, entry_id, current_user()["id"]),
        )
        db().commit()
        flash("Cambios guardados.", "success")
        return redirect(url_for("entry_detail", entry_id=entry_id))
    friends = db().execute(
        """SELECT u.id, u.username, u.display_name
           FROM friendships f JOIN users u ON u.id = CASE WHEN f.user_id = ? THEN f.friend_id ELSE f.user_id END
           WHERE (f.user_id = ? OR f.friend_id = ?) AND f.status = 'accepted'
           GROUP BY u.id ORDER BY u.display_name""",
        (current_user()["id"],) * 3,
    ).fetchall()
    title_platforms = platforms_for_title(entry["title_id"])
    return render_template(
        "entrada.html", entry=entry, friends=friends,
        title_platforms=title_platforms,
        selected_platform_ids={p["id"] for p in title_platforms},
    )


@app.route("/entradas/<int:entry_id>/rapido", methods=["POST"])
@login_required
def quick_update(entry_id):
    """Guarda estado/nota desde 'Mi lista' sin recargar la página."""
    entry = get_entry(entry_id)
    updates = {}
    if "status" in request.form:
        status = request.form.get("status")
        if status in STATUSES:
            updates["status"] = status
    if "rating" in request.form:
        raw = request.form.get("rating", "").strip()
        updates["rating"] = int(raw) if raw.isdigit() and 1 <= int(raw) <= 10 else None
    if not updates:
        return jsonify(ok=False, error="No hay cambios para guardar."), 400

    fields = ", ".join("{}=?".format(name) for name in updates)
    values = list(updates.values()) + [entry_id, current_user()["id"]]
    db().execute(
        "UPDATE entries SET {}, updated_at=datetime('now') WHERE id=? AND user_id=?".format(fields),
        values,
    )
    db().commit()
    return jsonify(ok=True, **updates)


@app.route("/entradas/<int:entry_id>/eliminar", methods=["POST"])
@login_required
def delete_entry(entry_id):
    get_entry(entry_id)
    db().execute("DELETE FROM entries WHERE id = ?", (entry_id,))
    db().commit()
    flash("Eliminado de tu lista.", "info")
    return redirect(url_for("mi_lista"))


@app.route("/entradas/<int:entry_id>/plataformas", methods=["POST"])
@login_required
def save_platforms(entry_id):
    entry = get_entry(entry_id)
    conn = db()
    conn.execute("DELETE FROM title_platforms WHERE title_id = ?", (entry["title_id"],))
    for platform_id in request.form.getlist("platforms"):
        if platform_id.isdigit():
            conn.execute(
                """INSERT OR IGNORE INTO title_platforms(title_id, platform_id, source)
                   VALUES (?, ?, 'manual')""",
                (entry["title_id"], int(platform_id)),
            )
    custom = request.form.get("custom_platform", "").strip()
    if custom:
        platform_id = ensure_platform(custom)
        if platform_id:
            conn.execute(
                """INSERT OR IGNORE INTO title_platforms(title_id, platform_id, source)
                   VALUES (?, ?, 'manual')""",
                (entry["title_id"], platform_id),
            )
    conn.commit()
    flash("Plataformas actualizadas.", "success")
    return redirect(url_for("entry_detail", entry_id=entry_id))


@app.route("/entradas/<int:entry_id>/plataformas/actualizar", methods=["POST"])
@login_required
def refresh_platforms(entry_id):
    entry = get_entry(entry_id)
    if entry["source"] != "tmdb":
        flash("La búsqueda automática sólo está disponible para títulos de TMDB.", "info")
    else:
        added = sync_tmdb_platforms(
            entry["title_id"], entry["source_id"], entry["media_type"]
        )
        db().commit()
        if added:
            flash("Añadidas {} plataformas desde TMDB.".format(added), "success")
        else:
            flash("TMDB no devolvió plataformas nuevas para este título.", "info")
    return redirect(url_for("entry_detail", entry_id=entry_id))


@app.route("/titulo/nuevo", methods=["GET", "POST"])
@login_required
def new_title():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        if not title:
            flash("Escribe el título.", "error")
        else:
            year = request.form.get("year", "").strip()
            entry_id = save_entry({
                "source": "manual", "media_type": request.form.get("media_type", "movie"),
                "title": title, "year": int(year) if year.isdigit() else None,
                "genres": request.form.get("genres", ""),
                "overview": request.form.get("overview", ""),
                "poster_url": request.form.get("poster_url", ""),
            }, request.form.get("status", "pendiente"))
            flash("Título añadido.", "success")
            return redirect(url_for("entry_detail", entry_id=entry_id))
    return render_template("titulo_nuevo.html")


# ---------- Importación de CSV ----------

@app.route("/importar", methods=["GET", "POST"])
@login_required
def importar():
    result = None
    if request.method == "POST":
        files = [f for f in request.files.getlist("archivos") if f and f.filename]
        csv_files = [f for f in files if f.filename.lower().endswith(".csv")]
        if not csv_files:
            flash("Selecciona al menos un archivo .csv.", "error")
            return redirect(url_for("importar"))

        enrich = "enriquecer" in request.form and using_tmdb()
        update_existing = "actualizar" in request.form
        status = request.form.get("status", "vista")
        if status not in STATUSES:
            status = "vista"

        account = current_user()
        profile = request.form.get(
            "perfil", account["display_name"] or account["username"]
        ).strip()
        groups, stats = parse_files(csv_files, profile)
        # Si el nombre de perfil de Netflix no coincide, no dejamos la
        # importación vacía: importamos todas las filas y lo avisamos.
        if profile and not groups and stats["rows"]:
            for fh in csv_files:
                fh.seek(0)
            groups, stats = parse_files(csv_files, "")
            stats["warnings"].insert(
                0,
                "No había filas del perfil «{}»; se importaron todas las filas "
                "del CSV a tu cuenta.".format(profile),
            )
            profile = ""

        conn = db()
        uid = account["id"]
        existing = {}
        for row in conn.execute(
            """SELECT t.title, e.id AS entry_id, e.watched_date
               FROM entries e JOIN titles t ON t.id = e.title_id
               WHERE e.user_id = ?""", (uid,)
        ):
            existing[title_key(row["title"])] = row
        imported = duplicates = enriched = no_match = updated = 0
        samples = []

        for group in groups:
            previous = existing.get(group["key"])
            if previous:
                # Nunca creamos duplicados. Como mucho refrescamos la fecha,
                # y solo si el usuario lo pide y el CSV trae una fecha posterior.
                last = group["dates"][-1] if group["dates"] else None
                if (update_existing and last and
                        (not previous["watched_date"] or last > previous["watched_date"])):
                    conn.execute(
                        """UPDATE entries SET watched_date = ?, updated_at = datetime('now')
                           WHERE id = ?""",
                        (last, previous["entry_id"]),
                    )
                    updated += 1
                else:
                    duplicates += 1
                continue

            match = None
            if enrich:
                match = choose_match(
                    group["title"], group["has_season"], search_catalog(group["title"])
                )
            if match:
                data = {
                    "source": match["source"], "source_id": match["source_id"],
                    "media_type": match["media_type"], "title": match["title"],
                    "year": match["year"], "overview": match["overview"],
                    "genres": match["genres"], "poster_url": match["poster_url"],
                }
                enriched += 1
            else:
                if enrich:
                    no_match += 1
                data = {
                    "source": "manual",
                    "media_type": "tv" if group["has_season"] else "movie",
                    "title": group["title"],
                }

            entry_id = save_entry(data, status)
            dates = group["dates"]
            first, last = (dates[0], dates[-1]) if dates else (None, None)
            notes = ["Importado de Netflix", "visto {} vez/veces".format(group["rows"])]
            if first:
                notes.append("primera vez: " + first)
            if last and last != first:
                notes.append("última vez: " + last)
            elif last:
                notes.append("fecha: " + last)
            if group["episodes"]:
                notes.append("{} episodios".format(group["episodes"]))
            if group["profiles"]:
                notes.append("perfil: " + ", ".join(group["profiles"][:2]))
            conn.execute(
                """UPDATE entries SET watched_date = ?, review = ?, updated_at = datetime('now')
                   WHERE id = ?""",
                (last, ". ".join(notes) + ".", entry_id),
            )
            imported += 1
            if len(samples) < 15:
                samples.append({"title": data["title"], "date": last,
                                "type": data["media_type"]})

        conn.commit()
        flash("Importación completada. Revisa el resumen de abajo.", "success")
        result = {
            "files": stats["files"], "rows": stats["rows"],
            "skipped": stats["skipped"],
            "unique": len(groups), "imported": imported,
            "duplicates": duplicates, "enriched": enriched,
            "updated": updated, "update_existing": update_existing,
            "no_match": no_match, "errors": stats["errors"],
            "warnings": stats["warnings"], "samples": samples, "enrich": enrich,
            "profile": profile, "account": account["display_name"] or account["username"],
        }

    return render_template("importar.html", result=result)


# ---------- Amigos ----------

@app.route("/amigos", methods=["GET", "POST"])
@login_required
def amigos():
    uid = current_user()["id"]
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        target = db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not target or target["id"] == uid:
            flash("No encontramos a ese usuario (o eres tú).", "error")
        else:
            existing = friendship_with(target["id"])
            if any(r["status"] == "accepted" for r in existing):
                flash("Ya sois amigos.", "info")
            elif any(r["user_id"] == uid for r in existing):
                flash("Ya enviaste una solicitud.", "info")
            elif any(r["friend_id"] == uid for r in existing):
                for row in existing:
                    db().execute("UPDATE friendships SET status = 'accepted' WHERE id = ?", (row["id"],))
                db().execute(
                    "INSERT OR IGNORE INTO friendships(user_id, friend_id, status) VALUES (?, ?, 'accepted')",
                    (uid, target["id"]),
                )
                db().commit()
                flash("Solicitud aceptada: ya sois amigos.", "success")
            else:
                db().execute(
                    "INSERT INTO friendships(user_id, friend_id) VALUES (?, ?)",
                    (uid, target["id"]),
                )
                db().commit()
                flash("Solicitud enviada.", "success")
        return redirect(url_for("amigos"))

    friends = db().execute(
        """SELECT u.id, u.username, u.display_name, u.bio
           FROM friendships f
           JOIN users u ON u.id = CASE WHEN f.user_id = ? THEN f.friend_id ELSE f.user_id END
           WHERE (f.user_id = ? OR f.friend_id = ?) AND f.status = 'accepted'
           GROUP BY u.id ORDER BY u.display_name""", (uid, uid, uid)
    ).fetchall()
    received = db().execute(
        """SELECT f.id, u.id AS user_id, u.username, u.display_name
           FROM friendships f JOIN users u ON u.id = f.user_id
           WHERE f.friend_id = ? AND f.status = 'pending' ORDER BY f.created_at DESC""", (uid,)
    ).fetchall()
    sent = db().execute(
        """SELECT f.id, u.id AS user_id, u.username, u.display_name
           FROM friendships f JOIN users u ON u.id = f.friend_id
           WHERE f.user_id = ? AND f.status = 'pending' ORDER BY f.created_at DESC""", (uid,)
    ).fetchall()
    return render_template("amigos.html", friends=friends, received=received, sent=sent)


@app.route("/amigos/<int:friendship_id>/aceptar", methods=["POST"])
@login_required
def accept_friend(friendship_id):
    row = db().execute(
        "SELECT * FROM friendships WHERE id = ? AND friend_id = ? AND status = 'pending'",
        (friendship_id, current_user()["id"]),
    ).fetchone()
    if row:
        db().execute("UPDATE friendships SET status = 'accepted' WHERE id = ?", (row["id"],))
        db().execute(
            "INSERT OR IGNORE INTO friendships(user_id, friend_id, status) VALUES (?, ?, 'accepted')",
            (current_user()["id"], row["user_id"]),
        )
        db().commit()
        flash("Solicitud aceptada.", "success")
    return redirect(url_for("amigos"))


@app.route("/amigos/<int:friendship_id>/rechazar", methods=["POST"])
@login_required
def reject_friend(friendship_id):
    db().execute(
        "DELETE FROM friendships WHERE id = ? AND friend_id = ? AND status = 'pending'",
        (friendship_id, current_user()["id"]),
    )
    db().commit()
    return redirect(url_for("amigos"))


@app.route("/amigos/<int:other_id>/eliminar", methods=["POST"])
@login_required
def remove_friend(other_id):
    uid = current_user()["id"]
    db().execute(
        """DELETE FROM friendships
           WHERE (user_id = ? AND friend_id = ?) OR (user_id = ? AND friend_id = ?)""",
        (uid, other_id, other_id, uid),
    )
    db().commit()
    flash("Amistad eliminada.", "info")
    return redirect(url_for("amigos"))


# ---------- Recomendaciones ----------

@app.route("/recomendar/<int:title_id>", methods=["GET", "POST"])
@login_required
def recomendar(title_id):
    title = db().execute("SELECT * FROM titles WHERE id = ?", (title_id,)).fetchone()
    if not title:
        abort(404)
    uid = current_user()["id"]
    friends = db().execute(
        """SELECT u.id, u.username, u.display_name
           FROM friendships f JOIN users u ON u.id = CASE WHEN f.user_id = ? THEN f.friend_id ELSE f.user_id END
           WHERE (f.user_id = ? OR f.friend_id = ?) AND f.status = 'accepted'
           GROUP BY u.id ORDER BY u.display_name""", (uid, uid, uid)
    ).fetchall()
    if request.method == "POST":
        friend_id = request.form.get("friend_id", type=int)
        if not friend_id or friend_id not in [f["id"] for f in friends]:
            flash("Elige un amigo válido.", "error")
        else:
            db().execute(
                "INSERT INTO recommendations(from_user_id, to_user_id, title_id, note) VALUES (?, ?, ?, ?)",
                (uid, friend_id, title_id, request.form.get("note", "").strip()[:500]),
            )
            db().commit()
            flash("¡Recomendación enviada!", "success")
            return redirect(url_for("recomendaciones"))
    return render_template("recomendar.html", title=title, friends=friends)


@app.route("/recomendaciones")
@login_required
def recomendaciones():
    uid = current_user()["id"]
    received = db().execute(
        """SELECT r.*, t.title, t.poster_url, t.media_type, t.year,
                  u.display_name, u.username
           FROM recommendations r
           JOIN titles t ON t.id = r.title_id
           JOIN users u ON u.id = r.from_user_id
           WHERE r.to_user_id = ? ORDER BY r.created_at DESC""", (uid,)
    ).fetchall()
    sent = db().execute(
        """SELECT r.*, t.title, t.poster_url, u.display_name, u.username
           FROM recommendations r
           JOIN titles t ON t.id = r.title_id
           JOIN users u ON u.id = r.to_user_id
           WHERE r.from_user_id = ? ORDER BY r.created_at DESC""", (uid,)
    ).fetchall()
    return render_template("recomendaciones.html", received=received, sent=sent)


@app.route("/recomendaciones/<int:rec_id>/leida", methods=["POST"])
@login_required
def mark_read(rec_id):
    db().execute(
        "UPDATE recommendations SET read_at = datetime('now') WHERE id = ? AND to_user_id = ?",
        (rec_id, current_user()["id"]),
    )
    db().commit()
    return redirect(url_for("recomendaciones"))


@app.route("/recomendaciones/<int:rec_id>/añadir", methods=["POST"])
@login_required
def accept_recommendation(rec_id):
    rec = db().execute(
        "SELECT * FROM recommendations WHERE id = ? AND to_user_id = ?",
        (rec_id, current_user()["id"]),
    ).fetchone()
    if not rec:
        abort(404)
    # Reutilizamos el título existente sin duplicarlo.
    conn = db()
    conn.execute(
        """INSERT INTO entries(user_id, title_id, status, updated_at)
           VALUES (?, ?, 'pendiente', datetime('now'))
           ON CONFLICT(user_id, title_id) DO NOTHING""",
        (current_user()["id"], rec["title_id"]),
    )
    conn.execute(
        "UPDATE recommendations SET read_at = datetime('now') WHERE id = ?", (rec_id,)
    )
    conn.commit()
    flash("Añadido a tus pendientes.", "success")
    return redirect(url_for("mi_lista", status="pendiente"))


# ---------- Perfil y estadísticas ----------

@app.route("/usuario/<username>")
@login_required
def perfil(username):
    profile = db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not profile:
        abort(404)
    uid = profile["id"]
    is_self = uid == current_user()["id"]
    stats = {
        "vistas": db().execute(
            "SELECT COUNT(*) FROM entries WHERE user_id = ? AND status = 'vista'", (uid,)
        ).fetchone()[0],
        "pendientes": db().execute(
            "SELECT COUNT(*) FROM entries WHERE user_id = ? AND status = 'pendiente'", (uid,)
        ).fetchone()[0],
        "media": db().execute(
            "SELECT ROUND(AVG(rating), 1) FROM entries WHERE user_id = ? AND rating IS NOT NULL",
            (uid,),
        ).fetchone()[0],
    }
    favorites = db().execute(
        """SELECT e.rating, t.title, t.poster_url, t.media_type, t.year
           FROM entries e JOIN titles t ON t.id = e.title_id
           WHERE e.user_id = ? AND e.rating IS NOT NULL
           ORDER BY e.rating DESC, e.updated_at DESC LIMIT 8""", (uid,)
    ).fetchall()
    recent = db().execute(
        """SELECT e.status, e.rating, t.title, t.poster_url, t.media_type
           FROM entries e JOIN titles t ON t.id = e.title_id
           WHERE e.user_id = ? ORDER BY e.updated_at DESC LIMIT 6""", (uid,)
    ).fetchall()
    rel = friendship_with(uid) if not is_self else []
    return render_template("perfil.html", profile=profile, stats=stats, favorites=favorites,
                           recent=recent, is_self=is_self, relation=rel)


@app.route("/estadisticas")
@login_required
def estadisticas():
    uid = current_user()["id"]
    rows = db().execute(
        """SELECT e.rating, e.status, t.genres, t.media_type, t.title, t.poster_url, e.updated_at
           FROM entries e JOIN titles t ON t.id = e.title_id WHERE e.user_id = ?""", (uid,)
    ).fetchall()
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in STATUSES}
    rated = [r["rating"] for r in rows if r["rating"] is not None]
    genres = {}
    for r in rows:
        if r["rating"] and r["rating"] >= 7:
            for genre in (r["genres"] or "").split(", "):
                if genre:
                    genres[genre] = genres.get(genre, 0) + 1
    top_genres = sorted(genres.items(), key=lambda item: -item[1])[:6]
    distribution = {n: rated.count(n) for n in range(1, 11)}
    top = sorted((r for r in rows if r["rating"]), key=lambda r: -r["rating"])[:8]
    return render_template("estadisticas.html", rows=rows, counts=counts,
                           media={"movie": sum(1 for r in rows if r["media_type"] == "movie"),
                                  "tv": sum(1 for r in rows if r["media_type"] == "tv")},
                           avg=round(sum(rated) / len(rated), 1) if rated else None,
                           total=len(rows), top_genres=top_genres,
                           distribution=distribution, top=top)


@app.errorhandler(404)
def not_found(_error):
    return render_template("404.html"), 404


def _lan_ip():
    """IP local aproximada para mostrar la URL del móvil (no envía datos)."""
    import socket

    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        ip = probe.getsockname()[0]
        probe.close()
        return ip
    except OSError:
        return "IP-DE-TU-PC"


if __name__ == "__main__":
    host = os.environ.get("CINEAMIGOS_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT") or os.environ.get("CINEAMIGOS_PORT", "5000"))
    # Por seguridad, el modo debug queda desactivado por defecto al exponer en red.
    default_debug = "0" if host not in ("127.0.0.1", "localhost") else "1"
    debug = os.environ.get("CINEAMIGOS_DEBUG", default_debug) == "1"
    if host == "0.0.0.0":
        print("")
        print("CineAmigos listo.")
        print("  En este PC:  http://127.0.0.1:{}".format(port))
        print("  En el móvil: http://{}:{}  (misma Wi‑Fi)".format(_lan_ip(), port))
        print("  Si el móvil no conecta, permite Python en el firewall de Windows.")
        print("")
    app.run(host=host, port=port, debug=debug)
