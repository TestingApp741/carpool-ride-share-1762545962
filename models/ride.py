import uuid
from datetime import datetime
from typing import Optional, List, Tuple

from sqlalchemy import (
    Column,
    String,
    Numeric,
    DateTime,
    Enum,
    ForeignKey,
    Boolean,
    Index,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship, backref, Session, validates

from models.user import User
from app import db

import enum
import logging

logger = logging.getLogger(__name__)


class RideStatus(enum.Enum):
    REQUESTED = "requested"
    CONFIRMED = "confirmed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class Ride(db.Model):
    __tablename__ = "rides"

    ride_id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        unique=True,
        nullable=False,
    )
    driver_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    origin = Column(String(255), nullable=False)
    origin_latitude = Column(Numeric(9, 6), nullable=False, index=True)
    origin_longitude = Column(Numeric(9, 6), nullable=False, index=True)
    destination = Column(String(255), nullable=False)
    destination_latitude = Column(Numeric(9, 6), nullable=False, index=True)
    destination_longitude = Column(Numeric(9, 6), nullable=False, index=True)
    departure_time = Column(DateTime(timezone=True), nullable=False, index=True)
    available_seats = Column(
        Numeric(2, 0), nullable=False
    )  # Assuming max 99 seats, integer stored as numeric
    price_per_seat = Column(Numeric(10, 2), nullable=False)
    status = Column(
        Enum(RideStatus), nullable=False, default=RideStatus.REQUESTED, index=True
    )
    smoking_allowed = Column(Boolean, nullable=False, default=False)
    music_allowed = Column(Boolean, nullable=False, default=True)
    pets_allowed = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    # Relationships
    driver = relationship(
        User,
        backref=backref("rides", cascade="all, delete-orphan", lazy="dynamic"),
        lazy="joined",
    )
    bookings = relationship(
        "Booking",
        backref="ride",
        cascade="all, delete-orphan",
        lazy="dynamic",
        passive_deletes=True,
    )

    __table_args__ = (
        Index(
            "idx_rides_origin_lat_long",
            "origin_latitude",
            "origin_longitude",
        ),
        Index(
            "idx_rides_destination_lat_long",
            "destination_latitude",
            "destination_longitude",
        ),
        Index("idx_rides_departure_time", "departure_time"),
    )

    def __repr__(self) -> str:
        return (
            f"<Ride(ride_id={self.ride_id}, driver_id={self.driver_id}, "
            f"origin={self.origin}, destination={self.destination}, "
            f"departure_time={self.departure_time.isoformat()}, status={self.status.name})>"
        )

    @validates(
        "origin_latitude",
        "origin_longitude",
        "destination_latitude",
        "destination_longitude",
    )
    def validate_coordinates(self, key: str, value: float) -> float:
        if key.endswith("latitude"):
            if not (-90.0 <= value <= 90.0):
                raise ValueError(f"{key} must be between -90 and 90 degrees")
        elif key.endswith("longitude"):
            if not (-180.0 <= value <= 180.0):
                raise ValueError(f"{key} must be between -180 and 180 degrees")
        return value

    @validates("available_seats")
    def validate_available_seats(self, key: str, value: int) -> int:
        if value < 1:
            raise ValueError("available_seats must be at least 1")
        return value

    @validates("price_per_seat")
    def validate_price_per_seat(self, key: str, value: float) -> float:
        if value < 0:
            raise ValueError("price_per_seat must be non-negative")
        return value

    @classmethod
    def create(
        cls,
        session: Session,
        driver_id: uuid.UUID,
        origin: str,
        origin_latitude: float,
        origin_longitude: float,
        destination: str,
        destination_latitude: float,
        destination_longitude: float,
        departure_time: datetime,
        available_seats: int,
        price_per_seat: float,
        smoking_allowed: bool = False,
        music_allowed: bool = True,
        pets_allowed: bool = False,
    ) -> "Ride":
        try:
            ride = cls(
                driver_id=driver_id,
                origin=origin,
                origin_latitude=origin_latitude,
                origin_longitude=origin_longitude,
                destination=destination,
                destination_latitude=destination_latitude,
                destination_longitude=destination_longitude,
                departure_time=departure_time,
                available_seats=available_seats,
                price_per_seat=price_per_seat,
                smoking_allowed=smoking_allowed,
                music_allowed=music_allowed,
                pets_allowed=pets_allowed,
                status=RideStatus.REQUESTED,
            )
            session.add(ride)
            session.commit()
            logger.info(f"Created new ride with ride_id={ride.ride_id}")
            return ride
        except Exception as e:
            session.rollback()
            logger.error(f"Failed to create ride: {e}", exc_info=True)
            raise

    @classmethod
    def search(
        cls,
        session: Session,
        origin_bounds: Tuple[float, float, float, float],
        destination_bounds: Tuple[float, float, float, float],
        departure_time_start: Optional[datetime] = None,
        departure_time_end: Optional[datetime] = None,
        max_price_per_seat: Optional[float] = None,
        smoking_allowed: Optional[bool] = None,
        music_allowed: Optional[bool] = None,
        pets_allowed: Optional[bool] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List["Ride"]:
        """
        Search rides by bounding box for origin and destination coordinates,
        optional departure time range, price, and preferences.
        origin_bounds and destination_bounds are tuples of (min_lat, max_lat, min_long, max_long).
        """
        query = session.query(cls).filter(
            cls.origin_latitude >= origin_bounds[0],
            cls.origin_latitude <= origin_bounds[1],
            cls.origin_longitude >= origin_bounds[2],
            cls.origin_longitude <= origin_bounds[3],
            cls.destination_latitude >= destination_bounds[0],
            cls.destination_latitude <= destination_bounds[1],
            cls.destination_longitude >= destination_bounds[2],
            cls.destination_longitude <= destination_bounds[3],
            cls.status == RideStatus.CONFIRMED,
            cls.available_seats > 0,
        )

        if departure_time_start:
            query = query.filter(cls.departure_time >= departure_time_start)
        if departure_time_end:
            query = query.filter(cls.departure_time <= departure_time_end)
        if max_price_per_seat is not None:
            query = query.filter(cls.price_per_seat <= max_price_per_seat)
        if smoking_allowed is not None:
            query = query.filter(cls.smoking_allowed == smoking_allowed)
        if music_allowed is not None:
            query = query.filter(cls.music_allowed == music_allowed)
        if pets_allowed is not None:
            query = query.filter(cls.pets_allowed == pets_allowed)

        rides = query.order_by(cls.departure_time.asc()).limit(limit).offset(offset).all()
        logger.debug(
            f"Search query returned {len(rides)} rides with filters: "
            f"origin_bounds={origin_bounds}, destination_bounds={destination_bounds}, "
            f"departure_time_start={departure_time_start}, departure_time_end={departure_time_end}, "
            f"max_price_per_seat={max_price_per_seat}, smoking_allowed={smoking_allowed}, "
            f"music_allowed={music_allowed}, pets_allowed={pets_allowed}, limit={limit}, offset={offset}"
        )
        return rides

    def book_seat(self, session: Session, passenger_id: uuid.UUID) -> bool:
        """
        Attempt to book a seat on this ride for the given passenger.
        Returns True if booking succeeded, False otherwise.
        """
        if self.status != RideStatus.CONFIRMED:
            logger.warning(
                f"Cannot book seat: Ride {self.ride_id} status is {self.status}, not CONFIRMED"
            )
            return False
        if self.available_seats < 1:
            logger.warning(f"Cannot book seat: Ride {self.ride_id} has no available seats")
            return False

        from models.booking import Booking  # Import here to avoid circular import

        try:
            # Check if passenger already has a booking for this ride
            existing_booking = (
                session.query(Booking)
                .filter_by(ride_id=self.ride_id, passenger_id=passenger_id)
                .first()
            )
            if existing_booking:
                logger.info(
                    f"Passenger {passenger_id} already has a booking for ride {self.ride_id}"
                )
                return False

            booking = Booking(
                ride_id=self.ride_id,
                passenger_id=passenger_id,
                status="confirmed",
                booked_at=datetime.utcnow(),
            )
            session.add(booking)
            self.available_seats -= 1
            session.commit()
            logger.info(
                f"Booked seat for passenger {passenger_id} on ride {self.ride_id}, "
                f"remaining seats: {self.available_seats}"
            )
            return True
        except Exception as e:
            session.rollback()
            logger.error(f"Failed to book seat on ride {self.ride_id}: {e}", exc_info=True)
            return False

    def cancel_ride(self, session: Session) -> None:
        """
        Cancel the ride and cascade cancel all bookings.
        """
        if self.status == RideStatus.CANCELLED:
            logger.info(f"Ride {self.ride_id} is already cancelled")
            return
        try:
            self.status = RideStatus.CANCELLED
            # Cascade cancel bookings
            for booking in self.bookings.filter_by(status="confirmed").all():
                booking.status = "cancelled"
            session.commit()
            logger.info(f"Ride {self.ride_id} and all bookings cancelled")
        except Exception as e:
            session.rollback()
            logger.error(f"Failed to cancel ride {self.ride_id}: {e}", exc_info=True)
            raise

    def update_status(self, session: Session, new_status: RideStatus) -> None:
        """
        Update the ride status with validation.
        """
        valid_transitions = {
            RideStatus.REQUESTED: [RideStatus.CONFIRMED, RideStatus.CANCELLED],
            RideStatus.CONFIRMED: [RideStatus.COMPLETED, RideStatus.CANCELLED],
            RideStatus.COMPLETED: [],
            RideStatus.CANCELLED: [],
        }
        if new_status not in valid_transitions[self.status]:
            raise ValueError(
                f"Invalid status transition from {self.status} to {new_status}"
            )
        try:
            self.status = new_status
            session.commit()
            logger.info(f"Ride {self.ride_id} status updated to {new_status}")
        except Exception as e:
            session.rollback()
            logger.error(
                f"Failed to update status for ride {self.ride_id} to {new_status}: {e}",
                exc_info=True,
            )
            raise