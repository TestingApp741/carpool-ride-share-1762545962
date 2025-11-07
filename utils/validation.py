import re
import logging
from typing import Optional, Tuple, Any, Dict
from datetime import datetime, date, time
from urllib.parse import urlparse

from models.user import User
from models.ride import RideStatus
from models.payment import PaymentStatus
from models.rating import Rating
from utils.encryption import sanitize_input_for_encryption

logger = logging.getLogger(__name__)

# Regex patterns for validation
EMAIL_REGEX = re.compile(r"^[\w\.-]+@[\w\.-]+\.\w{2,}$")
PHONE_REGEX = re.compile(r"^\+?[1-9]\d{1,14}$")  # E.164 format
NAME_REGEX = re.compile(r"^[A-Za-z ,.'-]{1,50}$")
UUID_REGEX = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$")
LOCATION_NAME_REGEX = re.compile(r"^[\w\s\.,'-]{1,100}$")
RIDE_STATUS_VALUES = {status.value for status in RideStatus}
PAYMENT_STATUS_VALUES = {status.value for status in PaymentStatus}


def validate_email(email: str) -> bool:
    if not email or not isinstance(email, str):
        logger.debug("Email validation failed: input is empty or not a string")
        return False
    email = email.strip()
    if EMAIL_REGEX.match(email):
        return True
    logger.debug(f"Email validation failed: '{email}' does not match pattern")
    return False


def validate_phone_number(phone: str) -> bool:
    if not phone or not isinstance(phone, str):
        logger.debug("Phone number validation failed: input is empty or not a string")
        return False
    phone = phone.strip()
    if PHONE_REGEX.match(phone):
        return True
    logger.debug(f"Phone number validation failed: '{phone}' does not match E.164 format")
    return False


def validate_name(name: str) -> bool:
    if not name or not isinstance(name, str):
        logger.debug("Name validation failed: input is empty or not a string")
        return False
    name = name.strip()
    if NAME_REGEX.match(name):
        return True
    logger.debug(f"Name validation failed: '{name}' contains invalid characters or length")
    return False


def validate_uuid(uuid_str: str) -> bool:
    if not uuid_str or not isinstance(uuid_str, str):
        logger.debug("UUID validation failed: input is empty or not a string")
        return False
    uuid_str = uuid_str.strip()
    if UUID_REGEX.match(uuid_str):
        return True
    logger.debug(f"UUID validation failed: '{uuid_str}' does not match UUID pattern")
    return False


def validate_location_name(location: str) -> bool:
    if not location or not isinstance(location, str):
        logger.debug("Location name validation failed: input is empty or not a string")
        return False
    location = location.strip()
    if LOCATION_NAME_REGEX.match(location):
        return True
    logger.debug(f"Location name validation failed: '{location}' contains invalid characters or length")
    return False


def validate_latitude(latitude: Any) -> bool:
    try:
        lat = float(latitude)
        if -90.0 <= lat <= 90.0:
            return True
        logger.debug(f"Latitude validation failed: {lat} out of range (-90 to 90)")
        return False
    except (TypeError, ValueError):
        logger.debug(f"Latitude validation failed: {latitude} is not a valid float")
        return False


def validate_longitude(longitude: Any) -> bool:
    try:
        lon = float(longitude)
        if -180.0 <= lon <= 180.0:
            return True
        logger.debug(f"Longitude validation failed: {lon} out of range (-180 to 180)")
        return False
    except (TypeError, ValueError):
        logger.debug(f"Longitude validation failed: {longitude} is not a valid float")
        return False


def validate_ride_status(status: str) -> bool:
    if not status or not isinstance(status, str):
        logger.debug("Ride status validation failed: input is empty or not a string")
        return False
    status = status.strip().upper()
    if status in RIDE_STATUS_VALUES:
        return True
    logger.debug(f"Ride status validation failed: '{status}' is not a valid RideStatus")
    return False


def validate_payment_status(status: str) -> bool:
    if not status or not isinstance(status, str):
        logger.debug("Payment status validation failed: input is empty or not a string")
        return False
    status = status.strip().upper()
    if status in PAYMENT_STATUS_VALUES:
        return True
    logger.debug(f"Payment status validation failed: '{status}' is not a valid PaymentStatus")
    return False


def validate_rating_score(score: Any) -> bool:
    try:
        val = int(score)
        if 1 <= val <= 5:
            return True
        logger.debug(f"Rating score validation failed: {val} not in range 1-5")
        return False
    except (TypeError, ValueError):
        logger.debug(f"Rating score validation failed: {score} is not an integer")
        return False


