import logging
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session
from sqlalchemy import and_, or_

from models.ride import Ride, RideStatus
from models.user import User
from utils.validation import (
    validate_coordinates,
    validate_ride_creation_input,
    validate_ride_search_input,
)
from utils.gps import (
    calculate_route_distance,
    is_within_radius,
    sanitize_coordinates,
)
from utils.encryption import sanitize_input_for_encryption
from backend.services.notification_service import NotificationService
from backend.services.auth_service import AuthService
from app import db

logger = logging.getLogger(__name__)


class RideService:
    def __init__(
        self,
        db_session: Session,
        notification_service: NotificationService,
        auth_service: AuthService,
    ):
        self.db = db_session
        self.notification_service = notification_service
        self.auth_service = auth_service

    def create_ride(
        self,
        driver_id: int,
        origin: Tuple[float, float],
        destination: Tuple[float, float],
        departure_time: datetime,
        available_seats: int,
        preferences: Optional[dict] = None,
    ) -> Ride:
        """
        Create a new ride offered by a driver.

        :param driver_id: ID of the driver creating the ride
        :param origin: Tuple of (latitude, longitude) for ride origin
        :param destination: Tuple of (latitude, longitude) for ride destination
        :param departure_time: Scheduled departure datetime
        :param available_seats: Number of available seats in the vehicle
        :param preferences: Optional dict of ride preferences (e.g., smoking, music)
        :return: Created Ride object
        :raises ValueError: If input validation fails
        """
        logger.debug(f"Creating ride for driver_id={driver_id} with origin={origin} and destination={destination}")

        # Validate inputs
        if not validate_ride_creation_input(
            origin=origin,
            destination=destination,
            departure_time=departure_time,
            available_seats=available_seats,
            preferences=preferences,
        ):
            logger.error("Ride creation input validation failed")
            raise ValueError("Invalid ride creation input parameters")

        # Validate coordinates
        if not (validate_coordinates(origin) and validate_coordinates(destination)):
            logger.error("Invalid GPS coordinates for origin or destination")
            raise ValueError("Invalid GPS coordinates for origin or destination")

        # Sanitize coordinates before storing
        sanitized_origin = sanitize_coordinates(origin)
        sanitized_destination = sanitize_coordinates(destination)

        # Verify driver exists and is active
        driver = self.db.query(User).filter(User.id == driver_id, User.is_active == True).one_or_none()
        if not driver:
            logger.error(f"Driver with id {driver_id} not found or inactive")
            raise ValueError("Driver not found or inactive")

        # Create Ride instance
        ride = Ride(
            driver_id=driver_id,
            origin_lat=sanitized_origin[0],
            origin_lng=sanitized_origin[1],
            destination_lat=sanitized_destination[0],
            destination_lng=sanitized_destination[1],
            departure_time=departure_time,
            available_seats=available_seats,
            preferences=preferences or {},
            status=RideStatus.REQUESTED,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )

        self.db.add(ride)
        self.db.commit()
        self.db.refresh(ride)

        logger.info(f"Ride created with id={ride.id} by driver_id={driver_id}")

        # Notify followers or interested users (optional, depending on app logic)
        self.notification_service.notify_new_ride(ride)

        return ride

    def search_rides(
        self,
        origin: Tuple[float, float],
        destination: Tuple[float, float],
        earliest_departure: Optional[datetime] = None,
        latest_departure: Optional[datetime] = None,
        max_distance_km: float = 5.0,
        preferences: Optional[dict] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> List[Ride]:
        """
        Search for rides matching criteria.

        :param origin: Tuple of (latitude, longitude) for desired origin
        :param destination: Tuple of (latitude, longitude) for desired destination
        :param earliest_departure: Optional earliest departure datetime filter
        :param latest_departure: Optional latest departure datetime filter
        :param max_distance_km: Maximum distance in km from origin/destination to match
        :param preferences: Optional dict of ride preferences to match
        :param page: Pagination page number (1-based)
        :param page_size: Number of results per page
        :return: List of matching Ride objects
        :raises ValueError: If input validation fails
        """
        logger.debug(f"Searching rides near origin={origin} to destination={destination} with departure window {earliest_departure} - {latest_departure}")

        if not validate_ride_search_input(
            origin=origin,
            destination=destination,
            earliest_departure=earliest_departure,
            latest_departure=latest_departure,
            max_distance_km=max_distance_km,
            preferences=preferences,
            page=page,
            page_size=page_size,
        ):
            logger.error("Ride search input validation failed")
            raise ValueError("Invalid ride search input parameters")

        if not (validate_coordinates(origin) and validate_coordinates(destination)):
            logger.error("Invalid GPS coordinates for origin or destination in search")
            raise ValueError("Invalid GPS coordinates for origin or destination")

        sanitized_origin = sanitize_coordinates(origin)
        sanitized_destination = sanitize_coordinates(destination)

        # Base query: only confirmed rides with available seats and future departure time
        query = self.db.query(Ride).filter(
            Ride.status == RideStatus.CONFIRMED,
            Ride.available_seats > 0,
            Ride.departure_time >= datetime.utcnow(),
        )

        # Filter by departure time window if provided
        if earliest_departure:
            query = query.filter(Ride.departure_time >= earliest_departure)
        if latest_departure:
            query = query.filter(Ride.departure_time <= latest_departure)

        # Fetch candidate rides for spatial filtering
        candidate_rides = query.all()

        # Filter rides by spatial proximity and preferences
        matching_rides = []
        for ride in candidate_rides:
            ride_origin = (ride.origin_lat, ride.origin_lng)
            ride_destination = (ride.destination_lat, ride.destination_lng)

            origin_close = is_within_radius(sanitized_origin, ride_origin, max_distance_km)
            destination_close = is_within_radius(sanitized_destination, ride_destination, max_distance_km)

            if not (origin_close and destination_close):
                continue

            # Match preferences if specified
            if preferences:
                if not self._match_preferences(ride.preferences, preferences):
                    continue

            matching_rides.append(ride)

        # Pagination
        start = (page - 1) * page_size
        end = start + page_size
        paginated_rides = matching_rides[start:end]

        logger.info(f"Found {len(paginated_rides)} rides matching search criteria on page {page}")

        return paginated_rides

    def _match_preferences(self, ride_prefs: dict, search_prefs: dict) -> bool:
        """
        Helper to match ride preferences against search preferences.

        :param ride_prefs: Preferences dict from ride
        :param search_prefs: Preferences dict from search input
        :return: True if ride matches all specified preferences, else False
        """
        for key, value in search_prefs.items():
            if ride_prefs.get(key) != value:
                return False
        return True

    def request_ride(
        self,
        ride_id: int,
        passenger_id: int,
        seats_requested: int = 1,
    ) -> Ride:
        """
        Passenger requests to join a ride.

        :param ride_id: ID of the ride to join
        :param passenger_id: ID of the passenger requesting the ride
        :param seats_requested: Number of seats requested
        :return: Updated Ride object
        :raises ValueError: If request is invalid or ride is unavailable
        """
        logger.debug(f"Passenger {passenger_id} requesting {seats_requested} seats on ride {ride_id}")

        ride = self.db.query(Ride).filter(Ride.id == ride_id).one_or_none()
        if not ride:
            logger.error(f"Ride with id {ride_id} not found")
            raise ValueError("Ride not found")

        if ride.status not in {RideStatus.CONFIRMED, RideStatus.REQUESTED}:
            logger.error(f"Ride {ride_id} is not available for requests (status={ride.status})")
            raise ValueError("Ride is not available for requests")

        if seats_requested <= 0:
            logger.error("Seats requested must be positive")
            raise ValueError("Seats requested must be positive")

        if seats_requested > ride.available_seats:
            logger.error(f"Not enough available seats on ride {ride_id}: requested {seats_requested}, available {ride.available_seats}")
            raise ValueError("Not enough available seats")

        # Check passenger exists and is active
        passenger = self.db.query(User).filter(User.id == passenger_id, User.is_active == True).one_or_none()
        if not passenger:
            logger.error(f"Passenger with id {passenger_id} not found or inactive")
            raise ValueError("Passenger not found or inactive")

        # Add passenger to ride's passenger list (assuming Ride has passengers relationship)
        if passenger in ride.passengers:
            logger.warning(f"Passenger {passenger_id} already requested or joined ride {ride_id}")
            raise ValueError("Passenger already requested or joined this ride")

        ride.passengers.append(passenger)
        ride.available_seats -= seats_requested
        ride.updated_at = datetime.utcnow()

        # If ride was REQUESTED and now has passengers, update status to CONFIRMED
        if ride.status == RideStatus.REQUESTED:
            ride.status = RideStatus.CONFIRMED

        self.db.commit()
        self.db.refresh(ride)

        logger.info(f"Passenger {passenger_id} successfully requested ride {ride_id}")

        # Notify driver of new passenger request
        self.notification_service.notify_ride_request(ride, passenger)

        return ride

    def update_ride_status(self, ride_id: int, new_status: RideStatus) -> Ride:
        """
        Update the status of a ride, enforcing valid lifecycle transitions.

        :param ride_id: ID of the ride to update
        :param new_status: New RideStatus to set
        :return: Updated Ride object
        :raises ValueError: If status transition is invalid or ride not found
        """
        logger.debug(f"Updating ride {ride_id} status to {new_status}")

        ride = self.db.query(Ride).filter(Ride.id == ride_id).one_or_none()
        if not ride:
            logger.error(f"Ride with id {ride_id} not found")
            raise ValueError("Ride not found")

        if not self._is_valid_status_transition(ride.status, new_status):
            logger.error(f"Invalid status transition from {ride.status} to {new_status} for ride {ride_id}")
            raise ValueError(f"Invalid status transition from {ride.status} to {new_status}")

        ride.status = new_status
        ride.updated_at = datetime.utcnow()

        self.db.commit()
        self.db.refresh(ride)

        logger.info(f"Ride {ride_id} status updated to {new_status}")

        # Trigger notifications based on status
        if new_status == RideStatus.CONFIRMED:
            self.notification_service.notify_ride_confirmed(ride)
        elif new_status == RideStatus.COMPLETED:
            self.notification_service.notify_ride_completed(ride)
        elif new_status == RideStatus.CANCELLED:
            self.notification_service.notify_ride_cancelled(ride)

        return ride

    def _is_valid_status_transition(self, current_status: RideStatus, new_status: RideStatus) -> bool:
        """
        Validate if a ride status transition is allowed.

        :param current_status: Current RideStatus
        :param new_status: Desired new RideStatus
        :return: True if transition is valid, else False
        """
        valid_transitions = {
            RideStatus.REQUESTED: {RideStatus.CONFIRMED, RideStatus.CANCELLED},
            RideStatus.CONFIRMED: {RideStatus.COMPLETED, RideStatus.CANCELLED},
            RideStatus.COMPLETED: set(),
            RideStatus.CANCELLED: set(),
        }
        return new_status in valid_transitions.get(current_status, set())

    def cancel_ride(self, ride_id: int, user_id: int) -> Ride:
        """
        Cancel a ride either by driver or passenger.

        :param ride_id: ID of the ride to cancel
        :param user_id: ID of the user requesting cancellation
        :return: Updated Ride object
        :raises ValueError: If cancellation is not permitted
        """
        logger.debug(f"User {user_id} requesting cancellation of ride {ride_id}")

        ride = self.db.query(Ride).filter(Ride.id == ride_id).one_or_none()
        if not ride:
            logger.error(f"Ride {ride_id} not found for cancellation")
            raise ValueError("Ride not found")

        # Check if user is driver or passenger on the ride
        is_driver = ride.driver_id == user_id
        is_passenger = any(p.id == user_id for p in ride.passengers)

        if not (is_driver or is_passenger):
            logger.error(f"User {user_id} is not authorized to cancel ride {ride_id}")
            raise ValueError("User not authorized to cancel this ride")

        # Update ride status to CANCELLED if driver cancels
        if is_driver:
            if ride.status in {RideStatus.COMPLETED, RideStatus.CANCELLED}:
                logger.error(f"Cannot cancel ride {ride_id} in status {ride.status}")
                raise ValueError("Cannot cancel completed or already cancelled ride")

            ride.status = RideStatus.CANCELLED
            ride.updated_at = datetime.utcnow()
            self.db.commit()
            self.db.refresh(ride)

            logger.info(f"Ride {ride_id} cancelled by driver {user_id}")

            self.notification_service.notify_ride_cancelled(ride)
            return ride

        # If passenger cancels, remove passenger from ride and update available seats
        if is_passenger:
            if ride.status not in {RideStatus.CONFIRMED, RideStatus.REQUESTED}:
                logger.error(f"Cannot cancel participation in ride {ride_id} with status {ride.status}")
                raise ValueError("Cannot cancel participation in completed or cancelled ride")

            passenger = next(p for p in ride.passengers if p.id == user_id)
            ride.passengers.remove(passenger)
            ride.available_seats += 1
            ride.updated_at = datetime.utcnow()

            # If no passengers remain and ride was CONFIRMED, revert to REQUESTED
            if not ride.passengers and ride.status == RideStatus.CONFIRMED:
                ride.status = RideStatus.REQUESTED

            self.db.commit()
            self.db.refresh(ride)

            logger.info(f"Passenger {user_id} cancelled participation in ride {ride_id}")

            self.notification_service.notify_passenger_cancelled(ride, passenger)
            return ride

        # Should not reach here
        logger.error(f"Unexpected cancellation flow for user {user_id} on ride {ride_id}")
        raise ValueError("Invalid cancellation request")

    def get_ride_details(self, ride_id: int) -> Optional[Ride]:
        """
        Retrieve detailed information about a ride.

        :param ride_id: ID of the ride
        :return: Ride object or None if not found
        """
        ride = self.db.query(Ride).filter(Ride.id == ride_id).one_or_none()
        if ride:
            logger.debug(f"Retrieved details for ride {ride_id}")
        else:
            logger.warning(f"Ride {ride_id} not found")
        return ride

    def match_rides_for_passenger(
        self,
        passenger_origin: Tuple[float, float],
        passenger_destination: Tuple[float, float],
        departure_time_window: Tuple[datetime, datetime],
        preferences: Optional[dict] = None,
        max_distance_km: float = 5.0,
        max_results: int = 10,
    ) -> List[Ride]:
        """
        Perform real-time ride matching for a passenger based on origin, destination, time window, and preferences.

        :param passenger_origin: Passenger's origin coordinates
        :param passenger_destination: Passenger's destination coordinates
        :param departure_time_window: Tuple of (earliest, latest) departure datetime
        :param preferences: Optional ride preferences to match
        :param max_distance_km: Maximum distance in km for spatial matching
        :param max_results: Maximum number of matched rides to return
        :return: List of matched Ride objects
        """
        logger.debug(f"Matching rides for passenger from {passenger_origin} to {passenger_destination} within {departure_time_window}")

        earliest, latest = departure_time_window

        # Search rides with filtering and spatial matching
        candidate_rides = self.search_rides(
            origin=passenger_origin,
            destination=passenger_destination,
            earliest_departure=earliest,
            latest_departure=latest,
            max_distance_km=max_distance_km,
            preferences=preferences,
            page=1,
            page_size=100,  # fetch more for ranking
        )

        # Rank rides by route distance difference or other heuristics
        ranked_rides = sorted(
            candidate_rides,
            key=lambda ride: self._calculate_match_score(
                ride,
                passenger_origin,
                passenger_destination,
            ),
        )

        logger.info(f"Matched {len(ranked_rides)} rides for passenger, returning top {max_results}")

        return ranked_rides[:max_results]

    def _calculate_match_score(
        self,
        ride: Ride,
        passenger_origin: Tuple[float, float],
        passenger_destination: Tuple[float, float],
    ) -> float:
        """
        Calculate a score representing how well a ride matches passenger's route.

        Lower score means better match.

        :param ride: Ride object
        :param passenger_origin: Passenger origin coordinates
        :param passenger_destination: Passenger destination coordinates
        :return: Match score as float
        """
        ride_origin = (ride.origin_lat, ride.origin_lng)
        ride_destination = (ride.destination_lat, ride.destination_lng)

        # Calculate distances between passenger and ride origins/destinations
        origin_distance = calculate_route_distance(passenger_origin, ride_origin)
        destination_distance = calculate_route_distance(passenger_destination, ride_destination)

        # Sum distances as simple heuristic
        score = origin_distance + destination_distance

        logger.debug(f"Match score for ride {ride.id}: {score:.2f}")

        return score

    def notify_ride_updates(self, ride: Ride) -> None:
        """
        Trigger notifications to all participants about ride updates.

        :param ride: Ride object with updated information
        """
        logger.debug(f"Notifying participants of updates for ride {ride.id}")

        # Notify driver
        driver = self.db.query(User).filter(User.id == ride.driver_id).one_or_none()
        if driver:
            self.notification_service.notify_driver_ride_update(driver, ride)

        # Notify passengers
        for passenger in ride.passengers:
            self.notification_service.notify_passenger_ride_update(passenger, ride)

    def cleanup_expired_rides(self) -> int:
        """
        Cleanup rides that are expired or stale (e.g., requested rides older than 24 hours).

        :return: Number of rides cleaned up
        """
        expiration_threshold = datetime.utcnow() - timedelta(hours=24)
        expired_rides = self.db.query(Ride).filter(
            and_(
                Ride.status == RideStatus.REQUESTED,
                Ride.created_at < expiration_threshold,
            )
        ).all()

        count = 0
        for ride in expired_rides:
            ride.status = RideStatus.CANCELLED
            ride.updated_at = datetime.utcnow()
            count += 1
            self.notification_service.notify_ride_cancelled(ride)

        self.db.commit()

        logger.info(f"Cleaned up {count} expired rides")

        return count