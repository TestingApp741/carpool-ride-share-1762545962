from datetime import datetime
from uuid import uuid4

from sqlalchemy import Column, String, Text, Integer, DateTime, ForeignKey, Index, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship, validates, Session

from app import db
from models.user import User
from models.ride import Ride

import logging

logger = logging.getLogger(__name__)


class Rating(db.Model):
    __tablename__ = "ratings"

    rating_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4, unique=True, nullable=False)
    ride_id = Column(UUID(as_uuid=True), ForeignKey("rides.ride_id", ondelete="CASCADE"), nullable=False, index=True)
    reviewer_id = Column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    reviewee_id = Column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)

    rating_score = Column(Integer, nullable=False)
    review_text = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    # Relationships
    ride = relationship("Ride", backref="ratings", lazy="joined")
    reviewer = relationship("User", foreign_keys=[reviewer_id], backref="given_ratings", lazy="joined")
    reviewee = relationship("User", foreign_keys=[reviewee_id], backref="received_ratings", lazy="joined")

    __table_args__ = (
        Index("ix_ratings_reviewer_reviewee_ride", "reviewer_id", "reviewee_id", "ride_id", unique=True),
    )

    def __init__(self, ride_id: str, reviewer_id: str, reviewee_id: str, rating_score: int, review_text: str = None):
        self.ride_id = ride_id
        self.reviewer_id = reviewer_id
        self.reviewee_id = reviewee_id
        self.rating_score = rating_score
        self.review_text = review_text

    @validates("rating_score")
    def validate_rating_score(self, key, value):
        if not isinstance(value, int):
            logger.error(f"Invalid type for rating_score: expected int, got {type(value)}")
            raise ValueError("Rating score must be an integer.")
        if value < 1 or value > 5:
            logger.error(f"Invalid rating_score value: {value}. Must be between 1 and 5.")
            raise ValueError("Rating score must be between 1 and 5.")
        return value

    @validates("review_text")
    def validate_review_text(self, key, value):
        if value is not None and not isinstance(value, str):
            logger.error(f"Invalid type for review_text: expected str or None, got {type(value)}")
            raise ValueError("Review text must be a string or None.")
        if value is not None and len(value) > 1000:
            logger.warning("Review text length exceeds 1000 characters; truncating.")
            return value[:1000]
        return value

    @classmethod
    def create_rating(cls, session: Session, ride_id: str, reviewer_id: str, reviewee_id: str, rating_score: int, review_text: str = None):
        """
        Factory method to create and persist a new Rating instance.
        Ensures no duplicate rating exists for the same reviewer-reviewee-ride combination.
        """
        existing = session.query(cls).filter_by(
            ride_id=ride_id,
            reviewer_id=reviewer_id,
            reviewee_id=reviewee_id
        ).first()
        if existing:
            logger.error("Duplicate rating attempt detected for the same reviewer, reviewee, and ride.")
            raise ValueError("Rating already exists for this reviewer, reviewee, and ride combination.")

        rating = cls(
            ride_id=ride_id,
            reviewer_id=reviewer_id,
            reviewee_id=reviewee_id,
            rating_score=rating_score,
            review_text=review_text
        )
        session.add(rating)
        try:
            session.commit()
            logger.info(f"Rating created successfully: {rating.rating_id}")
        except Exception as e:
            session.rollback()
            logger.error(f"Failed to create rating: {e}")
            raise
        return rating

    @classmethod
    def get_ratings_for_user(cls, session: Session, user_id: str, page: int = 1, per_page: int = 20):
        """
        Retrieve paginated ratings received by a user.
        """
        if page < 1:
            page = 1
        if per_page < 1 or per_page > 100:
            per_page = 20

        query = session.query(cls).filter_by(reviewee_id=user_id).order_by(cls.created_at.desc())
        ratings = query.limit(per_page).offset((page - 1) * per_page).all()
        return ratings

    @classmethod
    def get_average_rating_for_user(cls, session: Session, user_id: str):
        """
        Calculate the average rating score received by a user.
        Returns None if no ratings exist.
        """
        avg = session.query(func.avg(cls.rating_score)).filter_by(reviewee_id=user_id).scalar()
        if avg is not None:
            return round(float(avg), 2)
        return None

    def to_dict(self):
        """
        Serialize the Rating instance to a dictionary for API responses.
        """
        return {
            "rating_id": str(self.rating_id),
            "ride_id": str(self.ride_id),
            "reviewer_id": str(self.reviewer_id),
            "reviewee_id": str(self.reviewee_id),
            "rating_score": self.rating_score,
            "review_text": self.review_text,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }