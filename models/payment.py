import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional, Dict, Any

from sqlalchemy import (
    Column,
    String,
    DateTime,
    Numeric,
    Enum,
    ForeignKey,
    Index,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship, validates, Session

from models.user import User
from models.ride import Ride
from app import db

import enum
import logging

logger = logging.getLogger(__name__)


class PaymentStatus(enum.Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class Payment(db.Model):
    __tablename__ = "payments"

    payment_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, unique=True, nullable=False)
    transaction_id = Column(String(128), unique=True, nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    ride_id = Column(UUID(as_uuid=True), ForeignKey("rides.ride_id", ondelete="CASCADE"), nullable=False, index=True)

    amount = Column(Numeric(precision=10, scale=2), nullable=False)
    currency = Column(String(3), nullable=False, default="USD")

    status = Column(Enum(PaymentStatus), nullable=False, default=PaymentStatus.PENDING)

    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    # Relationships
    user = relationship("User", backref="payments", lazy="joined")
    ride = relationship("Ride", backref="payments", lazy="joined")

    # Sensitive payment details should never be stored here (e.g., card numbers, CVV)
    # Only store tokenized or gateway-provided transaction references

    __table_args__ = (
        Index("ix_payments_transaction_id", "transaction_id"),
        Index("ix_payments_user_id", "user_id"),
        Index("ix_payments_ride_id", "ride_id"),
    )

    def __repr__(self) -> str:
        return (
            f"<Payment(payment_id={self.payment_id}, transaction_id={self.transaction_id}, "
            f"user_id={self.user_id}, ride_id={self.ride_id}, amount={self.amount}, "
            f"currency={self.currency}, status={self.status.name}, created_at={self.created_at})>"
        )

    @validates("amount")
    def validate_amount(self, key: str, value: Decimal) -> Decimal:
        if value <= 0:
            logger.error(f"Invalid payment amount: {value}")
            raise ValueError("Payment amount must be positive")
        return value

    @validates("currency")
    def validate_currency(self, key: str, value: str) -> str:
        if not value or len(value) != 3:
            logger.error(f"Invalid currency code: {value}")
            raise ValueError("Currency must be a 3-letter ISO code")
        return value.upper()

    @validates("status")
    def validate_status(self, key: str, value: PaymentStatus) -> PaymentStatus:
        if not isinstance(value, PaymentStatus):
            logger.error(f"Invalid payment status: {value}")
            raise ValueError("Invalid payment status")
        return value

    @classmethod
    def create_payment(
        cls,
        session: Session,
        transaction_id: str,
        user_id: uuid.UUID,
        ride_id: uuid.UUID,
        amount: Decimal,
        currency: str = "USD",
    ) -> "Payment":
        """
        Factory method to create a new Payment record with initial status PENDING.
        """
        logger.debug(
            f"Creating payment: transaction_id={transaction_id}, user_id={user_id}, ride_id={ride_id}, amount={amount}, currency={currency}"
        )
        payment = cls(
            transaction_id=transaction_id,
            user_id=user_id,
            ride_id=ride_id,
            amount=amount,
            currency=currency,
            status=PaymentStatus.PENDING,
        )
        session.add(payment)
        try:
            session.commit()
            logger.info(f"Payment created successfully: {payment}")
        except Exception as e:
            session.rollback()
            logger.error(f"Failed to create payment: {e}")
            raise
        return payment

    def update_status(self, session: Session, new_status: PaymentStatus) -> None:
        """
        Update the payment status with validation of allowed transitions.
        """
        logger.debug(f"Updating payment status from {self.status} to {new_status} for payment_id={self.payment_id}")

        allowed_transitions = {
            PaymentStatus.PENDING: {PaymentStatus.COMPLETED, PaymentStatus.FAILED, PaymentStatus.CANCELLED},
            PaymentStatus.COMPLETED: {PaymentStatus.REFUNDED},
            PaymentStatus.FAILED: set(),
            PaymentStatus.CANCELLED: set(),
            PaymentStatus.REFUNDED: set(),
        }

        if new_status == self.status:
            logger.warning(f"Payment status is already {new_status}, no update performed.")
            return

        if new_status not in allowed_transitions.get(self.status, set()):
            logger.error(
                f"Invalid status transition from {self.status} to {new_status} for payment_id={self.payment_id}"
            )
            raise ValueError(f"Cannot transition payment status from {self.status} to {new_status}")

        self.status = new_status
        try:
            session.commit()
            logger.info(f"Payment status updated to {new_status} for payment_id={self.payment_id}")
        except Exception as e:
            session.rollback()
            logger.error(f"Failed to update payment status: {e}")
            raise

    def generate_receipt(self) -> Dict[str, Any]:
        """
        Generate a payment receipt dictionary suitable for rendering or sending to users.
        Sensitive data is excluded.
        """
        receipt = {
            "payment_id": str(self.payment_id),
            "transaction_id": self.transaction_id,
            "user_id": str(self.user_id),
            "ride_id": str(self.ride_id),
            "amount": f"{self.amount:.2f}",
            "currency": self.currency,
            "status": self.status.value,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "user_name": f"{self.user.first_name} {self.user.last_name}" if self.user else None,
            "ride_origin": self.ride.origin if self.ride else None,
            "ride_destination": self.ride.destination if self.ride else None,
        }
        logger.debug(f"Generated receipt for payment_id={self.payment_id}: {receipt}")
        return receipt

    @classmethod
    def get_payments_for_user(
        cls,
        session: Session,
        user_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
        status_filter: Optional[PaymentStatus] = None,
    ) -> list["Payment"]:
        """
        Retrieve payments for a specific user with optional status filtering and pagination.
        """
        query = session.query(cls).filter(cls.user_id == user_id)
        if status_filter:
            query = query.filter(cls.status == status_filter)
        payments = query.order_by(cls.created_at.desc()).limit(limit).offset(offset).all()
        logger.debug(f"Retrieved {len(payments)} payments for user_id={user_id} with status_filter={status_filter}")
        return payments

    @classmethod
    def get_payment_by_transaction_id(cls, session: Session, transaction_id: str) -> Optional["Payment"]:
        """
        Retrieve a payment by its transaction ID.
        """
        payment = session.query(cls).filter(cls.transaction_id == transaction_id).one_or_none()
        if payment:
            logger.debug(f"Found payment for transaction_id={transaction_id}: {payment}")
        else:
            logger.warning(f"No payment found for transaction_id={transaction_id}")
        return payment