from flask import Blueprint, request, jsonify, current_app
from werkzeug.exceptions import BadRequest, NotFound, Unauthorized, Conflict
from backend.services.ride_service import RideService, RideNotFoundError, RideStatusTransitionError, RideValidationError
from backend.services.notification_service import NotificationService
from models.ride import RideStatus
from utils.validation import (
    validate_coordinates,
    validate_datetime_string,
    validate_positive_int,
    validate_string_length,
    validate_enum_value,
)
from utils.encryption import sanitize_input_for_encryption
from backend.services.auth_service import AuthService, AuthorizationError

ride_routes = Blueprint('ride_routes', __name__)
ride_service = RideService()
notification_service = NotificationService()
auth_service = AuthService()


def authenticate_request():
    auth_header = request.headers.get('Authorization')
    if not auth_header or not auth_header.startswith('Bearer '):
        raise Unauthorized("Missing or invalid authorization header")
    token = auth_header.split(' ', 1)[1]
    user = auth_service.validate_token(token)
    if not user:
        raise Unauthorized("Invalid or expired token")
    return user


@ride_routes.route('/rides', methods=['POST'])
def create_ride():
    """
    Endpoint to create a new ride offer.
    Expects JSON payload with origin, destination, departure_time, seats_available, preferences, etc.
    """
    user = authenticate_request()
    data = request.get_json()
    if not data:
        raise BadRequest("Missing JSON payload")

    try:
        origin = data.get('origin')
        destination = data.get('destination')
        departure_time = data.get('departure_time')
        seats_available = data.get('seats_available')
        preferences = data.get('preferences', {})

        # Validate coordinates
        validate_coordinates(origin, field_name='origin')
        validate_coordinates(destination, field_name='destination')

        # Validate departure_time format (ISO 8601)
        validate_datetime_string(departure_time, field_name='departure_time')

        # Validate seats_available
        seats_available = validate_positive_int(seats_available, field_name='seats_available')

        # Validate preferences keys and values if present
        if not isinstance(preferences, dict):
            raise RideValidationError("Preferences must be a dictionary")

        # Sanitize inputs for encryption/storage
        sanitized_origin = sanitize_input_for_encryption(origin)
        sanitized_destination = sanitize_input_for_encryption(destination)
        sanitized_preferences = {k: sanitize_input_for_encryption(v) for k, v in preferences.items()}

        ride = ride_service.create_ride(
            driver=user,
            origin=sanitized_origin,
            destination=sanitized_destination,
            departure_time=departure_time,
            seats_available=seats_available,
            preferences=sanitized_preferences,
        )
        notification_service.notify_ride_created(ride)
        return jsonify({"ride": ride.to_dict()}), 201

    except (RideValidationError, ValueError) as e:
        current_app.logger.warning(f"Ride creation validation error: {e}")
        raise BadRequest(str(e))
    except AuthorizationError as e:
        current_app.logger.warning(f"Authorization error during ride creation: {e}")
        raise Unauthorized(str(e))
    except Exception as e:
        current_app.logger.error(f"Unexpected error during ride creation: {e}", exc_info=True)
        raise BadRequest("Failed to create ride due to server error")


@ride_routes.route('/rides/search', methods=['GET'])
def search_rides():
    """
    Endpoint to search for rides based on query parameters:
    origin, destination, departure_date, seats_required, preferences
    """
    user = authenticate_request()
    try:
        origin = request.args.get('origin')
        destination = request.args.get('destination')
        departure_date = request.args.get('departure_date')
        seats_required = request.args.get('seats_required', '1')
        preferences = request.args.get('preferences')

        if not origin or not destination or not departure_date:
            raise BadRequest("origin, destination, and departure_date are required query parameters")

        # Validate coordinates
        validate_coordinates(origin, field_name='origin')
        validate_coordinates(destination, field_name='destination')

        # Validate departure_date format (ISO 8601 date only)
        validate_datetime_string(departure_date, field_name='departure_date', date_only=True)

        seats_required = validate_positive_int(seats_required, field_name='seats_required')

        # Parse preferences if provided (expecting JSON string)
        parsed_preferences = {}
        if preferences:
            import json
            try:
                parsed_preferences = json.loads(preferences)
                if not isinstance(parsed_preferences, dict):
                    raise ValueError
            except ValueError:
                raise BadRequest("Invalid preferences format; must be a JSON object")

        sanitized_origin = sanitize_input_for_encryption(origin)
        sanitized_destination = sanitize_input_for_encryption(destination)
        sanitized_preferences = {k: sanitize_input_for_encryption(v) for k, v in parsed_preferences.items()}

        rides = ride_service.search_rides(
            origin=sanitized_origin,
            destination=sanitized_destination,
            departure_date=departure_date,
            seats_required=seats_required,
            preferences=sanitized_preferences,
        )
        rides_data = [ride.to_dict() for ride in rides]
        return jsonify({"rides": rides_data}), 200

    except (RideValidationError, ValueError) as e:
        current_app.logger.warning(f"Ride search validation error: {e}")
        raise BadRequest(str(e))
    except AuthorizationError as e:
        current_app.logger.warning(f"Authorization error during ride search: {e}")
        raise Unauthorized(str(e))
    except Exception as e:
        current_app.logger.error(f"Unexpected error during ride search: {e}", exc_info=True)
        raise BadRequest("Failed to search rides due to server error")


