"""
database.py
SQLite database setup and helper functions.
"""

import sqlite3
import threading
from datetime import datetime

DB_PATH = "drone_system.db"

# A single lock for write operations from background threads.
# SQLite supports concurrent reads but only one writer at a time.
_db_lock = threading.Lock()


def get_connection():
    """Get a new SQLite connection. Each thread should call this itself."""
    connection = sqlite3.connect(DB_PATH, timeout=10.0)
    connection.row_factory = sqlite3.Row
    # Enable WAL mode for better concurrent read/write performance
    connection.execute("PRAGMA journal_mode=WAL;")
    return connection


def create_tables():
    """Create all tables if they don't exist. Safe to call repeatedly."""
    with _db_lock:
        connection = get_connection()
        cursor = connection.cursor()

        # Residents (pre-registered)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS residents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                zone TEXT NOT NULL,
                telegram_chat_id TEXT UNIQUE
            )
        """)

        # Incidents (kept as HISTORY / LOG of past detections)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                location TEXT NOT NULL,
                speed REAL NOT NULL,
                altitude REAL NOT NULL,
                zone TEXT NOT NULL,
                risk TEXT NOT NULL,
                alert_message TEXT NOT NULL,
                time TEXT NOT NULL,
                status TEXT NOT NULL,
                lat REAL,
                lng REAL,
                drone_type TEXT DEFAULT 'Unknown'
            )
        """)

        # Police accounts
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS police (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                zone TEXT NOT NULL,
                telegram_chat_id TEXT NOT NULL
            )
        """)

        # Telegram users — now with location fields
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS telegram_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT UNIQUE NOT NULL,
                username TEXT,
                first_name TEXT,
                zone TEXT,
                latitude REAL,
                longitude REAL,
                city TEXT,
                area TEXT,
                alert_radius_km REAL DEFAULT 5.0,
                registered_at TEXT NOT NULL
            )
        """)

        # Active drones — LIVE state (separate from incidents/history)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS active_drones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                drone_id TEXT UNIQUE NOT NULL,
                drone_type TEXT NOT NULL,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                speed REAL NOT NULL,
                altitude REAL NOT NULL,
                risk TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Active',
                area TEXT,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_updated TEXT NOT NULL,
                trail TEXT DEFAULT '[]'
            )
        """)

        # System settings (e.g. simulator on/off toggle)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # ── Migrations: handle case where DB already exists with old schema ─
        _safe_add_column(cursor, "telegram_users", "latitude",        "REAL")
        _safe_add_column(cursor, "telegram_users", "longitude",       "REAL")
        _safe_add_column(cursor, "telegram_users", "city",            "TEXT")
        _safe_add_column(cursor, "telegram_users", "area",            "TEXT")
        _safe_add_column(cursor, "telegram_users", "alert_radius_km", "REAL DEFAULT 5.0")
        _safe_add_column(cursor, "incidents",      "drone_type",      "TEXT DEFAULT 'Unknown'")

        connection.commit()
        connection.close()


def _safe_add_column(cursor, table, column, col_type):
    """Add a column to an existing table only if it doesn't already exist."""
    cursor.execute(f"PRAGMA table_info({table})")
    existing = {row[1] for row in cursor.fetchall()}
    if column not in existing:
        try:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
        except sqlite3.OperationalError:
            pass  # Column added by another thread


def insert_default_data():
    """Populate residents + police with defaults if empty."""
    with _db_lock:
        connection = get_connection()
        cursor = connection.cursor()

        existing_names = {
            row[0] for row in cursor.execute("SELECT name FROM residents").fetchall()
        }
        default_residents = [
            ("Ahmed Hassan",  "+201000000001", "Zone A", "8050671301"),
            ("Mona Ali",      "+201000000002", "Zone A", "1741520597"),
            ("Youssef Adel",  "+201000000003", "Zone B", "8050671301"),
            ("Sara Mostafa",  "+201000000004", "Zone C", "8050671301"),
            ("Mohamed Gamal",      "+201000000005", "Zone A", "5347925875"),
            ("Laila Rady",  "+201000000006", "Zone A", "1042594119"),
        ]
        to_insert = [r for r in default_residents if r[0] not in existing_names]
        if to_insert:
            cursor.executemany(
                "INSERT OR IGNORE INTO residents (name, phone, zone, telegram_chat_id) VALUES (?, ?, ?, ?)",
                to_insert
            )

        cursor.execute("SELECT COUNT(*) FROM police")
        if cursor.fetchone()[0] == 0:
            police = [
                ("Police Unit - Zone A", "Zone A", "8050671301"),
                ("Police Unit - Zone B", "Zone B", "8050671301"),
                ("Police Unit - Zone C", "Zone C", "8050671301"),
            ]
            cursor.executemany(
                "INSERT INTO police (name, zone, telegram_chat_id) VALUES (?, ?, ?)",
                police
            )

        # Default settings
        cursor.execute(
            "INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)",
            ("simulator_enabled", "1")
        )

        connection.commit()
        connection.close()


