import logging
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, Optional, Union

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import db, app
from models.user import User
from utils.encryption import encrypt_data, decrypt_data, sanitize_input_for_encryption
from utils.validation import (
    validate_consent_input,
    validate_user_id,
    validate_data_subject_request_type,
)
from utils.gps import sanitize_location_data

logger = logging.getLogger(__name__)
_lock = threading.Lock()

# Consent status constants
CONSENT_GIVEN = "given"
CONSENT_WITHDRAWN = "withdrawn"
CONSENT_PENDING = "pending"

# Data subject request types
DSR_ACCESS = "access"
DSR_DELETION = "deletion"
DSR_PORTABILITY = "portability"

# Consent record model (simplified for demonstration)
class ConsentRecord(db.Model):
    __tablename__ = "consent_records"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(db.String(36), db.ForeignKey("users.user_id"), nullable=False, index=True)
    consent_type = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(32), nullable=False)
    timestamp = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    encrypted_data = db.Column(db.LargeBinary, nullable=True)

    def __repr__(self):
        return f"<ConsentRecord user_id={self.user_id} consent_type={self.consent_type} status={self.status}>"


def record_user_consent(
    user_id: str,
    consent_type: str,
    consent_status: str,
    additional_data: Optional[Dict[str, Any]] = None,
    session: Optional[Session] = None,
) -> ConsentRecord:
    """
    Records or updates a user's consent status for a specific consent type.

    Args:
        user_id (str): UUID of the user.
        consent_type (str): Type of consent (e.g., 'email_marketing', 'location_tracking').
        consent_status (str): Status of consent ('given', 'withdrawn', 'pending').
        additional_data (Optional[Dict[str, Any]]): Optional additional data to encrypt and store.
        session (Optional[Session]): SQLAlchemy session to use; if None, uses default session.

    Returns:
        ConsentRecord: The created or updated consent record.

    Raises:
        ValueError: If inputs are invalid.
        SQLAlchemyError: If database operation fails.
    """
    validate_user_id(user_id)
    validate_consent_input(consent_type, consent_status)

    sanitized_data = None
    if additional_data:
        try:
            sanitized_data = sanitize_input_for_encryption(additional_data)
            encrypted_blob = encrypt_data(sanitized_data)
        except Exception as e:
            logger.error(f"Failed to encrypt consent additional data: {e}")
            raise ValueError("Invalid additional data for encryption.")
    else:
        encrypted_blob = None

    session = session or db.session

    with _lock:
        try:
            consent_record = (
                session.query(ConsentRecord)
                .filter_by(user_id=user_id, consent_type=consent_type)
                .one_or_none()
            )
            if consent_record:
                consent_record.status = consent_status
                consent_record.timestamp = datetime.utcnow()
                consent_record.encrypted_data = encrypted_blob
            else:
                consent_record = ConsentRecord(
                    user_id=user_id,
                    consent_type=consent_type,
                    status=consent_status,
                    timestamp=datetime.utcnow(),
                    encrypted_data=encrypted_blob,
                )
                session.add(consent_record)
            session.commit()
            logger.info(f"Consent record updated: {consent_record}")
            return consent_record
        except SQLAlchemyError as e:
            session.rollback()
            logger.error(f"Database error while recording consent: {e}")
            raise


def check_user_consent(user_id: str, consent_type: str, session: Optional[Session] = None) -> str:
    """
    Checks the current consent status for a user and consent type.

    Args:
        user_id (str): UUID of the user.
        consent_type (str): Type of consent to check.
        session (Optional[Session]): SQLAlchemy session to use; if None, uses default session.

    Returns:
        str: Consent status ('given', 'withdrawn', 'pending') or 'pending' if no record found.

    Raises:
        ValueError: If inputs are invalid.
        SQLAlchemyError: If database operation fails.
    """
    validate_user_id(user_id)
    if not isinstance(consent_type, str) or not consent_type.strip():
        raise ValueError("Invalid consent_type provided.")

    session = session or db.session

    try:
        consent_record = (
            session.query(ConsentRecord)
            .filter_by(user_id=user_id, consent_type=consent_type)
            .one_or_none()
        )
        if consent_record:
            logger.debug(f"Consent status for user {user_id} and type {consent_type}: {consent_record.status}")
            return consent_record.status
        else:
            logger.debug(f"No consent record found for user {user_id} and type {consent_type}, defaulting to pending")
            return CONSENT_PENDING
    except SQLAlchemyError as e:
        logger.error(f"Database error while checking consent: {e}")
        raise


def handle_data_subject_request(
    user_id: str,
    request_type: str,
    session: Optional[Session] = None,
) -> Dict[str, Union[str, Any]]:
    """
    Handles a data subject request (DSR) such as data access, deletion, or portability.

    Args:
        user_id (str): UUID of the user making the request.
        request_type (str): Type of request ('access', 'deletion', 'portability').
        session (Optional[Session]): SQLAlchemy session to use; if None, uses default session.

    Returns:
        Dict[str, Union[str, Any]]: Result of the request processing, including status and data if applicable.

    Raises:
        ValueError: If inputs are invalid or request type unsupported.
        SQLAlchemyError: If database operation fails.
    """
    validate_user_id(user_id)
    validate_data_subject_request_type(request_type)

    session = session or db.session

    try:
        user = session.query(User).filter_by(user_id=user_id).one_or_none()
        if not user:
            logger.warning(f"Data subject request for non-existent user: {user_id}")
            return {"status": "error", "message": "User not found."}

        if request_type == DSR_ACCESS:
            # Provide encrypted personal data for user
            personal_data = {
                "user_id": user.user_id,
                "email": user.email,
                "phone_number": user.phone_number,
                "profile_preferences": user.preferences,
                "created_at": user.created_at.isoformat() if user.created_at else None,
            }
            # Sanitize and encrypt personal data before returning
            sanitized = sanitize_input_for_encryption(personal_data)
            encrypted_personal_data = encrypt_data(sanitized)
            logger.info(f"Processed data access request for user {user_id}")
            return {"status": "success", "data": encrypted_personal_data}

        elif request_type == DSR_DELETION:
            # Anonymize or delete user data according to policy
            # Here we anonymize sensitive fields and mark user as deleted
            user.email = None
            user.phone_number = None
            user.preferences = None
            user.is_active = False
            user.deleted_at = datetime.utcnow()
            session.commit()
            logger.info(f"Processed data deletion request for user {user_id}")
            return {"status": "success", "message": "User data anonymized and account deactivated."}

        elif request_type == DSR_PORTABILITY:
            # Provide data in a portable format (e.g., JSON)
            portable_data = {
                "user_id": user.user_id,
                "email": user.email,
                "phone_number": user.phone_number,
                "preferences": user.preferences,
                "rides": [ride.to_dict() for ride in user.rides],  # Assuming User has rides relationship
                "ratings": [rating.to_dict() for rating in user.ratings],  # Assuming User has ratings relationship
            }
            logger.info(f"Processed data portability request for user {user_id}")
            return {"status": "success", "data": portable_data}

        else:
            logger.error(f"Unsupported data subject request type: {request_type}")
            raise ValueError(f"Unsupported data subject request type: {request_type}")

    except SQLAlchemyError as e:
        session.rollback()
        logger.error(f"Database error handling data subject request: {e}")
        raise


def enforce_gdpr_on_data_access(func):
    """
    Decorator to enforce GDPR compliance on data access methods.
    Checks user consent before allowing access to personal data.

    Usage:
        @enforce_gdpr_on_data_access
        def get_user_profile(user_id: str, ...):
            ...

    Raises:
        PermissionError: If user consent is not given for required data processing.
    """
    def wrapper(user_id: str, *args, **kwargs):
        required_consent = kwargs.pop("required_consent", None)
        if required_consent:
            consent_status = check_user_consent(user_id, required_consent)
            if consent_status != CONSENT_GIVEN:
                logger.warning(f"Access denied due to missing consent: user={user_id}, consent={required_consent}")
                raise PermissionError(f"User consent '{required_consent}' not given.")
        return func(user_id, *args, **kwargs)
    return wrapper


def anonymize_location_data(location_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Anonymizes GPS location data to comply with GDPR location privacy requirements.

    Args:
        location_data (Dict[str, Any]): Dictionary containing latitude and longitude.

    Returns:
        Dict[str, Any]: Anonymized location data with reduced precision.

    Raises:
        ValueError: If location data is invalid.
    """
    sanitized = sanitize_location_data(location_data)
    # Reduce precision to 2 decimal places (~1km accuracy)
    try:
        lat = round(float(sanitized.get("latitude")), 2)
        lon = round(float(sanitized.get("longitude")), 2)
        anonymized = {"latitude": lat, "longitude": lon}
        logger.debug(f"Anonymized location data from {location_data} to {anonymized}")
        return anonymized
    except (TypeError, ValueError) as e:
        logger.error(f"Invalid location data for anonymization: {location_data} - {e}")
        raise ValueError("Invalid location data for anonymization.")


def audit_log_consent_change(
    user_id: str,
    consent_type: str,
    old_status: Optional[str],
    new_status: str,
    timestamp: Optional[datetime] = None,
) -> None:
    """
    Logs consent changes for audit and accountability.

    Args:
        user_id (str): UUID of the user.
        consent_type (str): Type of consent changed.
        old_status (Optional[str]): Previous consent status.
        new_status (str): New consent status.
        timestamp (Optional[datetime]): Timestamp of change; defaults to now.

    Returns:
        None
    """
    timestamp = timestamp or datetime.utcnow()
    logger.info(
        f"Consent change audit - user_id: {user_id}, consent_type: {consent_type}, "
        f"old_status: {old_status}, new_status: {new_status}, timestamp: {timestamp.isoformat()}"
    )


def synchronize_consent_with_user_update(user_id: str, session: Optional[Session] = None) -> None:
    """
    Synchronizes consent records when user personal data changes to avoid compliance gaps.

    Args:
        user_id (str): UUID of the user whose data changed.
        session (Optional[Session]): SQLAlchemy session to use; if None, uses default session.

    Returns:
        None

    Raises:
        SQLAlchemyError: If database operation fails.
    """
    session = session or db.session
    try:
        # Example logic: if user updates email or phone, reset related consents to pending
        user = session.query(User).filter_by(user_id=user_id).one_or_none()
        if not user:
            logger.warning(f"Attempted to synchronize consent for non-existent user: {user_id}")
            return

        consent_records = session.query(ConsentRecord).filter_by(user_id=user_id).all()
        for consent in consent_records:
            if consent.status == CONSENT_GIVEN:
                old_status = consent.status
                consent.status = CONSENT_PENDING
                consent.timestamp = datetime.utcnow()
                audit_log_consent_change(user_id, consent.consent_type, old_status, CONSENT_PENDING)
        session.commit()
        logger.info(f"Synchronized consent records for user {user_id} after personal data update.")
    except SQLAlchemyError as e:
        session.rollback()
        logger.error(f"Database error during consent synchronization: {e}")
        raise