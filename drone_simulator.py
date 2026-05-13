"""
drone_simulator.py
Background drone simulation engine.

- Spawns random drones every SPAWN_INTERVAL seconds
- Moves each active drone every MOVE_INTERVAL seconds
- Cleans up expired drones every CLEANUP_INTERVAL seconds
- All in daemon threads — won't block Flask
"""

import threading
import time
import random
import uuid
import json
from datetime import datetime, timedelta

from database import get_connection, get_setting, _db_lock
from geo_utils import EGYPT_LOCATIONS, get_area_name_for_coords


# ── Configuration ────────────────────────────────────────────────────────────
SPAWN_INTERVAL    = 30   # seconds between automatic spawns
MOVE_INTERVAL     = 3    # seconds between movement ticks
CLEANUP_INTERVAL  = 5    # seconds between expiration checks
DRONE_LIFETIME    = 60   # seconds — how long a drone stays active

DRONE_TYPES = ["Civilian", "Surveillance", "Military", "Unknown"]
RISK_LEVELS = ["Low", "Medium", "High"]

# Risk weighting per type — affects automatic risk assignment
TYPE_RISK_WEIGHTS = {
    "Civilian":     {"Low": 0.7, "Medium": 0.25, "High": 0.05},
    "Surveillance": {"Low": 0.3, "Medium": 0.5,  "High": 0.2},
    "Military":     {"Low": 0.05, "Medium": 0.35, "High": 0.6},
    "Unknown":      {"Low": 0.2, "Medium": 0.4,  "High": 0.4},
}

# Hook for alert callback — set by app.py after import to avoid circular imports
_alert_callback = None


def set_alert_callback(callback):
    """Register a function that will be called when a new drone is spawned.
    callback signature: callback(drone_dict) -> None
    """
    global _alert_callback
    _alert_callback = callback


# ── Drone creation ───────────────────────────────────────────────────────────

def _weighted_choice(weights_dict):
    """Pick a key from a dict of {value: weight}."""
    keys = list(weights_dict.keys())
    weights = list(weights_dict.values())
    return random.choices(keys, weights=weights, k=1)[0]


def _generate_drone_data(lat=None, lng=None, drone_type=None, risk=None,
                         speed=None, altitude=None):
    """Build a drone dict with any unspecified fields randomized."""
    if lat is None or lng is None:
        # Pick a random Egyptian location with small offset
        loc = random.choice(EGYPT_LOCATIONS)
        lat = loc["lat"] + random.uniform(-0.05, 0.05)
        lng = loc["lng"] + random.uniform(-0.05, 0.05)

    if drone_type is None:
        drone_type = random.choice(DRONE_TYPES)

    if risk is None:
        risk = _weighted_choice(TYPE_RISK_WEIGHTS[drone_type])

    if speed is None:
        speed = round(random.uniform(20, 150), 1)

    if altitude is None:
        altitude = round(random.uniform(50, 400), 1)

    now = datetime.now()
    return {
        "drone_id":     f"DRN-{uuid.uuid4().hex[:8].upper()}",
        "drone_type":   drone_type,
        "lat":          round(float(lat), 6),
        "lng":          round(float(lng), 6),
        "speed":        float(speed),
        "altitude":     float(altitude),
        "risk":         risk,
        "status":       "Active",
        "area":         get_area_name_for_coords(lat, lng),
        "created_at":   now.strftime("%Y-%m-%d %H:%M:%S"),
        "expires_at":   (now + timedelta(seconds=DRONE_LIFETIME)).strftime("%Y-%m-%d %H:%M:%S"),
        "last_updated": now.strftime("%Y-%m-%d %H:%M:%S"),
        "trail":        json.dumps([[round(float(lat), 6), round(float(lng), 6)]]),
    }


def spawn_drone(lat=None, lng=None, drone_type=None, risk=None,
                speed=None, altitude=None, manual=False):
    """Spawn a new drone in the DB and trigger alerts."""
    drone = _generate_drone_data(lat, lng, drone_type, risk, speed, altitude)

    with _db_lock:
        connection = get_connection()
        connection.execute("""
            INSERT INTO active_drones
            (drone_id, drone_type, lat, lng, speed, altitude, risk, status,
             area, created_at, expires_at, last_updated, trail)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            drone["drone_id"], drone["drone_type"], drone["lat"], drone["lng"],
            drone["speed"], drone["altitude"], drone["risk"], drone["status"],
            drone["area"], drone["created_at"], drone["expires_at"],
            drone["last_updated"], drone["trail"]
        ))
        connection.commit()
        connection.close()

    print(f"[Simulator] {'MANUAL' if manual else 'Auto'} spawn: {drone['drone_id']} "
          f"({drone['drone_type']}, {drone['risk']}) at {drone['area']}")

    # Trigger alerts
    if _alert_callback:
        try:
            _alert_callback(drone)
        except Exception as e:
            print(f"[Simulator] Alert callback error: {e}")

    return drone


# ── Drone movement ───────────────────────────────────────────────────────────

def _move_drone(drone_row):
    """Update a single drone's position with small random drift."""
    # Drift proportional to speed — faster drones move further per tick
    drift_factor = max(0.0001, drone_row["speed"] / 100000 * MOVE_INTERVAL)
    new_lat = drone_row["lat"] + random.uniform(-drift_factor, drift_factor)
    new_lng = drone_row["lng"] + random.uniform(-drift_factor, drift_factor)

    # Update trail (keep last 30 points)
    try:
        trail = json.loads(drone_row["trail"]) if drone_row["trail"] else []
    except json.JSONDecodeError:
        trail = []
    trail.append([round(new_lat, 6), round(new_lng, 6)])
    trail = trail[-30:]

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with _db_lock:
        connection = get_connection()
        connection.execute("""
            UPDATE active_drones
            SET lat = ?, lng = ?, last_updated = ?, trail = ?
            WHERE drone_id = ?
        """, (round(new_lat, 6), round(new_lng, 6), now,
              json.dumps(trail), drone_row["drone_id"]))
        connection.commit()
        connection.close()


def _move_all_drones():
    """Move every active drone one tick."""
    connection = get_connection()
    drones = connection.execute(
        "SELECT * FROM active_drones WHERE status = 'Active'"
    ).fetchall()
    connection.close()

    for d in drones:
        try:
            _move_drone(dict(d))
        except Exception as e:
            print(f"[Simulator] Move error for {d['drone_id']}: {e}")


# ── Cleanup ──────────────────────────────────────────────────────────────────

def _cleanup_expired():
    """Mark expired drones as 'Expired' and log them to incidents table."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    connection = get_connection()
    expired = connection.execute(
        "SELECT * FROM active_drones WHERE expires_at <= ? AND status = 'Active'",
        (now,)
    ).fetchall()
    connection.close()

    if not expired:
        return

    with _db_lock:
        connection = get_connection()
        cursor = connection.cursor()
        for d in expired:
            # Log to incidents history
            cursor.execute("""
                INSERT INTO incidents
                (location, speed, altitude, zone, risk, alert_message,
                 time, status, lat, lng, drone_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                d["area"] or "Unknown", d["speed"], d["altitude"],
                d["area"] or "Unknown", d["risk"],
                f"Drone {d['drone_id']} ({d['drone_type']}) expired",
                d["created_at"], "Resolved", d["lat"], d["lng"], d["drone_type"]
            ))
            # Remove from active table
            cursor.execute("DELETE FROM active_drones WHERE drone_id = ?",
                          (d["drone_id"],))
        connection.commit()
        connection.close()
        print(f"[Simulator] Cleaned up {len(expired)} expired drone(s)")