# ── Settings helpers ─────────────────────────────────────────────────────────

def get_setting(key, default=None):
    connection = get_connection()
    row = connection.execute(
        "SELECT value FROM system_settings WHERE key = ?", (key,)
    ).fetchone()
    connection.close()
    return row["value"] if row else default


def set_setting(key, value):
    with _db_lock:
        connection = get_connection()
        connection.execute(
            "INSERT OR REPLACE INTO system_settings (key, value) VALUES (?, ?)",
            (key, str(value))
        )
        connection.commit()
        connection.close()


# ── Telegram user helpers ────────────────────────────────────────────────────

def register_telegram_user(chat_id, username, first_name):
    """Auto-register a user on first contact with the bot."""
    with _db_lock:
        connection = get_connection()
        connection.execute("""
            INSERT OR IGNORE INTO telegram_users
            (chat_id, username, first_name, registered_at)
            VALUES (?, ?, ?, ?)
        """, (
            str(chat_id), username or "", first_name or "",
            datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ))
        connection.commit()
        connection.close()


def update_user_location(chat_id, latitude, longitude, city=None, area=None):
    """Save a user's coordinates (from Telegram location share or manual entry)."""
    with _db_lock:
        connection = get_connection()
        connection.execute("""
            UPDATE telegram_users
            SET latitude = ?, longitude = ?, city = ?, area = ?
            WHERE chat_id = ?
        """, (latitude, longitude, city, area, str(chat_id)))
        connection.commit()
        connection.close()


def set_user_zone(chat_id, zone):
    with _db_lock:
        connection = get_connection()
        connection.execute(
            "UPDATE telegram_users SET zone = ? WHERE chat_id = ?",
            (zone, str(chat_id))
        )
        connection.commit()
        connection.close()


def get_user(chat_id):
    connection = get_connection()
    row = connection.execute(
        "SELECT * FROM telegram_users WHERE chat_id = ?", (str(chat_id),)
    ).fetchone()
    connection.close()
    return dict(row) if row else None


def get_all_telegram_users_with_location():
    """Return all TG users that have coordinates saved."""
    connection = get_connection()
    rows = connection.execute("""
        SELECT * FROM telegram_users
        WHERE latitude IS NOT NULL AND longitude IS NOT NULL
    """).fetchall()
    connection.close()
    return [dict(r) for r in rows]


# ── Zone-based helpers (kept for backward compatibility) ─────────────────────

def get_residents_chat_ids_by_zone(zone):
    connection = get_connection()
    residents = connection.execute(
        "SELECT telegram_chat_id FROM residents WHERE zone = ? AND telegram_chat_id IS NOT NULL",
        (zone,)
    ).fetchall()
    tg_users = connection.execute(
        "SELECT chat_id FROM telegram_users WHERE zone = ? AND chat_id IS NOT NULL",
        (zone,)
    ).fetchall()
    connection.close()
    chat_ids = set()
    for r in residents: chat_ids.add(r["telegram_chat_id"])
    for u in tg_users:  chat_ids.add(u["chat_id"])
    return list(chat_ids)


def get_police_chat_ids_by_zone(zone):
    connection = get_connection()
    police = connection.execute(
        "SELECT telegram_chat_id FROM police WHERE zone = ?", (zone,)
    ).fetchall()
    connection.close()
    return [p["telegram_chat_id"] for p in police]


def get_all_police_chat_ids():
    connection = get_connection()
    police = connection.execute("SELECT telegram_chat_id FROM police").fetchall()
    connection.close()
    return list({p["telegram_chat_id"] for p in police})
