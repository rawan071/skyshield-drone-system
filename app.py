"""
app.py
Main Flask application for the SKYSHIELD drone surveillance system.
"""

from flask import Flask, render_template, request, jsonify, redirect, url_for
from datetime import datetime
import json

from database import (
    create_tables, insert_default_data, get_connection,
    get_setting, set_setting, get_all_telegram_users_with_location,
    _db_lock
)
from telegram_service import start_bot_polling
from drone_simulator import (
    start_simulator, spawn_drone, delete_drone, stop_drone, resume_drone,
    update_drone_risk, move_drone_to, set_alert_callback,
    DRONE_TYPES, RISK_LEVELS
)
from alert_dispatcher import dispatch_alerts_for_drone

app = Flask(__name__)

# ── Initialize ──────────────────────────────────────────────────────────────
create_tables()
insert_default_data()

# Wire up the simulator's alert hook
set_alert_callback(dispatch_alerts_for_drone)

# Start background threads
start_bot_polling()
start_simulator()


# ══════════════════════════════════════════════════════════════════════════
#  PAGE ROUTES
# ══════════════════════════════════════════════════════════════════════════

@app.route("/")
def dashboard():
    """Main live dashboard."""
    return render_template(
        "dashboard.html",
        drone_types=DRONE_TYPES,
        risk_levels=RISK_LEVELS,
        simulator_enabled=(get_setting("simulator_enabled", "1") == "1"),
    )


@app.route("/incidents")
def incident_history():
    connection = get_connection()
    incidents = connection.execute(
        "SELECT * FROM incidents ORDER BY id DESC"
    ).fetchall()
    connection.close()
    return render_template("incidents.html", incidents=[dict(i) for i in incidents])


@app.route("/residents")
def residents_page():
    connection = get_connection()
    residents = connection.execute("SELECT * FROM residents").fetchall()
    tg_users  = connection.execute(
        "SELECT * FROM telegram_users ORDER BY id DESC"
    ).fetchall()
    connection.close()
    return render_template(
        "residents.html",
        residents=[dict(r) for r in residents],
        tg_users=[dict(u) for u in tg_users]
    )


@app.route("/detect", methods=["GET", "POST"])
def detect():
    """Manual detection form (legacy / quick alert testing)."""
    if request.method == "POST":
        location = request.form.get("location", "").strip()
        speed    = request.form.get("speed", "").strip()
        altitude = request.form.get("altitude", "").strip()
        zone     = request.form.get("zone", "").strip()
        risk     = request.form.get("risk", "").strip()
        lat      = request.form.get("lat", "").strip()
        lng      = request.form.get("lng", "").strip()
        drone_type = request.form.get("drone_type", "Unknown").strip()

        if not all([location, speed, altitude, zone, risk]):
            return render_template("detect_drone.html",
                                   error="All fields are required.",
                                   drone_types=DRONE_TYPES)

        try:
            speed_v    = float(speed)
            altitude_v = float(altitude)
            lat_v = float(lat) if lat else None
            lng_v = float(lng) if lng else None
        except ValueError:
            return render_template("detect_drone.html",
                                   error="Numeric fields must be valid numbers.",
                                   drone_types=DRONE_TYPES)

        # Spawn a real drone via the simulator (it handles alerts automatically)
        if lat_v and lng_v:
            drone = spawn_drone(
                lat=lat_v, lng=lng_v, drone_type=drone_type,
                risk=risk, speed=speed_v, altitude=altitude_v, manual=True
            )
            return redirect(url_for("dashboard"))

        return render_template("detect_drone.html",
                               error="Please pick a location on the map.",
                               drone_types=DRONE_TYPES)

    return render_template("detect_drone.html", drone_types=DRONE_TYPES)


@app.route("/resolve/<int:incident_id>", methods=["POST"])
def resolve_incident(incident_id):
    with _db_lock:
        connection = get_connection()
        connection.execute(
            "UPDATE incidents SET status = ? WHERE id = ?",
            ("Resolved", incident_id)
        )
        connection.commit()
        connection.close()
    return redirect(url_for("incident_history"))


# ══════════════════════════════════════════════════════════════════════════
#  API ROUTES
# ══════════════════════════════════════════════════════════════════════════

@app.route("/api/live_drones")
def api_live_drones():
    """Return all currently active drones as JSON."""
    connection = get_connection()
    drones = connection.execute(
        "SELECT * FROM active_drones ORDER BY created_at DESC"
    ).fetchall()
    connection.close()

    result = []
    for d in drones:
        drone = dict(d)
        try:
            drone["trail"] = json.loads(drone["trail"]) if drone["trail"] else []
        except (json.JSONDecodeError, TypeError):
            drone["trail"] = []
        result.append(drone)

    return jsonify(result)


