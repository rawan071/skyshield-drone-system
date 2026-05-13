"""
geo_utils.py
Geographic helper functions for the drone surveillance system.
Uses the Haversine formula to calculate distances between coordinates.
"""

from math import radians, sin, cos, sqrt, atan2


def haversine_km(lat1, lng1, lat2, lng2):
    """
    Calculate great-circle distance between two points in kilometers.

    Args:
        lat1, lng1: First point coordinates (decimal degrees)
        lat2, lng2: Second point coordinates (decimal degrees)

    Returns:
        Distance in kilometers (float)
    """
    if None in (lat1, lng1, lat2, lng2):
        return float("inf")

    EARTH_RADIUS_KM = 6371.0

    # Convert decimal degrees to radians
    lat1_r = radians(float(lat1))
    lat2_r = radians(float(lat2))
    dlat   = radians(float(lat2) - float(lat1))
    dlng   = radians(float(lng2) - float(lng1))

    # Haversine formula
    a = sin(dlat / 2) ** 2 + cos(lat1_r) * cos(lat2_r) * sin(dlng / 2) ** 2
    c = 2 * atan2(sqrt(a), sqrt(1 - a))

    return EARTH_RADIUS_KM * c


def is_within_radius(user_lat, user_lng, drone_lat, drone_lng, radius_km):
    """Return True if drone is within user's alert radius."""
    distance = haversine_km(user_lat, user_lng, drone_lat, drone_lng)
    return distance <= radius_km


def google_maps_link(lat, lng):
    """Generate a Google Maps link for a coordinate pair."""
    return f"https://www.google.com/maps/?q={lat},{lng}"


# Major Egyptian cities and their approximate centers
# Used by the drone simulator to spawn drones in realistic locations
EGYPT_LOCATIONS = [
    {"name": "Cairo",          "lat": 30.0444, "lng": 31.2357},
    {"name": "Nasr City",      "lat": 30.0561, "lng": 31.3437},
    {"name": "New Cairo",      "lat": 30.0300, "lng": 31.4700},
    {"name": "Giza",           "lat": 30.0131, "lng": 31.2089},
    {"name": "6th October",    "lat": 29.9285, "lng": 30.9188},
    {"name": "Alexandria",     "lat": 31.2001, "lng": 29.9187},
    {"name": "New Capital",    "lat": 30.0166, "lng": 31.7494},
    {"name": "Suez",           "lat": 29.9668, "lng": 32.5498},
    {"name": "Port Said",      "lat": 31.2653, "lng": 32.3019},
    {"name": "Sharm El Sheikh","lat": 27.9158, "lng": 34.3300},
    {"name": "Hurghada",       "lat": 27.2579, "lng": 33.8116},
    {"name": "Aswan",          "lat": 24.0889, "lng": 32.8998},
    {"name": "Luxor",          "lat": 25.6872, "lng": 32.6396},
    {"name": "Mansoura",       "lat": 31.0364, "lng": 31.3807},
    {"name": "Sinai",          "lat": 29.5000, "lng": 33.6000},
    {"name": "Red Sea Coast",  "lat": 26.5000, "lng": 33.9500},
]


def get_area_name_for_coords(lat, lng):
    """Return the name of the closest known Egyptian location."""
    closest = min(
        EGYPT_LOCATIONS,
        key=lambda loc: haversine_km(lat, lng, loc["lat"], loc["lng"])
    )
    return closest["name"]