# ── Manual control helpers ───────────────────────────────────────────────────

def delete_drone(drone_id):
    with _db_lock:
        connection = get_connection()
        result = connection.execute(
            "DELETE FROM active_drones WHERE drone_id = ?", (drone_id,)
        )
        affected = result.rowcount
        connection.commit()
        connection.close()
    return affected > 0


def stop_drone(drone_id):
    """Set drone status to Stopped (won't move but stays on map)."""
    with _db_lock:
        connection = get_connection()
        result = connection.execute(
            "UPDATE active_drones SET status = 'Stopped' WHERE drone_id = ?",
            (drone_id,)
        )
        affected = result.rowcount
        connection.commit()
        connection.close()
    return affected > 0


def resume_drone(drone_id):
    with _db_lock:
        connection = get_connection()
        result = connection.execute(
            "UPDATE active_drones SET status = 'Active' WHERE drone_id = ?",
            (drone_id,)
        )
        affected = result.rowcount
        connection.commit()
        connection.close()
    return affected > 0


def update_drone_risk(drone_id, new_risk):
    if new_risk not in RISK_LEVELS:
        return False
    with _db_lock:
        connection = get_connection()
        result = connection.execute(
            "UPDATE active_drones SET risk = ? WHERE drone_id = ?",
            (new_risk, drone_id)
        )
        affected = result.rowcount
        connection.commit()
        connection.close()
    return affected > 0


def move_drone_to(drone_id, new_lat, new_lng):
    """Teleport a drone to specific coordinates."""
    with _db_lock:
        connection = get_connection()
        row = connection.execute(
            "SELECT trail FROM active_drones WHERE drone_id = ?", (drone_id,)
        ).fetchone()
        if not row:
            connection.close()
            return False
        try:
            trail = json.loads(row["trail"]) if row["trail"] else []
        except json.JSONDecodeError:
            trail = []
        trail.append([round(float(new_lat), 6), round(float(new_lng), 6)])
        trail = trail[-30:]
        new_area = get_area_name_for_coords(new_lat, new_lng)
        connection.execute("""
            UPDATE active_drones
            SET lat = ?, lng = ?, area = ?, last_updated = ?, trail = ?
            WHERE drone_id = ?
        """, (round(float(new_lat), 6), round(float(new_lng), 6),
              new_area, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              json.dumps(trail), drone_id))
        connection.commit()
        connection.close()
    return True


# ── Background thread loops ──────────────────────────────────────────────────

def _spawn_loop():
    print(f"[Simulator] Spawn loop started (every {SPAWN_INTERVAL}s)")
    # Small startup delay so Flask is ready
    time.sleep(5)
    while True:
        try:
            if get_setting("simulator_enabled", "1") == "1":
                spawn_drone()
        except Exception as e:
            print(f"[Simulator] Spawn error: {e}")
        time.sleep(SPAWN_INTERVAL)


def _move_loop():
    print(f"[Simulator] Move loop started (every {MOVE_INTERVAL}s)")
    while True:
        try:
            _move_all_drones()
        except Exception as e:
            print(f"[Simulator] Move loop error: {e}")
        time.sleep(MOVE_INTERVAL)


def _cleanup_loop():
    print(f"[Simulator] Cleanup loop started (every {CLEANUP_INTERVAL}s)")
    while True:
        try:
            _cleanup_expired()
        except Exception as e:
            print(f"[Simulator] Cleanup error: {e}")
        time.sleep(CLEANUP_INTERVAL)


def start_simulator():
    """Start all three background loops as daemon threads."""
    threading.Thread(target=_spawn_loop,   daemon=True).start()
    threading.Thread(target=_move_loop,    daemon=True).start()
    threading.Thread(target=_cleanup_loop, daemon=True).start()
    print("[Simulator] All threads started.")