def validate_review_text(text: Optional[str]) -> bool:
    if text is None:
        return True  # Optional field
    if not isinstance(text, str):
        logger.debug("Review text validation failed: input is not a string")
        return False
    text = text.strip()
    if len(text) <= 500:
        return True
    logger.debug(f"Review text validation failed: length {len(text)} exceeds 500 characters")
    return False


def validate_date(date_str: str) -> Optional[date]:
    if not date_str or not isinstance(date_str, str):
        logger.debug("Date validation failed: input is empty or not a string")
        return None
    try:
        parsed_date = datetime.strptime(date_str.strip(), "%Y-%m-%d").date()
        return parsed_date
    except ValueError:
        logger.debug(f"Date validation failed: '{date_str}' does not match format YYYY-MM-DD")
        return None


def validate_time(time_str: str) -> Optional[time]:
    if not time_str or not isinstance(time_str, str):
        logger.debug("Time validation failed: input is empty or not a string")
        return None
    try:
        parsed_time = datetime.strptime(time_str.strip(), "%H:%M:%S").time()
        return parsed_time
    except ValueError:
        logger.debug(f"Time validation failed: '{time_str}' does not match format HH:MM:SS")
        return None


def validate_url(url: str) -> bool:
    if not url or not isinstance(url, str):
        logger.debug("URL validation failed: input is empty or not a string")
        return False
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return True
    logger.debug(f"URL validation failed: '{url}' is not a valid HTTP/HTTPS URL")
    return False


def sanitize_string(input_str: str) -> str:
    """
    Sanitize input string by stripping whitespace and escaping potentially dangerous characters.
    This function is a wrapper to sanitize inputs before encryption or database insertion.
    """
    if not isinstance(input_str, str):
        logger.debug("Sanitize string failed: input is not a string")
        return ""
    sanitized = input_str.strip()
    sanitized = sanitize_input_for_encryption(sanitized)
    return sanitized


def validate_user_registration_data(data: Dict[str, Any]) -> Tuple[bool, Dict[str, str]]:
    """
    Validate user registration input data.
    Returns a tuple of (is_valid, errors_dict).
    """
    errors = {}

    email = data.get("email")
    if not validate_email(email):
        errors["email"] = "Invalid email format."

    phone = data.get("phone_number")
    if phone is not None and not validate_phone_number(phone):
        errors["phone_number"] = "Invalid phone number format."

    first_name = data.get("first_name")
    if not validate_name(first_name):
        errors["first_name"] = "Invalid first name."

    last_name = data.get("last_name")
    if not validate_name(last_name):
        errors["last_name"] = "Invalid last name."

    password = data.get("password")
    if not password or not isinstance(password, str) or len(password) < 8:
        errors["password"] = "Password must be at least 8 characters long."

    return (len(errors) == 0, errors)


def validate_ride_creation_data(data: Dict[str, Any]) -> Tuple[bool, Dict[str, str]]:
    """
    Validate ride creation input data.
    Returns a tuple of (is_valid, errors_dict).
    """
    errors = {}

    origin = data.get("origin")
    if not validate_location_name(origin):
        errors["origin"] = "Invalid origin location."

    destination = data.get("destination")
    if not validate_location_name(destination):
        errors["destination"] = "Invalid destination location."

    origin_lat = data.get("origin_latitude")
    if not validate_latitude(origin_lat):
        errors["origin_latitude"] = "Invalid origin latitude."

    origin_lon = data.get("origin_longitude")
    if not validate_longitude(origin_lon):
        errors["origin_longitude"] = "Invalid origin longitude."

    dest_lat = data.get("destination_latitude")
    if not validate_latitude(dest_lat):
        errors["destination_latitude"] = "Invalid destination latitude."

    dest_lon = data.get("destination_longitude")
    if not validate_longitude(dest_lon):
        errors["destination_longitude"] = "Invalid destination longitude."

    departure_date_str = data.get("departure_date")
    departure_date = validate_date(departure_date_str)
    if departure_date is None:
        errors["departure_date"] = "Invalid departure date format. Expected YYYY-MM-DD."

    departure_time_str = data.get("departure_time")
    departure_time = validate_time(departure_time_str)
    if departure_time is None:
        errors["departure_time"] = "Invalid departure time format. Expected HH:MM:SS."

    seats_available = data.get("seats_available")
    try:
        seats = int(seats_available)
        if seats < 1 or seats > 10:
            errors["seats_available"] = "Seats available must be between 1 and 10."
    except (TypeError, ValueError):
        errors["seats_available"] = "Seats available must be an integer."

    status = data.get("status")
    if status is not None and not validate_ride_status(status):
        errors["status"] = "Invalid ride status."

    return (len(errors) == 0, errors)


