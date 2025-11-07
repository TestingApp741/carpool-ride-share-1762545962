import logging
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from utils.validation import sanitize_input_for_encryption
from utils.encryption import sanitize_input_for_encryption as encryption_sanitize
from models.ride import (
    LATITUDE_MIN,
    LATITUDE_MAX,
    LONGITUDE_MIN,
    LONGITUDE_MAX,
)

logger = logging.getLogger(__name__)


class GPSValidationError(ValueError):
    pass


def validate_latitude(latitude: float) -> float:
    """
    Validate latitude value is within acceptable range.

    Args:
        latitude (float): Latitude to validate.

    Returns:
        float: Validated latitude.

    Raises:
        GPSValidationError: If latitude is out of bounds.
    """
    if not (LATITUDE_MIN <= latitude <= LATITUDE_MAX):
        logger.error(f"Latitude {latitude} out of bounds ({LATITUDE_MIN} to {LATITUDE_MAX})")
        raise GPSValidationError(f"Latitude must be between {LATITUDE_MIN} and {LATITUDE_MAX} degrees")
    return latitude


def validate_longitude(longitude: float) -> float:
    """
    Validate longitude value is within acceptable range.

    Args:
        longitude (float): Longitude to validate.

    Returns:
        float: Validated longitude.

    Raises:
        GPSValidationError: If longitude is out of bounds.
    """
    if not (LONGITUDE_MIN <= longitude <= LONGITUDE_MAX):
        logger.error(f"Longitude {longitude} out of bounds ({LONGITUDE_MIN} to {LONGITUDE_MAX})")
        raise GPSValidationError(f"Longitude must be between {LONGITUDE_MIN} and {LONGITUDE_MAX} degrees")
    return longitude


def validate_coordinates(latitude: float, longitude: float) -> Tuple[float, float]:
    """
    Validate latitude and longitude coordinates.

    Args:
        latitude (float): Latitude coordinate.
        longitude (float): Longitude coordinate.

    Returns:
        Tuple[float, float]: Validated (latitude, longitude).

    Raises:
        GPSValidationError: If either coordinate is invalid.
    """
    lat = validate_latitude(latitude)
    lon = validate_longitude(longitude)
    return lat, lon


def sanitize_gps_data(data: Union[str, float, int]) -> Union[str, float]:
    """
    Sanitize GPS data before encryption or transmission.

    Args:
        data (Union[str, float, int]): Raw GPS data input.

    Returns:
        Union[str, float]: Sanitized GPS data.
    """
    # Use existing sanitization from encryption utils for consistency
    sanitized = encryption_sanitize(data)
    return sanitized


class RouteCalculationError(Exception):
    pass


class MappingServiceInterface:
    """
    Abstract interface for mapping service providers.
    """

    def calculate_route(
        self,
        origin: Tuple[float, float],
        destination: Tuple[float, float],
        waypoints: Optional[List[Tuple[float, float]]] = None,
        mode: str = "driving",
    ) -> Dict[str, Any]:
        """
        Calculate route between origin and destination with optional waypoints.

        Args:
            origin (Tuple[float, float]): Starting coordinate (lat, lon).
            destination (Tuple[float, float]): Ending coordinate (lat, lon).
            waypoints (Optional[List[Tuple[float, float]]]): Intermediate points.
            mode (str): Travel mode, e.g., driving, walking.

        Returns:
            Dict[str, Any]: Route details including distance, duration, and path.

        Raises:
            RouteCalculationError: If route calculation fails.
        """
        raise NotImplementedError("Must implement calculate_route method")


class DummyMappingService(MappingServiceInterface):
    """
    Dummy mapping service for testing and fallback.
    """

    def calculate_route(
        self,
        origin: Tuple[float, float],
        destination: Tuple[float, float],
        waypoints: Optional[List[Tuple[float, float]]] = None,
        mode: str = "driving",
    ) -> Dict[str, Any]:
        # Simple straight-line distance calculation (Haversine formula)
        from math import radians, cos, sin, asin, sqrt

        def haversine(lat1, lon1, lat2, lon2):
            # convert decimal degrees to radians
            lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])
            # haversine formula
            dlon = lon2 - lon1
            dlat = lat2 - lat1
            a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
            c = 2 * asin(sqrt(a))
            r = 6371  # Radius of earth in kilometers
            return c * r

        total_distance_km = 0.0
        points = [origin]
        if waypoints:
            points.extend(waypoints)
        points.append(destination)

        for i in range(len(points) - 1):
            total_distance_km += haversine(points[i][0], points[i][1], points[i + 1][0], points[i + 1][1])

        # Assume average speed 50 km/h for duration estimate
        average_speed_kmh = 50
        duration_hours = total_distance_km / average_speed_kmh
        duration_seconds = int(duration_hours * 3600)

        route = {
            "distance_km": total_distance_km,
            "duration_seconds": duration_seconds,
            "path": points,
            "mode": mode,
            "provider": "dummy",
        }
        logger.debug(f"Dummy route calculated: {route}")
        return route