@app.route("/api/stats")
def api_stats():
    """Live stats for dashboard."""
    connection = get_connection()

    active_drones = connection.execute(
        "SELECT COUNT(*) AS c FROM active_drones"
    ).fetchone()["c"]

    high_risk = connection.execute(
        "SELECT COUNT(*) AS c FROM active_drones WHERE risk = 'High'"
    ).fetchone()["c"]

    medium_risk = connection.execute(
        "SELECT COUNT(*) AS c FROM active_drones WHERE risk = 'Medium'"
    ).fetchone()["c"]

    total_incidents = connection.execute(
        "SELECT COUNT(*) AS c FROM incidents"
    ).fetchone()["c"]

    tg_users = connection.execute(
        "SELECT COUNT(*) AS c FROM telegram_users WHERE latitude IS NOT NULL"
    ).fetchone()["c"]

    # Recent incidents (last 5)
    recent = connection.execute(
        "SELECT * FROM incidents ORDER BY id DESC LIMIT 5"
    ).fetchall()

    # Active drones by type
    by_type = connection.execute("""
        SELECT drone_type, COUNT(*) AS c
        FROM active_drones GROUP BY drone_type
    """).fetchall()

    connection.close()

    return jsonify({
        "active_drones":   active_drones,
        "high_risk":       high_risk,
        "medium_risk":     medium_risk,
        "total_incidents": total_incidents,
        "users_with_location": tg_users,
        "recent_incidents": [dict(r) for r in recent],
        "by_type": {r["drone_type"]: r["c"] for r in by_type},
        "simulator_enabled": get_setting("simulator_enabled", "1") == "1",
    })


@app.route("/api/users_with_location")
def api_users_with_location():
    """Return all users that have coordinates — for the map overlay."""
    users = get_all_telegram_users_with_location()
    # Only return safe fields
    return jsonify([
        {
            "chat_id": u["chat_id"],
            "first_name": u.get("first_name") or "User",
            "latitude": u["latitude"],
            "longitude": u["longitude"],
            "area": u.get("area"),
            "alert_radius_km": u.get("alert_radius_km") or 5.0,
        } for u in users
    ])


@app.route("/api/incidents")
def api_incidents():
    connection = get_connection()
    incidents = connection.execute(
        "SELECT * FROM incidents ORDER BY id DESC LIMIT 100"
    ).fetchall()
    connection.close()
    return jsonify([dict(i) for i in incidents])


# ── Drone manual control API ────────────────────────────────────────────────

@app.route("/api/drones/spawn", methods=["POST"])
def api_spawn_drone():
    data = request.get_json(silent=True) or request.form
    try:
        lat        = float(data.get("lat"))     if data.get("lat")      else None
        lng        = float(data.get("lng"))     if data.get("lng")      else None
        speed      = float(data.get("speed"))   if data.get("speed")    else None
        altitude   = float(data.get("altitude")) if data.get("altitude") else None
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid numeric values"}), 400

    drone_type = data.get("drone_type") or None
    risk       = data.get("risk") or None

    if drone_type and drone_type not in DRONE_TYPES:
        return jsonify({"ok": False, "error": f"Invalid drone_type. Use one of {DRONE_TYPES}"}), 400
    if risk and risk not in RISK_LEVELS:
        return jsonify({"ok": False, "error": f"Invalid risk. Use one of {RISK_LEVELS}"}), 400

    drone = spawn_drone(
        lat=lat, lng=lng, drone_type=drone_type, risk=risk,
        speed=speed, altitude=altitude, manual=True
    )
    return jsonify({"ok": True, "drone": drone})


@app.route("/api/drones/<drone_id>/delete", methods=["POST"])
def api_delete_drone(drone_id):
    ok = delete_drone(drone_id)
    return jsonify({"ok": ok})


@app.route("/api/drones/<drone_id>/stop", methods=["POST"])
def api_stop_drone(drone_id):
    ok = stop_drone(drone_id)
    return jsonify({"ok": ok})


@app.route("/api/drones/<drone_id>/resume", methods=["POST"])
def api_resume_drone(drone_id):
    ok = resume_drone(drone_id)
    return jsonify({"ok": ok})


@app.route("/api/drones/<drone_id>/risk", methods=["POST"])
def api_change_drone_risk(drone_id):
    data = request.get_json(silent=True) or request.form
    new_risk = data.get("risk")
    ok = update_drone_risk(drone_id, new_risk)
    return jsonify({"ok": ok})


@app.route("/api/drones/<drone_id>/move", methods=["POST"])
def api_move_drone(drone_id):
    data = request.get_json(silent=True) or request.form
    try:
        lat = float(data.get("lat"))
        lng = float(data.get("lng"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid coordinates"}), 400
    ok = move_drone_to(drone_id, lat, lng)
    return jsonify({"ok": ok})


@app.route("/api/simulator/toggle", methods=["POST"])
def api_toggle_simulator():
    current = get_setting("simulator_enabled", "1") == "1"
    set_setting("simulator_enabled", "0" if current else "1")
    return jsonify({"ok": True, "enabled": not current})


# ── Run ─────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    # use_reloader=False prevents Flask from spawning two simulators
    # in debug mode (which would cause double-spawn bugs)
    app.run(debug=True, use_reloader=False, host="0.0.0.0", port=5000)