@ride_routes.route('/rides/<int:ride_id>/book', methods=['POST'])
def book_ride(ride_id: int):
    """
    Endpoint for a user to book a seat on a ride.
    """
    user = authenticate_request()
    try:
        ride = ride_service.get_ride_by_id(ride_id)
        if not ride:
            raise NotFound(f"Ride with id {ride_id} not found")

        if ride.driver.id == user.id:
            raise Conflict("Driver cannot book their own ride")

        ride_service.book_ride(ride, user)
        notification_service.notify_ride_booked(ride, user)
        return jsonify({"message": "Ride booked successfully", "ride": ride.to_dict()}), 200

    except RideNotFoundError as e:
        current_app.logger.warning(f"Ride not found: {e}")
        raise NotFound(str(e))
    except RideStatusTransitionError as e:
        current_app.logger.warning(f"Invalid ride status transition: {e}")
        raise Conflict(str(e))
    except AuthorizationError as e:
        current_app.logger.warning(f"Authorization error during ride booking: {e}")
        raise Unauthorized(str(e))
    except Exception as e:
        current_app.logger.error(f"Unexpected error during ride booking: {e}", exc_info=True)
        raise BadRequest("Failed to book ride due to server error")


@ride_routes.route('/rides/<int:ride_id>/status', methods=['PATCH'])
def update_ride_status(ride_id: int):
    """
    Endpoint to update the status of a ride.
    Expects JSON payload with 'status' field.
    """
    user = authenticate_request()
    data = request.get_json()
    if not data or 'status' not in data:
        raise BadRequest("Missing 'status' field in JSON payload")

    try:
        new_status_str = data['status']
        new_status = validate_enum_value(new_status_str, RideStatus, field_name='status')

        ride = ride_service.get_ride_by_id(ride_id)
        if not ride:
            raise NotFound(f"Ride with id {ride_id} not found")

        # Only driver or authorized personnel can update ride status
        if ride.driver.id != user.id:
            raise Unauthorized("Only the driver can update the ride status")

        ride_service.update_ride_status(ride, new_status)
        notification_service.notify_ride_status_updated(ride)
        return jsonify({"message": "Ride status updated", "ride": ride.to_dict()}), 200

    except RideNotFoundError as e:
        current_app.logger.warning(f"Ride not found: {e}")
        raise NotFound(str(e))
    except RideStatusTransitionError as e:
        current_app.logger.warning(f"Invalid ride status transition: {e}")
        raise Conflict(str(e))
    except RideValidationError as e:
        current_app.logger.warning(f"Ride status validation error: {e}")
        raise BadRequest(str(e))
    except AuthorizationError as e:
        current_app.logger.warning(f"Authorization error during ride status update: {e}")
        raise Unauthorized(str(e))
    except Exception as e:
        current_app.logger.error(f"Unexpected error during ride status update: {e}", exc_info=True)
        raise BadRequest("Failed to update ride status due to server error")


@ride_routes.route('/rides/<int:ride_id>/match', methods=['GET'])
def match_rides(ride_id: int):
    """
    Endpoint to get matched rides for a given ride.
    """
    user = authenticate_request()
    try:
        ride = ride_service.get_ride_by_id(ride_id)
        if not ride:
            raise NotFound(f"Ride with id {ride_id} not found")

        matches = ride_service.match_rides(ride)
        matches_data = [match.to_dict() for match in matches]
        return jsonify({"matches": matches_data}), 200

    except RideNotFoundError as e:
        current_app.logger.warning(f"Ride not found: {e}")
        raise NotFound(str(e))
    except AuthorizationError as e:
        current_app.logger.warning(f"Authorization error during ride matching: {e}")
        raise Unauthorized(str(e))
    except Exception as e:
        current_app.logger.error(f"Unexpected error during ride matching: {e}", exc_info=True)
        raise BadRequest("Failed to retrieve ride matches due to server error")


@ride_routes.errorhandler(BadRequest)
def handle_bad_request(e):
    return jsonify({"error": "Bad Request", "message": str(e)}), 400


@ride_routes.errorhandler(NotFound)
def handle_not_found(e):
    return jsonify({"error": "Not Found", "message": str(e)}), 404


@ride_routes.errorhandler(Unauthorized)
def handle_unauthorized(e):
    return jsonify({"error": "Unauthorized", "message": str(e)}), 401


@ride_routes.errorhandler(Conflict)
def handle_conflict(e):
    return jsonify({"error": "Conflict", "message": str(e)}), 409


@ride_routes.errorhandler(Exception)
def handle_unexpected_error(e):
    current_app.logger.error(f"Unhandled exception: {e}", exc_info=True)
    return jsonify({"error": "Internal Server Error", "message": "An unexpected error occurred"}), 500