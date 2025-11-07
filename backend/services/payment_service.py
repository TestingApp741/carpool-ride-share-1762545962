import logging
from typing import Optional, Dict, Any, Union
from decimal import Decimal
from datetime import datetime

from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from models.payment import Payment, PaymentStatus, PaymentMethod
from models.user import User
from models.ride import Ride, RideStatus
from utils.encryption import (
    encrypt_sensitive_data,
    decrypt_sensitive_data,
    sanitize_input_for_encryption,
)
from utils.validation import (
    validate_currency_code,
    validate_amount,
    validate_payment_method,
    validate_transaction_id,
)
from backend.services.auth_service import AuthService, AuthorizationError
from backend.services.ride_service import RideService, RideStatusTransitionError

logger = logging.getLogger(__name__)


class PaymentProcessingError(Exception):
    pass


class PaymentAuthorizationError(Exception):
    pass


class PaymentService:
    def __init__(
        self,
        db_session: Session,
        auth_service: AuthService,
        ride_service: RideService,
        payment_gateway_clients: Optional[Dict[str, Any]] = None,
    ):
        """
        Initialize PaymentService with dependencies.

        :param db_session: SQLAlchemy session for DB operations.
        :param auth_service: AuthService instance for user auth checks.
        :param ride_service: RideService instance for ride lifecycle coordination.
        :param payment_gateway_clients: Optional dict of payment gateway clients keyed by provider name.
        """
        self.db_session = db_session
        self.auth_service = auth_service
        self.ride_service = ride_service
        self.payment_gateway_clients = payment_gateway_clients or {}

    def _authorize_user_for_payment(self, user: User, ride: Ride) -> None:
        """
        Ensure the user is authorized to make or query payments for the given ride.

        :param user: User instance.
        :param ride: Ride instance.
        :raises PaymentAuthorizationError: if user is not authorized.
        """
        if not self.auth_service.is_user_authorized_for_ride(user, ride):
            logger.warning(
                f"Unauthorized payment access attempt by user_id={user.id} for ride_id={ride.id}"
            )
            raise PaymentAuthorizationError("User not authorized for this payment operation.")

    def _validate_payment_input(
        self,
        amount: Union[Decimal, float, str],
        currency: str,
        payment_method: str,
        transaction_id: Optional[str] = None,
    ) -> Decimal:
        """
        Validate payment input parameters.

        :param amount: Payment amount.
        :param currency: Currency code (ISO 4217).
        :param payment_method: Payment method identifier.
        :param transaction_id: Optional transaction ID for idempotency.
        :return: Validated and normalized Decimal amount.
        :raises ValueError: if validation fails.
        """
        validated_amount = validate_amount(amount)
        if not validate_currency_code(currency):
            logger.error(f"Invalid currency code: {currency}")
            raise ValueError(f"Invalid currency code: {currency}")
        if not validate_payment_method(payment_method):
            logger.error(f"Unsupported payment method: {payment_method}")
            raise ValueError(f"Unsupported payment method: {payment_method}")
        if transaction_id and not validate_transaction_id(transaction_id):
            logger.error(f"Invalid transaction ID format: {transaction_id}")
            raise ValueError(f"Invalid transaction ID format: {transaction_id}")
        return validated_amount

    def _encrypt_payment_data(self, payment_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Encrypt sensitive payment data fields.

        :param payment_data: Dict containing payment data.
        :return: Dict with encrypted sensitive fields.
        """
        encrypted_data = {}
        for key, value in payment_data.items():
            if key in {"card_number", "cvv", "transaction_token"} and value is not None:
                sanitized_value = sanitize_input_for_encryption(str(value))
                encrypted_data[key] = encrypt_sensitive_data(sanitized_value)
            else:
                encrypted_data[key] = value
        return encrypted_data

    def _decrypt_payment_data(self, payment: Payment) -> Dict[str, Any]:
        """
        Decrypt sensitive payment data fields from a Payment ORM instance.

        :param payment: Payment ORM instance.
        :return: Dict with decrypted sensitive fields.
        """
        decrypted_data = {}
        for field in ["card_number", "cvv", "transaction_token"]:
            encrypted_value = getattr(payment, field, None)
            if encrypted_value:
                try:
                    decrypted_data[field] = decrypt_sensitive_data(encrypted_value)
                except Exception as e:
                    logger.error(f"Failed to decrypt {field} for payment_id={payment.id}: {e}")
                    decrypted_data[field] = None
            else:
                decrypted_data[field] = None
        return decrypted_data

    def create_payment(
        self,
        user: User,
        ride_id: int,
        amount: Union[Decimal, float, str],
        currency: str,
        payment_method: str,
        payment_details: Dict[str, Any],
        transaction_id: Optional[str] = None,
    ) -> Payment:
        """
        Create and initiate a new payment transaction for a ride.

        :param user: User initiating the payment.
        :param ride_id: ID of the ride to pay for.
        :param amount: Payment amount.
        :param currency: Currency code.
        :param payment_method: Payment method identifier.
        :param payment_details: Dict containing payment method details (e.g., card info).
        :param transaction_id: Optional transaction ID for idempotency.
        :return: Created Payment ORM instance.
        :raises PaymentProcessingError: on failure to process payment.
        :raises PaymentAuthorizationError: if user unauthorized.
        """
        try:
            ride = self.db_session.query(Ride).filter(Ride.id == ride_id).one_or_none()
            if not ride:
                logger.error(f"Ride not found for payment creation: ride_id={ride_id}")
                raise PaymentProcessingError("Ride not found.")

            self._authorize_user_for_payment(user, ride)

            validated_amount = self._validate_payment_input(amount, currency, payment_method, transaction_id)

            # Encrypt sensitive payment details before storing
            encrypted_payment_details = self._encrypt_payment_data(payment_details)

            # Create Payment ORM instance with PENDING status
            payment = Payment.create(
                user_id=user.id,
                ride_id=ride.id,
                amount=validated_amount,
                currency=currency,
                payment_method=PaymentMethod(payment_method),
                status=PaymentStatus.PENDING,
                transaction_id=transaction_id,
                **encrypted_payment_details,
            )
            self.db_session.add(payment)
            self.db_session.flush()  # Flush to assign payment.id

            # Process payment through the appropriate payment gateway client
            gateway_client = self.payment_gateway_clients.get(payment_method)
            if not gateway_client:
                logger.error(f"No payment gateway client configured for method: {payment_method}")
                raise PaymentProcessingError(f"Payment method '{payment_method}' not supported.")

            gateway_response = gateway_client.process_payment(
                amount=validated_amount,
                currency=currency,
                payment_details=payment_details,
                transaction_id=transaction_id,
            )

            if not gateway_response.get("success"):
                payment.status = PaymentStatus.FAILED
                payment.failure_reason = gateway_response.get("error_message", "Unknown error")
                self.db_session.commit()
                logger.warning(
                    f"Payment processing failed for payment_id={payment.id}: {payment.failure_reason}"
                )
                raise PaymentProcessingError(payment.failure_reason)

            # Update payment record with success info
            payment.status = PaymentStatus.COMPLETED
            payment.transaction_token = encrypt_sensitive_data(
                gateway_response.get("transaction_token", "")
            )
            payment.completed_at = datetime.utcnow()

            # Update ride payment status if applicable
            try:
                self.ride_service.update_ride_payment_status(ride, PaymentStatus.COMPLETED)
            except RideStatusTransitionError as e:
                logger.error(f"Failed to update ride payment status for ride_id={ride.id}: {e}")

            self.db_session.commit()
            logger.info(f"Payment completed successfully: payment_id={payment.id}")
            return payment

        except (SQLAlchemyError, PaymentProcessingError, PaymentAuthorizationError) as e:
            self.db_session.rollback()
            logger.error(f"Payment creation failed: {e}")
            raise

    def get_payment_status(self, user: User, payment_id: int) -> PaymentStatus:
        """
        Retrieve the status of a payment transaction.

        :param user: User requesting the status.
        :param payment_id: Payment transaction ID.
        :return: PaymentStatus enum value.
        :raises PaymentAuthorizationError: if user unauthorized.
        :raises PaymentProcessingError: if payment not found.
        """
        try:
            payment = self.db_session.query(Payment).filter(Payment.id == payment_id).one_or_none()
            if not payment:
                logger.error(f"Payment not found: payment_id={payment_id}")
                raise PaymentProcessingError("Payment not found.")

            ride = payment.ride
            self._authorize_user_for_payment(user, ride)

            return payment.status

        except (SQLAlchemyError, PaymentAuthorizationError) as e:
            logger.error(f"Failed to retrieve payment status for payment_id={payment_id}: {e}")
            raise

    def generate_payment_receipt(self, user: User, payment_id: int) -> Dict[str, Any]:
        """
        Generate a receipt for a completed payment.

        :param user: User requesting the receipt.
        :param payment_id: Payment transaction ID.
        :return: Dict containing receipt details.
        :raises PaymentAuthorizationError: if user unauthorized.
        :raises PaymentProcessingError: if payment not found or incomplete.
        """
        try:
            payment = self.db_session.query(Payment).filter(Payment.id == payment_id).one_or_none()
            if not payment:
                logger.error(f"Payment not found for receipt generation: payment_id={payment_id}")
                raise PaymentProcessingError("Payment not found.")

            ride = payment.ride
            self._authorize_user_for_payment(user, ride)

            if payment.status != PaymentStatus.COMPLETED:
                logger.warning(f"Attempt to generate receipt for incomplete payment: payment_id={payment_id}")
                raise PaymentProcessingError("Payment is not completed; receipt unavailable.")

            decrypted_data = self._decrypt_payment_data(payment)

            receipt = {
                "payment_id": payment.id,
                "user_id": payment.user_id,
                "ride_id": payment.ride_id,
                "amount": str(payment.amount),
                "currency": payment.currency,
                "payment_method": payment.payment_method.value,
                "transaction_id": payment.transaction_id,
                "transaction_token": decrypted_data.get("transaction_token"),
                "status": payment.status.value,
                "completed_at": payment.completed_at.isoformat() if payment.completed_at else None,
                "receipt_generated_at": datetime.utcnow().isoformat(),
            }
            return receipt

        except (SQLAlchemyError, PaymentAuthorizationError, PaymentProcessingError) as e:
            logger.error(f"Failed to generate payment receipt for payment_id={payment_id}: {e}")
            raise

    def refund_payment(
        self,
        user: User,
        payment_id: int,
        amount: Optional[Union[Decimal, float, str]] = None,
        reason: Optional[str] = None,
    ) -> Payment:
        """
        Initiate a refund for a completed payment.

        :param user: User requesting the refund.
        :param payment_id: Payment transaction ID.
        :param amount: Optional refund amount; defaults to full payment amount.
        :param reason: Optional reason for refund.
        :return: Updated Payment ORM instance representing the refund transaction.
        :raises PaymentAuthorizationError: if user unauthorized.
        :raises PaymentProcessingError: if refund fails or invalid.
        """
        try:
            payment = self.db_session.query(Payment).filter(Payment.id == payment_id).one_or_none()
            if not payment:
                logger.error(f"Payment not found for refund: payment_id={payment_id}")
                raise PaymentProcessingError("Payment not found.")

            ride = payment.ride
            self._authorize_user_for_payment(user, ride)

            if payment.status != PaymentStatus.COMPLETED:
                logger.warning(f"Refund requested for non-completed payment: payment_id={payment_id}")
                raise PaymentProcessingError("Only completed payments can be refunded.")

            refund_amount = (
                self._validate_payment_input(amount, payment.currency, payment.payment_method.value)
                if amount is not None
                else payment.amount
            )

            if refund_amount > payment.amount:
                logger.error(
                    f"Refund amount {refund_amount} exceeds original payment amount {payment.amount}"
                )
                raise PaymentProcessingError("Refund amount cannot exceed original payment amount.")

            # Process refund via payment gateway
            gateway_client = self.payment_gateway_clients.get(payment.payment_method.value)
            if not gateway_client:
                logger.error(f"No payment gateway client configured for method: {payment.payment_method}")
                raise PaymentProcessingError(f"Payment method '{payment.payment_method}' not supported.")

            refund_response = gateway_client.process_refund(
                transaction_token=decrypt_sensitive_data(payment.transaction_token),
                amount=refund_amount,
                currency=payment.currency,
                reason=reason,
            )

            if not refund_response.get("success"):
                logger.warning(
                    f"Refund processing failed for payment_id={payment.id}: {refund_response.get('error_message')}"
                )
                raise PaymentProcessingError(refund_response.get("error_message", "Refund failed."))

            # Record refund as a new Payment with REFUNDED status linked to original payment
            refund_payment = Payment.create(
                user_id=user.id,
                ride_id=ride.id,
                amount=-refund_amount,
                currency=payment.currency,
                payment_method=payment.payment_method,
                status=PaymentStatus.REFUNDED,
                transaction_id=refund_response.get("refund_transaction_id"),
                original_payment_id=payment.id,
                completed_at=datetime.utcnow(),
                failure_reason=None,
            )
            self.db_session.add(refund_payment)

            # Update original payment status if full refund
            if refund_amount == payment.amount:
                payment.status = PaymentStatus.REFUNDED

            self.db_session.commit()
            logger.info(f"Refund processed successfully: refund_payment_id={refund_payment.id}")
            return refund_payment

        except (SQLAlchemyError, PaymentProcessingError, PaymentAuthorizationError) as e:
            self.db_session.rollback()
            logger.error(f"Refund failed for payment_id={payment_id}: {e}")
            raise

    def list_payments_for_user(
        self,
        user: User,
        page: int = 1,
        per_page: int = 20,
    ) -> Dict[str, Any]:
        """
        List payments made by a user with pagination.

        :param user: User whose payments to list.
        :param page: Page number (1-based).
        :param per_page: Number of payments per page.
        :return: Dict with payments list and pagination metadata.
        """
        try:
            query = self.db_session.query(Payment).filter(Payment.user_id == user.id).order_by(
                Payment.created_at.desc()
            )
            total = query.count()
            payments = query.offset((page - 1) * per_page).limit(per_page).all()

            payments_data = []
            for payment in payments:
                payments_data.append(
                    {
                        "payment_id": payment.id,
                        "ride_id": payment.ride_id,
                        "amount": str(payment.amount),
                        "currency": payment.currency,
                        "payment_method": payment.payment_method.value,
                        "status": payment.status.value,
                        "created_at": payment.created_at.isoformat(),
                        "completed_at": payment.completed_at.isoformat() if payment.completed_at else None,
                    }
                )

            return {
                "payments": payments_data,
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "pages": (total + per_page - 1) // per_page,
                },
            }
        except SQLAlchemyError as e:
            logger.error(f"Failed to list payments for user_id={user.id}: {e}")
            raise PaymentProcessingError("Failed to retrieve payments.")

    def retry_payment(
        self,
        user: User,
        payment_id: int,
        payment_details: Optional[Dict[str, Any]] = None,
    ) -> Payment:
        """
        Retry a failed payment transaction.

        :param user: User requesting retry.
        :param payment_id: Payment transaction ID to retry.
        :param payment_details: Optional updated payment details for retry.
        :return: Updated Payment ORM instance.
        :raises PaymentAuthorizationError: if user unauthorized.
        :raises PaymentProcessingError: if retry fails or invalid.
        """
        try:
            payment = self.db_session.query(Payment).filter(Payment.id == payment_id).one_or_none()
            if not payment:
                logger.error(f"Payment not found for retry: payment_id={payment_id}")
                raise PaymentProcessingError("Payment not found.")

            ride = payment.ride
            self._authorize_user_for_payment(user, ride)

            if payment.status != PaymentStatus.FAILED:
                logger.warning(f"Retry requested for non-failed payment: payment_id={payment_id}")
                raise PaymentProcessingError("Only failed payments can be retried.")

            # Use existing payment details if none provided
            retry_payment_details = payment_details or self._decrypt_payment_data(payment)

            # Process payment through the appropriate payment gateway client
            gateway_client = self.payment_gateway_clients.get(payment.payment_method.value)
            if not gateway_client:
                logger.error(f"No payment gateway client configured for method: {payment.payment_method}")
                raise PaymentProcessingError(f"Payment method '{payment.payment_method}' not supported.")

            gateway_response = gateway_client.process_payment(
                amount=payment.amount,
                currency=payment.currency,
                payment_details=retry_payment_details,
                transaction_id=payment.transaction_id,
            )

            if not gateway_response.get("success"):
                payment.failure_reason = gateway_response.get("error_message", "Unknown error")
                self.db_session.commit()
                logger.warning(
                    f"Payment retry failed for payment_id={payment.id}: {payment.failure_reason}"
                )
                raise PaymentProcessingError(payment.failure_reason)

            # Update payment record with success info
            payment.status = PaymentStatus.COMPLETED
            payment.transaction_token = encrypt_sensitive_data(
                gateway_response.get("transaction_token", "")
            )
            payment.completed_at = datetime.utcnow()
            payment.failure_reason = None

            # Update ride payment status if applicable
            try:
                self.ride_service.update_ride_payment_status(ride, PaymentStatus.COMPLETED)
            except RideStatusTransitionError as e:
                logger.error(f"Failed to update ride payment status for ride_id={ride.id}: {e}")

            self.db_session.commit()
            logger.info(f"Payment retry completed successfully: payment_id={payment.id}")
            return payment

        except (SQLAlchemyError, PaymentProcessingError, PaymentAuthorizationError) as e:
            self.db_session.rollback()
            logger.error(f"Payment retry failed: {e}")
            raise