class GPSServiceClientSingleton:
    """
    Singleton managing GPS service client instance.
    """

    _instance_lock = threading.Lock()
    _instance: Optional["GPSServiceClientSingleton"] = None

    def __init__(self, provider: MappingServiceInterface):
        self.provider = provider
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._cache_lock = threading.Lock()

    @classmethod
    def get_instance(cls, provider: Optional[MappingServiceInterface] = None) -> "GPSServiceClientSingleton":
        with cls._instance_lock:
            if cls._instance is None:
                if provider is None:
                    provider = DummyMappingService()
                cls._instance = cls(provider)
                logger.info(f"GPSServiceClientSingleton instance created with provider {provider.__class__.__name__}")
            return cls._instance

    def _cache_key(self, origin: Tuple[float, float], destination: Tuple[float, float], waypoints: Optional[List[Tuple[float, float]]], mode: str) -> str:
        waypoints_key = ",".join(f"{lat:.6f}:{lon:.6f}" for lat, lon in waypoints) if waypoints else ""
        return f"{origin[0]:.6f}:{origin[1]:.6f}|{destination[0]:.6f}:{destination[1]:.6f}|{waypoints_key}|{mode}"

    def calculate_route(
        self,
        origin: Tuple[float, float],
        destination: Tuple[float, float],
        waypoints: Optional[List[Tuple[float, float]]] = None,
        mode: str = "driving",
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        """
        Calculate route using the configured mapping service provider with caching.

        Args:
            origin (Tuple[float, float]): Starting coordinate.
            destination (Tuple[float, float]): Ending coordinate.
            waypoints (Optional[List[Tuple[float, float]]]): Intermediate points.
            mode (str): Travel mode.
            use_cache (bool): Whether to use cached results.

        Returns:
            Dict[str, Any]: Route details.

        Raises:
            RouteCalculationError: If calculation fails.
        """
        key = self._cache_key(origin, destination, waypoints, mode)
        if use_cache:
            with self._cache_lock:
                if key in self._cache:
                    logger.debug(f"Route cache hit for key: {key}")
                    return self._cache[key]

        try:
            route = self.provider.calculate_route(origin, destination, waypoints, mode)
        except Exception as e:
            logger.error(f"Route calculation failed: {e}")
            raise RouteCalculationError(f"Failed to calculate route: {e}")

        if use_cache:
            with self._cache_lock:
                self._cache[key] = route

        return route

    def clear_cache(self):
        """
        Clear the route calculation cache.
        """
        with self._cache_lock:
            self._cache.clear()
            logger.info("GPSServiceClientSingleton route cache cleared")


class LiveLocationTracker:
    """
    Live location tracking utility for rides.

    Supports thread-safe updates and retrievals of live GPS coordinates.
    """

    def __init__(self):
        self._locations: Dict[str, Tuple[float, float]] = {}
        self._lock = threading.Lock()

    def update_location(self, ride_id: str, latitude: float, longitude: float) -> None:
        """
        Update live location for a given ride.

        Args:
            ride_id (str): Unique ride identifier.
            latitude (float): Latitude coordinate.
            longitude (float): Longitude coordinate.

        Raises:
            GPSValidationError: If coordinates are invalid.
        """
        lat = validate_latitude(latitude)
        lon = validate_longitude(longitude)
        with self._lock:
            self._locations[ride_id] = (lat, lon)
            logger.debug(f"Updated live location for ride {ride_id}: ({lat}, {lon})")

    def get_location(self, ride_id: str) -> Optional[Tuple[float, float]]:
        """
        Retrieve the latest live location for a given ride.

        Args:
            ride_id (str): Unique ride identifier.

        Returns:
            Optional[Tuple[float, float]]: Latest (latitude, longitude) or None if not found.
        """
        with self._lock:
            location = self._locations.get(ride_id)
            logger.debug(f"Retrieved live location for ride {ride_id}: {location}")
            return location

    def remove_location(self, ride_id: str) -> None:
        """
        Remove live location tracking for a ride.

        Args:
            ride_id (str): Unique ride identifier.
        """
        with self._lock:
            if ride_id in self._locations:
                del self._locations[ride_id]
                logger.debug(f"Removed live location tracking for ride {ride_id}")

    def get_all_locations(self) -> Dict[str, Tuple[float, float]]:
        """
        Get all live locations currently tracked.

        Returns:
            Dict[str, Tuple[float, float]]: Mapping of ride_id to coordinates.
        """
        with self._lock:
            snapshot = dict(self._locations)
            logger.debug(f"Retrieved snapshot of all live locations: {len(snapshot)} entries")
            return snapshot


# Facade for GPS and mapping utilities
class GPSFacade:
    """
    Facade providing unified GPS and mapping utilities for the application.
    """

    def __init__(self, mapping_provider: Optional[MappingServiceInterface] = None):
        self._gps_client = GPSServiceClientSingleton.get_instance(mapping_provider)
        self._live_tracker = LiveLocationTracker()

    def validate_and_sanitize_coordinates(self, latitude: float, longitude: float) -> Tuple[float, float]:
        """
        Validate and sanitize GPS coordinates.

        Args:
            latitude (float): Latitude value.
            longitude (float): Longitude value.

        Returns:
            Tuple[float, float]: Validated and sanitized coordinates.
        """
        lat, lon = validate_coordinates(latitude, longitude)
        lat_sanitized = sanitize_gps_data(lat)
        lon_sanitized = sanitize_gps_data(lon)
        logger.debug(f"Validated and sanitized coordinates: ({lat_sanitized}, {lon_sanitized})")
        return lat_sanitized, lon_sanitized

    def calculate_route(
        self,
        origin: Tuple[float, float],
        destination: Tuple[float, float],
        waypoints: Optional[List[Tuple[float, float]]] = None,
        mode: str = "driving",
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        """
        Calculate route between origin and destination.

        Args:
            origin (Tuple[float, float]): Starting coordinate.
            destination (Tuple[float, float]): Ending coordinate.
            waypoints (Optional[List[Tuple[float, float]]]): Intermediate points.
            mode (str): Travel mode.
            use_cache (bool): Use cached results if available.

        Returns:
            Dict[str, Any]: Route details.
        """
        logger.info(f"Calculating route from {origin} to {destination} with mode {mode}")
        return self._gps_client.calculate_route(origin, destination, waypoints, mode, use_cache)

    def update_live_location(self, ride_id: str, latitude: float, longitude: float) -> None:
        """
        Update live location for a ride.

        Args:
            ride_id (str): Ride identifier.
            latitude (float): Latitude coordinate.
            longitude (float): Longitude coordinate.
        """
        logger.info(f"Updating live location for ride {ride_id}")
        self._live_tracker.update_location(ride_id, latitude, longitude)

    def get_live_location(self, ride_id: str) -> Optional[Tuple[float, float]]:
        """
        Get live location for a ride.

        Args:
            ride_id (str): Ride identifier.

        Returns:
            Optional[Tuple[float, float]]: Latest coordinates or None.
        """
        return self._live_tracker.get_location(ride_id)

    def remove_live_location(self, ride_id: str) -> None:
        """
        Remove live location tracking for a ride.

        Args:
            ride_id (str): Ride identifier.
        """
        self._live_tracker.remove_location(ride_id)

    def clear_route_cache(self) -> None:
        """
        Clear cached route calculations.
        """
        self._gps_client.clear_cache()


# Singleton instance of GPSFacade for app-wide use
_gps_facade_instance_lock = threading.Lock()
_gps_facade_instance: Optional[GPSFacade] = None


def get_gps_facade_instance() -> GPSFacade:
    """
    Get singleton instance of GPSFacade.

    Returns:
        GPSFacade: Singleton GPSFacade instance.
    """
    global _gps_facade_instance
    with _gps_facade_instance_lock:
        if _gps_facade_instance is None:
            _gps_facade_instance = GPSFacade()
            logger.info("Created singleton GPSFacade instance")
        return _gps_facade_instance