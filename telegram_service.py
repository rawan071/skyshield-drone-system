"""
telegram_service.py
Telegram bot integration:
- Send alerts to specific chats
- Background long-polling listener
- Handle /start, location shares, manual location text, and zone selection
"""

import requests
import os
import threading
import time
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ZONES = ["Zone A", "Zone B", "Zone C"]


# ── Sending ──────────────────────────────────────────────────────────────────

def send_message(chat_id, text, reply_markup=None):
    if not BOT_TOKEN:
        print("[Telegram] ERROR: TELEGRAM_BOT_TOKEN not set in .env")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        response = requests.post(url, json=payload, timeout=10)
        result = response.json()
        if not result.get("ok"):
            print(f"[Telegram] Send failed to {chat_id}: {result.get('description')}")
            return False
        return True
    except requests.exceptions.RequestException as e:
        print(f"[Telegram] Request error for {chat_id}: {e}")
        return False


def send_telegram_alert(chat_id, message):
    return send_message(chat_id, message)


# ── Keyboards ────────────────────────────────────────────────────────────────

def _location_request_keyboard():
    """Keyboard that prompts user to share their live location."""
    return {
        "keyboard": [
            [{"text": "📍 Share My Location", "request_location": True}],
            [{"text": "✍️ Enter Manually"}],
            [{"text": "🏷️ Use Zone Instead"}],
        ],
        "resize_keyboard": True,
        "one_time_keyboard": False,
    }


def _zone_keyboard():
    return {
        "keyboard": [[{"text": z}] for z in ZONES],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def _city_keyboard():
    """Suggested Egyptian cities."""
    return {
        "keyboard": [
            [{"text": "Cairo"}, {"text": "Giza"}],
            [{"text": "Alexandria"}, {"text": "Nasr City"}],
            [{"text": "New Capital"}, {"text": "6th October"}],
            [{"text": "Sharm El Sheikh"}, {"text": "Hurghada"}],
            [{"text": "Cancel"}],
        ],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


# ── User-state tracking (in-memory; resets if app restarts) ──────────────────
# Tracks whether a user is in the "manual location entry" flow.
_user_states = {}
_states_lock = threading.Lock()


def _set_state(chat_id, state):
    with _states_lock:
        _user_states[str(chat_id)] = state


def _get_state(chat_id):
    with _states_lock:
        return _user_states.get(str(chat_id))


def _clear_state(chat_id):
    with _states_lock:
        _user_states.pop(str(chat_id), None)


# ── Update handling ──────────────────────────────────────────────────────────

def handle_update(update):
    """Process a single Telegram update."""
    # Lazy import to avoid circular dependency at module load
    from database import (
        register_telegram_user, update_user_location, set_user_zone, get_user
    )
    from geo_utils import get_area_name_for_coords

    message = update.get("message")
    if not message:
        return

    chat_id    = str(message["chat"]["id"])
    text       = (message.get("text") or "").strip()
    username   = message.get("from", {}).get("username", "")
    first_name = message.get("from", {}).get("first_name", "")

    # Always register on first contact
    register_telegram_user(chat_id, username, first_name)

    # ── Handle location shares ──────────────────────────────────────────────
    if "location" in message:
        loc = message["location"]
        lat = loc.get("latitude")
        lng = loc.get("longitude")
        if lat is not None and lng is not None:
            area = get_area_name_for_coords(lat, lng)
            update_user_location(chat_id, lat, lng, city=area, area=area)
            _clear_state(chat_id)
            send_message(
                chat_id,
                f"✅ <b>Location saved!</b>\n\n"
                f"📍 Coordinates: <code>{lat:.4f}, {lng:.4f}</code>\n"
                f"🏙️ Area: <b>{area}</b>\n\n"
                f"You will now receive alerts for any drone within "
                f"<b>5 km</b> of your location.\n\n"
                f"Send /radius to change your alert radius."
            )
        return

    # ── Handle text commands & states ───────────────────────────────────────
    text_lower = text.lower()

    # /start command
    if text_lower in ["/start", "start"]:
        _clear_state(chat_id)
        send_message(
            chat_id,
            "👋 <b>Welcome to SKYSHIELD Drone Alert System</b>\n\n"
            "To receive alerts when drones are detected near you, "
            "please share your location:\n\n"
            "• <b>📍 Share My Location</b> — best accuracy\n"
            "• <b>✍️ Enter Manually</b> — type a city name\n"
            "• <b>🏷️ Use Zone Instead</b> — old zone-based system",
            reply_markup=_location_request_keyboard()
        )
        return

    # /status command
    if text_lower == "/status":
        user = get_user(chat_id)
        if user and user.get("latitude") is not None:
            send_message(
                chat_id,
                f"📊 <b>Your Status</b>\n\n"
                f"📍 Location: <code>{user['latitude']:.4f}, {user['longitude']:.4f}</code>\n"
                f"🏙️ Area: <b>{user.get('area') or 'Unknown'}</b>\n"
                f"📏 Alert Radius: <b>{user.get('alert_radius_km', 5)} km</b>\n"
                f"🏷️ Zone: <b>{user.get('zone') or 'Not set'}</b>"
            )
        else:
            send_message(
                chat_id,
                "⚠️ You haven't set a location yet.\nSend /start to set it up.",
                reply_markup=_location_request_keyboard()
            )
        return

    # /radius command
    if text_lower.startswith("/radius"):
        parts = text.split()
        if len(parts) >= 2:
            try:
                new_radius = float(parts[1])
                if 0.5 <= new_radius <= 100:
                    from database import get_connection, _db_lock
                    with _db_lock:
                        conn = get_connection()
                        conn.execute(
                            "UPDATE telegram_users SET alert_radius_km = ? WHERE chat_id = ?",
                            (new_radius, chat_id)
                        )
                        conn.commit()
                        conn.close()
                    send_message(chat_id, f"✅ Alert radius updated to <b>{new_radius} km</b>")
                    return
            except ValueError:
                pass
        send_message(
            chat_id,
            "📏 <b>Set Alert Radius</b>\n\n"
            "Send: <code>/radius 5</code> (in km)\n"
            "Range: 0.5 – 100 km"
        )
        return

    # Manual entry button
    if text == "✍️ Enter Manually":
        _set_state(chat_id, "awaiting_city")
        send_message(
            chat_id,
            "🏙️ <b>Enter your city or area name:</b>",
            reply_markup=_city_keyboard()
        )
        return

    # Zone fallback button
    if text == "🏷️ Use Zone Instead":
        _set_state(chat_id, "awaiting_zone")
        send_message(
            chat_id,
            "🏷️ Select your zone:",
            reply_markup=_zone_keyboard()
        )
        return

    if text == "Cancel":
        _clear_state(chat_id)
        send_message(chat_id, "Canceled.", reply_markup=_location_request_keyboard())
        return

    # State-based handling
    state = _get_state(chat_id)

    if state == "awaiting_city":
        # Try to match a known city
        from geo_utils import EGYPT_LOCATIONS
        match = next((c for c in EGYPT_LOCATIONS if c["name"].lower() == text.lower()), None)
        if match:
            update_user_location(chat_id, match["lat"], match["lng"],
                               city=match["name"], area=match["name"])
            _clear_state(chat_id)
            send_message(
                chat_id,
                f"✅ <b>Location saved!</b>\n\n"
                f"🏙️ <b>{match['name']}</b>\n"
                f"📍 <code>{match['lat']:.4f}, {match['lng']:.4f}</code>\n\n"
                f"Alert radius: 5 km. Send /radius to change."
            )
        else:
            send_message(
                chat_id,
                f"❓ I don't recognize <b>{text}</b>.\n\n"
                f"Try one of the suggested cities, or share your live location instead.",
                reply_markup=_city_keyboard()
            )
        return

    if state == "awaiting_zone":
        if text in ZONES:
            set_user_zone(chat_id, text)
            _clear_state(chat_id)
            send_message(
                chat_id,
                f"✅ Zone set to <b>{text}</b>\n\n"
                f"For more precise alerts, share your live location instead.",
                reply_markup=_location_request_keyboard()
            )
        else:
            send_message(chat_id, "Please choose a zone from the keyboard.",
                       reply_markup=_zone_keyboard())
        return

    # Direct zone shortcut (for backwards compatibility)
    if text in ZONES:
        set_user_zone(chat_id, text)
        send_message(chat_id, f"✅ Zone set to <b>{text}</b>",
                   reply_markup=_location_request_keyboard())
        return

    # Fallback
    send_message(
        chat_id,
        "Send /start to begin, or /status to check your current setup.",
        reply_markup=_location_request_keyboard()
    )


# ── Polling loop ─────────────────────────────────────────────────────────────

def _poll_loop():
    if not BOT_TOKEN:
        print("[Telegram] Bot polling not started — TELEGRAM_BOT_TOKEN missing.")
        return

    print("[Telegram] Bot polling started.")
    offset = None

    while True:
        try:
            params = {"timeout": 30, "allowed_updates": ["message"]}
            if offset is not None:
                params["offset"] = offset

            response = requests.get(
                f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
                params=params, timeout=40
            )
            data = response.json()

            if not data.get("ok"):
                time.sleep(2)
                continue

            for update in data.get("result", []):
                offset = update["update_id"] + 1
                try:
                    handle_update(update)
                except Exception as e:
                    print(f"[Telegram] Error handling update: {e}")

        except requests.exceptions.RequestException as e:
            print(f"[Telegram] Polling error: {e}")
            time.sleep(5)
        except Exception as e:
            print(f"[Telegram] Unexpected error: {e}")
            time.sleep(5)


def start_bot_polling():
    threading.Thread(target=_poll_loop, daemon=True).start()