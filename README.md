# 🛸 SKYSHIELD — Drone Surveillance Platform

A real-time drone detection, tracking, and alert system for Egypt.

## Features

- ⚡ **Auto drone simulation** — spawns realistic drones across Egypt every 30 seconds
- 🗺️ **Live tracking map** — Leaflet-based dark map, refreshes every 3 seconds, shows drone trails
- 🎮 **Manual control** — spawn, stop, resume, delete, change risk live from the dashboard
- 📍 **Location-based alerts** — uses Haversine distance to alert users within their custom radius
- 🤖 **Telegram bot** — users auto-register; can share live GPS, type a city, or pick a zone
- 🚔 **Police alerts** — separate alert format with full tactical details
- 🔥 **Heatmap** — visualizes historical drone activity
- 🔔 **Sound alarm** — plays automatically when a new High-risk drone is detected
- 📊 **Stats & logs** — live counters + full incident history with filters

## Setup

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Create `.env` file** in the project root:
   ```
   TELEGRAM_BOT_TOKEN=your_real_bot_token_here
   ```

3. **Delete the old database** (schema changed):
   ```bash
   # Windows
   del drone_system.db
   # Mac/Linux
   rm drone_system.db
   ```

4. **Run:**
   ```bash
   python app.py
   ```
   Then open http://localhost:5000

## Project Structure

```
├── app.py                  # Flask app + all routes/APIs
├── database.py             # SQLite setup + helpers
├── drone_simulator.py      # Background drone engine (spawn/move/cleanup)
├── alert_dispatcher.py     # Location-based alert routing
├── telegram_service.py     # Bot + polling listener
├── geo_utils.py            # Haversine distance + Egypt locations
├── requirements.txt
├── .env                    # YOU create this
└── templates/
    ├── base.html           # Shared layout (sidebar, dark theme)
    ├── dashboard.html      # Live map + controls + stats
    ├── detect_drone.html   # Manual detection form
    ├── incidents.html      # History logs
    └── residents.html      # Users management
```

## Telegram Bot Commands

- `/start` — set up location (GPS, manual city, or zone)
- `/status` — see your saved location and settings
- `/radius 10` — change alert radius to 10 km (range: 0.5–100)

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET  | `/api/live_drones` | All active drones |
| GET  | `/api/stats` | Live stats (counters, recent incidents) |
| GET  | `/api/users_with_location` | TG users with GPS |
| GET  | `/api/incidents` | Last 100 incidents |
| POST | `/api/drones/spawn` | Spawn drone (JSON body) |
| POST | `/api/drones/<id>/delete` | Delete drone |
| POST | `/api/drones/<id>/stop` | Pause drone movement |
| POST | `/api/drones/<id>/resume` | Resume drone movement |
| POST | `/api/drones/<id>/risk` | Change risk level `{risk: "High"}` |
| POST | `/api/drones/<id>/move` | Teleport `{lat, lng}` |
| POST | `/api/simulator/toggle` | Turn auto-simulation on/off |

## Architecture Notes

- **Threading**: Three daemon threads (spawn, move, cleanup) + one Telegram polling thread. None block Flask.
- **DB safety**: Single shared lock for writes; SQLite WAL mode enables concurrent reads.
- **Reloader**: `use_reloader=False` in `app.py` — Flask's auto-reloader would spawn duplicate threads.