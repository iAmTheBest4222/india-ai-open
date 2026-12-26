from app.core.config import get_settings
from app.utils.geo import haversine_km


def calculate_eta_minutes(
    rider_lat: float | None, rider_lng: float | None, destination_lat: float, destination_lng: float,
    status: str,
) -> int | None:
    if rider_lat is None or rider_lng is None:
        return None
    speed = max(5.0, get_settings().eta_speed_kmh)
    road_factor = 1.35
    distance = haversine_km(rider_lat, rider_lng, destination_lat, destination_lng)
    eta = distance * road_factor / speed * 60
    if status == "PICKED_UP":
        eta += 2
    return max(1, min(240, int(round(eta))))
