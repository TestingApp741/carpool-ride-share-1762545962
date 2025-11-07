from datetime import datetime
import enum
import logging
import uuid

from sqlalchemy import (
    Column,
    String,
    DateTime,
    Enum,
    ForeignKey,
    Text,
    Boolean,
    Index,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship, validates, Session

from app import db
from models.user import User
from models.ride import Ride
from models.rating import Rating
from models.payment import Payment

logger = logging.getLogger(__name__)


class AdminRole(enum.Enum):
    SUPERADMIN = "superadmin"
    MODERATOR = "moderator"
    SUPPORT = "support"


class ReportStatus(enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    REJECTED = "rejected"


class Admin(db.Model):
    __tablename__ = "admins"

    admin_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=False, unique=True)
    role = Column(Enum(AdminRole), nullable=False, default=AdminRole.SUPPORT)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    is_active = Column(Boolean, nullable=False, default=True)

    user = relationship("User", backref="admin_profile", uselist=False)

    def __repr__(self):
        return f"<Admin {self.admin_id} role={self.role.value} user_id={self.user_id}>"

    @classmethod
    def create_admin(cls, session: Session, user: User, role: AdminRole = AdminRole.SUPPORT) -> "Admin":
        if not user:
            logger.error("Attempted to create Admin with invalid user: %s", user)
            raise ValueError("Valid User instance required to create Admin")
        existing_admin = session.query(cls).filter_by(user_id=user.user_id).one_or_none()
        if existing_admin:
            logger.warning("Admin already exists for user_id=%s", user.user_id)
            return existing_admin
        admin = cls(user_id=user.user_id, role=role)
        session.add(admin)
        try:
            session.commit()
            logger.info("Created new Admin %s for user_id=%s", admin.admin_id, user.user_id)
        except Exception as e:
            session.rollback()
            logger.exception("Failed to create Admin for user_id=%s: %s", user.user_id, e)
            raise
        return admin

    def deactivate(self, session: Session):
        if not self.is_active:
            logger.info("Admin %s already deactivated", self.admin_id)
            return
        self.is_active = False
        try:
            session.commit()
            logger.info("Deactivated Admin %s", self.admin_id)
        except Exception as e:
            session.rollback()
            logger.exception("Failed to deactivate Admin %s: %s", self.admin_id, e)
            raise


class ReportType(enum.Enum):
    USER = "user"
    RIDE = "ride"
    RATING = "rating"
    PAYMENT = "payment"
    OTHER = "other"


class Report(db.Model):
    __tablename__ = "reports"

    report_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reporter_id = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=False)
    reported_user_id = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=True)
    ride_id = Column(UUID(as_uuid=True), ForeignKey("rides.ride_id"), nullable=True)
    rating_id = Column(UUID(as_uuid=True), ForeignKey("ratings.rating_id"), nullable=True)
    payment_id = Column(UUID(as_uuid=True), ForeignKey("payments.payment_id"), nullable=True)

    report_type = Column(Enum(ReportType), nullable=False)
    status = Column(Enum(ReportStatus), nullable=False, default=ReportStatus.OPEN)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    resolved_by_admin_id = Column(UUID(as_uuid=True), ForeignKey("admins.admin_id"), nullable=True)
    resolution_notes = Column(Text, nullable=True)

    reporter = relationship("User", foreign_keys=[reporter_id], backref="reports_made")
    reported_user = relationship("User", foreign_keys=[reported_user_id], backref="reports_received")
    ride = relationship("Ride", backref="reports")
    rating = relationship("Rating", backref="reports")
    payment = relationship("Payment", backref="reports")
    resolved_by_admin = relationship("Admin", backref="resolved_reports")

    __table_args__ = (
        Index("ix_reports_status_created_at", "status", "created_at"),
        Index("ix_reports_reporter_id", "reporter_id"),
        Index("ix_reports_reported_user_id", "reported_user_id"),
    )

    def __repr__(self):
        return f"<Report {self.report_id} type={self.report_type.value} status={self.status.value}>"

    @validates("status")
    def validate_status(self, key, value):
        if not isinstance(value, ReportStatus):
            raise ValueError(f"Invalid status: {value}")
        return value

    @validates("report_type")
    def validate_report_type(self, key, value):
        if not isinstance(value, ReportType):
            raise ValueError(f"Invalid report_type: {value}")
        return value

    def mark_in_progress(self, session: Session, admin: Admin):
        if self.status != ReportStatus.OPEN:
            logger.warning("Report %s status is not OPEN, cannot mark in progress", self.report_id)
            return
        self.status = ReportStatus.IN_PROGRESS
        self.resolved_by_admin = admin
        self.updated_at = datetime.utcnow()
        try:
            session.commit()
            logger.info("Report %s marked as IN_PROGRESS by admin %s", self.report_id, admin.admin_id)
        except Exception as e:
            session.rollback()
            logger.exception("Failed to mark Report %s as IN_PROGRESS: %s", self.report_id, e)
            raise

    def resolve(self, session: Session, admin: Admin, resolution_notes: str):
        if self.status not in {ReportStatus.OPEN, ReportStatus.IN_PROGRESS}:
            logger.warning("Report %s status is not OPEN or IN_PROGRESS, cannot resolve", self.report_id)
            return
        self.status = ReportStatus.RESOLVED
        self.resolution_notes = resolution_notes
        self.resolved_by_admin = admin
        self.updated_at = datetime.utcnow()
        try:
            session.commit()
            logger.info("Report %s resolved by admin %s", self.report_id, admin.admin_id)
        except Exception as e:
            session.rollback()
            logger.exception("Failed to resolve Report %s: %s", self.report_id, e)
            raise

    def reject(self, session: Session, admin: Admin, resolution_notes: str):
        if self.status not in {ReportStatus.OPEN, ReportStatus.IN_PROGRESS}:
            logger.warning("Report %s status is not OPEN or IN_PROGRESS, cannot reject", self.report_id)
            return
        self.status = ReportStatus.REJECTED
        self.resolution_notes = resolution_notes
        self.resolved_by_admin = admin
        self.updated_at = datetime.utcnow()
        try:
            session.commit()
            logger.info("Report %s rejected by admin %s", self.report_id, admin.admin_id)
        except Exception as e:
            session.rollback()
            logger.exception("Failed to reject Report %s: %s", self.report_id, e)
            raise

    @classmethod
    def create_report(
        cls,
        session: Session,
        reporter: User,
        report_type: ReportType,
        title: str,
        description: str = None,
        reported_user: User = None,
        ride: Ride = None,
        rating: Rating = None,
        payment: Payment = None,
    ) -> "Report":
        if not reporter:
            logger.error("Reporter user must be provided to create a report")
            raise ValueError("Reporter user is required")
        if not title or not title.strip():
            logger.error("Report title must be non-empty")
            raise ValueError("Report title is required")
        report = cls(
            reporter_id=reporter.user_id,
            report_type=report_type,
            title=title.strip(),
            description=description.strip() if description else None,
            reported_user_id=reported_user.user_id if reported_user else None,
            ride_id=ride.ride_id if ride else None,
            rating_id=rating.rating_id if rating else None,
            payment_id=payment.payment_id if payment else None,
            status=ReportStatus.OPEN,
        )
        session.add(report)
        try:
            session.commit()
            logger.info("Created new Report %s by reporter %s", report.report_id, reporter.user_id)
        except Exception as e:
            session.rollback()
            logger.exception("Failed to create Report by reporter %s: %s", reporter.user_id, e)
            raise
        return report