def validate_payment_data(data: Dict[str, Any]) -> Tuple[bool, Dict[str, str]]:
    """
    Validate payment input data.
    Returns a tuple of (is_valid, errors_dict).
    """
    errors = {}

    amount = data.get("amount")
    try:
        amt = float(amount)
        if amt <= 0:
            errors["amount"] = "Payment amount must be positive."
    except (TypeError, ValueError):
        errors["amount"] = "Payment amount must be a number."

    currency = data.get("currency")
    if not currency or not isinstance(currency, str) or len(currency) != 3:
        errors["currency"] = "Currency must be a 3-letter ISO code."

    payment_method = data.get("payment_method")
    if not payment_method or not isinstance(payment_method, str):
        errors["payment_method"] = "Payment method is required."

    status = data.get("status")
    if status is not None and not validate_payment_status(status):
        errors["status"] = "Invalid payment status."

    transaction_id = data.get("transaction_id")
    if transaction_id is not None and not isinstance(transaction_id, str):
        errors["transaction_id"] = "Transaction ID must be a string."

    return (len(errors) == 0, errors)


def validate_rating_data(data: Dict[str, Any]) -> Tuple[bool, Dict[str, str]]:
    """
    Validate rating and review input data.
    Returns a tuple of (is_valid, errors_dict).
    """
    errors = {}

    rating_score = data.get("rating_score")
    if not validate_rating_score(rating_score):
        errors["rating_score"] = "Rating score must be an integer between 1 and 5."

    review_text = data.get("review_text")
    if not validate_review_text(review_text):
        errors["review_text"] = "Review text must be at most 500 characters."

    ride_id = data.get("ride_id")
    if not validate_uuid(ride_id):
        errors["ride_id"] = "Invalid ride ID."

    user_id = data.get("user_id")
    if not validate_uuid(user_id):
        errors["user_id"] = "Invalid user ID."

    return (len(errors) == 0, errors)


def validate_user_profile_update(data: Dict[str, Any]) -> Tuple[bool, Dict[str, str]]:
    """
    Validate user profile update input data.
    Returns a tuple of (is_valid, errors_dict).
    """
    errors = {}

    if "email" in data and not validate_email(data["email"]):
        errors["email"] = "Invalid email format."

    if "phone_number" in data and not validate_phone_number(data["phone_number"]):
        errors["phone_number"] = "Invalid phone number format."

    if "first_name" in data and not validate_name(data["first_name"]):
        errors["first_name"] = "Invalid first name."

    if "last_name" in data and not validate_name(data["last_name"]):
        errors["last_name"] = "Invalid last name."

    # Preferences validation (smoking, music, pet_friendly) as booleans
    for pref in ("smoking", "music", "pet_friendly"):
        if pref in data and not isinstance(data[pref], bool):
            errors[pref] = f"{pref} preference must be a boolean."

    return (len(errors) == 0, errors)


def validate_chat_message_content(content: str) -> bool:
    """
    Validate chat message content.
    """
    if not content or not isinstance(content, str):
        logger.debug("Chat message content validation failed: input is empty or not a string")
        return False
    content = content.strip()
    if 1 <= len(content) <= 1000:
        return True
    logger.debug(f"Chat message content validation failed: length {len(content)} out of bounds (1-1000)")
    return False


def validate_pagination_params(page: Any, per_page: Any) -> Tuple[int, int]:
    """
    Validate and sanitize pagination parameters.
    Returns a tuple of (page, per_page) with sensible defaults.
    """
    try:
        page_int = int(page)
        if page_int < 1:
            page_int = 1
    except (TypeError, ValueError):
        page_int = 1

    try:
        per_page_int = int(per_page)
        if per_page_int < 1 or per_page_int > 100:
            per_page_int = 20
    except (TypeError, ValueError):
        per_page_int = 20

    return page_int, per_page_int


def validate_sorting_params(sort_by: Optional[str], allowed_fields: Tuple[str, ...]) -> Optional[str]:
    """
    Validate sorting parameter against allowed fields.
    Returns the sanitized sort field or None if invalid.
    """
    if not sort_by or not isinstance(sort_by, str):
        return None
    sort_by = sort_by.strip().lower()
    if sort_by in allowed_fields:
        return sort_by
    logger.debug(f"Sorting parameter '{sort_by}' is not in allowed fields {allowed_fields}")
    return None


def validate_filter_params(filters: Dict[str, Any], allowed_filters: Tuple[str, ...]) -> Dict[str, Any]:
    """
    Validate filter parameters keys against allowed filters.
    Returns a sanitized dictionary with only allowed filters.
    """
    if not isinstance(filters, dict):
        return {}
    sanitized = {}
    for key, value in filters.items():
        if key in allowed_filters:
            sanitized[key] = value
        else:
            logger.debug(f"Filter parameter '{key}' is not allowed and will be ignored")
    return sanitized