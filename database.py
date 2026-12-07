"""Capa de base de datos de CineAmigos (SQLite, sin servidor externo)."""
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("CINEAMIGOS_DB", os.path.join(BASE_DIR, "cineamigos.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL,
    bio TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS titles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL DEFAULT 'manual',
    source_id TEXT,
    media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'tv')),
    title TEXT NOT NULL,
    year INTEGER,
    overview TEXT NOT NULL DEFAULT '',
    genres TEXT NOT NULL DEFAULT '',
    poster_url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pendiente'
        CHECK (status IN ('pendiente', 'viendo', 'vista', 'abandonada')),
    rating INTEGER CHECK (rating IS NULL OR rating BETWEEN 1 AND 10),
    review TEXT NOT NULL DEFAULT '',
    watched_date TEXT,
    rewatches INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, title_id)
);

CREATE TABLE IF NOT EXISTS friendships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    friend_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, friend_id),
    CHECK (user_id <> friend_id)
);

CREATE TABLE IF NOT EXISTS recommendations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    to_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    read_at TEXT
);

CREATE TABLE IF NOT EXISTS platforms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT '#7c6cff',
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS title_platforms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
    platform_id INTEGER NOT NULL REFERENCES platforms(id) ON DELETE CASCADE,
    region TEXT NOT NULL DEFAULT 'ES',
    source TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'tmdb')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (title_id, platform_id, region)
);

CREATE INDEX IF NOT EXISTS idx_entries_user ON entries(user_id);
CREATE INDEX IF NOT EXISTS idx_entries_title ON entries(title_id);
CREATE INDEX IF NOT EXISTS idx_friendships_user ON friendships(user_id);
CREATE INDEX IF NOT EXISTS idx_friendships_friend ON friendships(friend_id);
CREATE INDEX IF NOT EXISTS idx_recommendations_to ON recommendations(to_user_id);
CREATE INDEX IF NOT EXISTS idx_titles_search ON titles(title);
CREATE INDEX IF NOT EXISTS idx_title_platforms_title ON title_platforms(title_id);
"""

DEFAULT_PLATFORMS = [
    ("Netflix", "#e50914"),
    ("Prime Video", "#00a8e1"),
    ("Disney+", "#113ccf"),
    ("Max", "#8b2fd6"),
    ("Apple TV+", "#dfe3ee"),
    ("Movistar Plus+", "#1576d8"),
    ("Filmin", "#e6007e"),
    ("Rakuten TV", "#ff6b00"),
    ("SkyShowtime", "#ff5e00"),
    ("Paramount+", "#0064ff"),
    ("Crunchyroll", "#f47521"),
    ("YouTube", "#ff0000"),
    ("DAZN", "#f60b16"),
]


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db():
    """Crea las tablas si no existen. Se llama al arrancar la app."""
    conn = get_connection()
    try:
        conn.executescript(SCHEMA)
        for order, (name, color) in enumerate(DEFAULT_PLATFORMS):
            conn.execute(
                """INSERT OR IGNORE INTO platforms(name, color, sort_order)
                   VALUES (?, ?, ?)""",
                (name, color, order),
            )
        conn.commit()
    finally:
        conn.close()
