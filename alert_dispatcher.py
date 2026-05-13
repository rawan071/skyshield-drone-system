"""
alert_dispatcher.py
Decides which users (and police) should receive an alert for a given drone,
based on proximity (haversine distance) and alert radius.
"""

from datetime import datetime
from database import (
    get_all_telegram_users_with_location, get_all_police_chat_ids,
    get_residents_chat_ids_by_zone, get_police_chat_ids_by_zone
)
from geo_utils import haversine_km, google_maps_link
from telegram_service import send_telegram_alert


def _format_resident_alert(drone, distance_km=None):
    risk_emoji = {"Low": "ℹ️", "Medium": "⚠️", "High": "🚨"}.get(drone["risk"], "⚠️")
    distance_line = f"\n📏 <b>Distance:</b> {distance_km:.2f} km from you" if distance_km is not None else ""
    return (
        f"{risk_emoji} <b>DRONE DETECTED NEAR YOU</b>\n\n"
        f"🆔 <b>ID:</b> <code>{drone['drone_id']}</code>\n"
        f"🛸 <b>Type:</b> {drone['drone_type']}\n"
        f"⚡ <b>Risk:</b> {drone['risk']}\n"
        f"📍 <b>Area:</b> {drone.get('area', 'Unknown')}\n"
        f"💨 <b>Speed:</b> {drone['speed']} km/h\n"
        f"📡 <b>Altitude:</b> {drone['altitude']} m"
        f"{distance_line}\n\n"
        f"🗺️ <b>Live Location:</b>\n{google_maps_link(drone['lat'], drone['lng'])}\n\n"
        f"⏰ {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"<i>Please remain alert. Stay indoors if risk is High.</i>"
    )


def _format_police_alert(drone):
    return (
        f"🚔 <b>POLICE ALERT — DRONE DETECTED</b>\n\n"
        f"🆔 <b>ID:</b> <code>{drone['drone_id']}</code>\n"
        f"🛸 <b>Type:</b> {drone['drone_type']}\n"
        f"⚡ <b>Risk Level:</b> {drone['risk']}\n"
        f"📍 <b>Area:</b> {drone.get('area', 'Unknown')}\n"
        f"💨 <b>Speed:</b> {drone['speed']} km/h\n"
        f"📡 <b>Altitude:</b> {drone['altitude']} m\n"
        f"📌 <b>Coordinates:</b> <code>{drone['lat']}, {drone['lng']}</code>\n"
        f"⏰ <b>Time:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"🗺️ <b>Map:</b>\n{google_maps_link(drone['lat'], drone['lng'])}\n\n"
        f"<b>⚠️ ACTION REQUIRED:</b> Dispatch unit to area."
    )


def dispatch_alerts_for_drone(drone):
    """
    Main entry point: called when a new drone is spawned.
    Alerts Telegram users within their radius + police covering the area.
    """
    # Only send alerts for Medium/High risk drones (avoid spam for Low risk)
    if drone["risk"] not in ("Medium", "High"):
        print(f"[Dispatcher] Skipping alerts for Low-risk drone {drone['drone_id']}")
        return

    # ── Alert Telegram users within their radius ────────────────────────────
    users = get_all_telegram_users_with_location()
    alerted_users = 0

    for user in users:
        radius = float(user.get("alert_radius_km") or 5.0)
        distance = haversine_km(
            user["latitude"], user["longitude"], drone["lat"], drone["lng"]
        )
        if distance <= radius:
            message = _format_resident_alert(drone, distance_km=distance)
            if send_telegram_alert(user["chat_id"], message):
                alerted_users += 1

    # ── Alert all police units ──────────────────────────────────────────────
    police_chat_ids = get_all_police_chat_ids()
    police_message = _format_police_alert(drone)
    alerted_police = 0
    for chat_id in police_chat_ids:
        if send_telegram_alert(chat_id, police_message):
            alerted_police += 1

    print(f"[Dispatcher] Drone {drone['drone_id']}: "
          f"alerted {alerted_users} users, {alerted_police} police units")
