import logging
from typing import Any, Dict, List, Optional

from flask import Blueprint, request, jsonify
from werkzeug.exceptions import BadRequest, Unauthorized, NotFound, InternalServerError, Forbidden

from models.admin import AdminRole, AdminUser, Report, Dispute, Ride
from backend.services.auth_service import AuthService, AuthorizationError
from backend.services.ride_service import RideService, RideNotFoundError, RideStatusError
from backend.services.notification_service import NotificationService, NotificationError
from utils.validation import validate_uuid, validate_pagination_params, validate_report_update_payload, validate_dispute_resolution_payload, validate_user_role_update_payload
from utils.encryption import sanitize_input_for_encryption
from app import db

logger = logging.getLogger(__name__)

admin_routes = Blueprint("admin_routes", __name__, url_prefix="/admin")

# Dependency instances (assumed to be injected or singleton)
auth_service = AuthService()
ride_service = RideService()
notification_service = NotificationService()


def admin_auth_required(func):
    """
    Decorator to enforce authentication and admin authorization.
    Only users with AdminRole.SUPERADMIN or AdminRole.MODERATOR allowed.
    """
    from functools import wraps

    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                raise Unauthorized("Missing or invalid authorization header")
            token = auth_header.split(" ", 1)[1]
            user = auth_service.verify_token(token)
            if not user or not hasattr(user, "role") or user.role not in {AdminRole.SUPERADMIN, AdminRole.MODERATOR}:
                raise Forbidden("Insufficient permissions for admin access")
            # Attach user to request context for downstream use
            request.admin_user = user
            return func(*args, **kwargs)
        except AuthorizationError as e:
            logger.warning(f"Authorization failed: {e}")
            raise Unauthorized(str(e))
        except Exception as e:
            logger.error(f"Unexpected error during admin authorization: {e}", exc_info=True)
            raise InternalServerError("Internal server error during authorization")

    return wrapper


@admin_routes.route("/users", methods=["GET"])
@admin_auth_required
def list_users():
    """
    List users with optional pagination and filtering by role.
    Query params:
        - page: int (default 1)
        - per_page: int (default 20)
        - role: str (optional, filter by user role)
    """
    try:
        page, per_page = validate_pagination_params(request.args)
        role_filter = request.args.get("role")
        if role_filter:
            try:
                role_filter_enum = AdminRole(role_filter)
            except ValueError:
                raise BadRequest(f"Invalid role filter: {role_filter}")
        else:
            role_filter_enum = None

        query = db.session.query(AdminUser)
        if role_filter_enum:
            query = query.filter(AdminUser.role == role_filter_enum)

        pagination = query.order_by(AdminUser.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        users = [user.to_dict() for user in pagination.items]

        return jsonify({
            "users": users,
            "page": pagination.page,
            "per_page": pagination.per_page,
            "total": pagination.total,
            "pages": pagination.pages,
        })
    except Exception as e:
        logger.error(f"Failed to list users: {e}", exc_info=True)
        raise InternalServerError("Failed to retrieve users")


@admin_routes.route("/users/<user_id>", methods=["GET"])
@admin_auth_required
def get_user(user_id: str):
    """
    Retrieve detailed information about a specific user by UUID.
    """
    try:
        validate_uuid(user_id)
        user = db.session.query(AdminUser).filter_by(user_id=user_id).one_or_none()
        if not user:
            raise NotFound(f"User with id {user_id} not found")
        return jsonify(user.to_dict())
    except BadRequest as e:
        raise e
    except NotFound as e:
        raise e
    except Exception as e:
        logger.error(f"Failed to get user {user_id}: {e}", exc_info=True)
        raise InternalServerError("Failed to retrieve user details")


@admin_routes.route("/users/<user_id>/role", methods=["PUT"])
@admin_auth_required
def update_user_role(user_id: str):
    """
    Update the role of a user.
    Payload:
        {
            "role": "superadmin" | "moderator" | "support"
        }
    """
    try:
        validate_uuid(user_id)
        payload = request.get_json(force=True)
        validate_user_role_update_payload(payload)

        new_role = AdminRole(payload["role"])
        user = db.session.query(AdminUser).filter_by(user_id=user_id).one_or_none()
        if not user:
            raise NotFound(f"User with id {user_id} not found")

        # Prevent self-demotion or privilege escalation by moderators
        current_admin = request.admin_user
        if current_admin.user_id == user.user_id and new_role != user.role:
            raise Forbidden("Admins cannot change their own role")

        user.role = new_role
        db.session.commit()

        return jsonify({"message": f"User role updated to {new_role.value}"}), 200
    except (BadRequest, NotFound, Forbidden) as e:
        raise e
    except Exception as e:
        logger.error(f"Failed to update user role for {user_id}: {e}", exc_info=True)
        raise InternalServerError("Failed to update user role")


@admin_routes.route("/rides", methods=["GET"])
@admin_auth_required
def list_rides():
    """
    List rides with optional pagination and filtering by status.
    Query params:
        - page: int (default 1)
        - per_page: int (default 20)
        - status: str (optional, filter by ride status)
    """
    try:
        page, per_page = validate_pagination_params(request.args)
        status_filter = request.args.get("status")
        if status_filter:
            try:
                status_filter_enum = Ride.Status(status_filter)
            except ValueError:
                raise BadRequest(f"Invalid ride status filter: {status_filter}")
        else:
            status_filter_enum = None

        query = db.session.query(Ride)
        if status_filter_enum:
            query = query.filter(Ride.status == status_filter_enum)

        pagination = query.order_by(Ride.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        rides = [ride.to_dict() for ride in pagination.items]

        return jsonify({
            "rides": rides,
            "page": pagination.page,
            "per_page": pagination.per_page,
            "total": pagination.total,
            "pages": pagination.pages,
        })
    except Exception as e:
        logger.error(f"Failed to list rides: {e}", exc_info=True)
        raise InternalServerError("Failed to retrieve rides")


@admin_routes.route("/rides/<ride_id>", methods=["GET"])
@admin_auth_required
def get_ride(ride_id: str):
    """
    Retrieve detailed information about a specific ride by UUID.
    """
    try:
        validate_uuid(ride_id)
        ride = db.session.query(Ride).filter_by(ride_id=ride_id).one_or_none()
        if not ride:
            raise NotFound(f"Ride with id {ride_id} not found")
        return jsonify(ride.to_dict())
    except BadRequest as e:
        raise e
    except NotFound as e:
        raise e
    except Exception as e:
        logger.error(f"Failed to get ride {ride_id}: {e}", exc_info=True)
        raise InternalServerError("Failed to retrieve ride details")


@admin_routes.route("/reports", methods=["GET"])
@admin_auth_required
def list_reports():
    """
    List reports with optional pagination and filtering by status.
    Query params:
        - page: int (default 1)
        - per_page: int (default 20)
        - status: str (optional, filter by report status)
    """
    try:
        page, per_page = validate_pagination_params(request.args)
        status_filter = request.args.get("status")
        valid_statuses = {r.value for r in Report.Status}
        if status_filter and status_filter not in valid_statuses:
            raise BadRequest(f"Invalid report status filter: {status_filter}")

        query = db.session.query(Report)
        if status_filter:
            query = query.filter(Report.status == status_filter)

        pagination = query.order_by(Report.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        reports = [report.to_dict() for report in pagination.items]

        return jsonify({
            "reports": reports,
            "page": pagination.page,
            "per_page": pagination.per_page,
            "total": pagination.total,
            "pages": pagination.pages,
        })
    except Exception as e:
        logger.error(f"Failed to list reports: {e}", exc_info=True)
        raise InternalServerError("Failed to retrieve reports")


@admin_routes.route("/reports/<report_id>", methods=["GET"])
@admin_auth_required
def get_report(report_id: str):
    """
    Retrieve detailed information about a specific report by UUID.
    """
    try:
        validate_uuid(report_id)
        report = db.session.query(Report).filter_by(report_id=report_id).one_or_none()
        if not report:
            raise NotFound(f"Report with id {report_id} not found")
        return jsonify(report.to_dict())
    except BadRequest as e:
        raise e
    except NotFound as e:
        raise e
    except Exception as e:
        logger.error(f"Failed to get report {report_id}: {e}", exc_info=True)
        raise InternalServerError("Failed to retrieve report details")


@admin_routes.route("/reports/<report_id>/status", methods=["PUT"])
@admin_auth_required
def update_report_status(report_id: str):
    """
    Update the status of a report.
    Payload:
        {
            "status": "open" | "in_progress" | "resolved" | "dismissed",
            "resolution_notes": "optional notes"
        }
    """
    try:
        validate_uuid(report_id)
        payload = request.get_json(force=True)
        validate_report_update_payload(payload)

        report = db.session.query(Report).filter_by(report_id=report_id).one_or_none()
        if not report:
            raise NotFound(f"Report with id {report_id} not found")

        old_status = report.status
        report.status = payload["status"]
        if "resolution_notes" in payload:
            report.resolution_notes = sanitize_input_for_encryption(payload["resolution_notes"])

        db.session.commit()

        # Notify reporter about status update asynchronously
        try:
            notification_service.send_report_status_update(report)
        except NotificationError as ne:
            logger.warning(f"Notification failed for report {report_id} status update: {ne}")

        logger.info(f"Report {report_id} status updated from {old_status} to {report.status}")
        return jsonify({"message": f"Report status updated to {report.status}"}), 200
    except (BadRequest, NotFound) as e:
        raise e
    except Exception as e:
        logger.error(f"Failed to update report status for {report_id}: {e}", exc_info=True)
        raise InternalServerError("Failed to update report status")


@admin_routes.route("/disputes", methods=["GET"])
@admin_auth_required
def list_disputes():
    """
    List disputes with optional pagination and filtering by status.
    Query params:
        - page: int (default 1)
        - per_page: int (default 20)
        - status: str (optional, filter by dispute status)
    """
    try:
        page, per_page = validate_pagination_params(request.args)
        status_filter = request.args.get("status")
        valid_statuses = {d.value for d in Dispute.Status}
        if status_filter and status_filter not in valid_statuses:
            raise BadRequest(f"Invalid dispute status filter: {status_filter}")

        query = db.session.query(Dispute)
        if status_filter:
            query = query.filter(Dispute.status == status_filter)

        pagination = query.order_by(Dispute.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
        disputes = [dispute.to_dict() for dispute in pagination.items]

        return jsonify({
            "disputes": disputes,
            "page": pagination.page,
            "per_page": pagination.per_page,
            "total": pagination.total,
            "pages": pagination.pages,
        })
    except Exception as e:
        logger.error(f"Failed to list disputes: {e}", exc_info=True)
        raise InternalServerError("Failed to retrieve disputes")


@admin_routes.route("/disputes/<dispute_id>", methods=["GET"])
@admin_auth_required
def get_dispute(dispute_id: str):
    """
    Retrieve detailed information about a specific dispute by UUID.
    """
    try:
        validate_uuid(dispute_id)
        dispute = db.session.query(Dispute).filter_by(dispute_id=dispute_id).one_or_none()
        if not dispute:
            raise NotFound(f"Dispute with id {dispute_id} not found")
        return jsonify(dispute.to_dict())
    except BadRequest as e:
        raise e
    except NotFound as e:
        raise e
    except Exception as e:
        logger.error(f"Failed to get dispute {dispute_id}: {e}", exc_info=True)
        raise InternalServerError("Failed to retrieve dispute details")


@admin_routes.route("/disputes/<dispute_id>/resolve", methods=["POST"])
@admin_auth_required
def resolve_dispute(dispute_id: str):
    """
    Resolve a dispute.
    Payload:
        {
            "resolution": "accepted" | "rejected",
            "resolution_notes": "optional notes"
        }
    """
    try:
        validate_uuid(dispute_id)
        payload = request.get_json(force=True)
        validate_dispute_resolution_payload(payload)

        dispute = db.session.query(Dispute).filter_by(dispute_id=dispute_id).one_or_none()
        if not dispute:
            raise NotFound(f"Dispute with id {dispute_id} not found")

        if dispute.status == Dispute.Status.RESOLVED.value:
            return jsonify({"message": "Dispute already resolved"}), 200

        dispute.status = Dispute.Status.RESOLVED.value
        dispute.resolution = payload["resolution"]
        dispute.resolution_notes = sanitize_input_for_encryption(payload.get("resolution_notes", ""))

        db.session.commit()

        # Notify involved parties asynchronously
        try:
            notification_service.send_dispute_resolution(dispute)
        except NotificationError as ne:
            logger.warning(f"Notification failed for dispute {dispute_id} resolution: {ne}")

        logger.info(f"Dispute {dispute_id} resolved with resolution: {dispute.resolution}")
        return jsonify({"message": "Dispute resolved successfully"}), 200
    except (BadRequest, NotFound) as e:
        raise e
    except Exception as e:
        logger.error(f"Failed to resolve dispute {dispute_id}: {e}", exc_info=True)
        raise InternalServerError("Failed to resolve dispute")


@admin_routes.route("/rides/<ride_id>/status", methods=["PUT"])
@admin_auth_required
def update_ride_status(ride_id: str):
    """
    Update the status of a ride.
    Payload:
        {
            "status": "requested" | "confirmed" | "in_progress" | "completed" | "cancelled"
        }
    """
    try:
        validate_uuid(ride_id)
        payload = request.get_json(force=True)
        new_status = payload.get("status")
        if not new_status:
            raise BadRequest("Missing 'status' in request payload")

        try:
            new_status_enum = Ride.Status(new_status)
        except ValueError:
            raise BadRequest(f"Invalid ride status: {new_status}")

        ride = db.session.query(Ride).filter_by(ride_id=ride_id).one_or_none()
        if not ride:
            raise NotFound(f"Ride with id {ride_id} not found")

        # Delegate status update to ride_service to enforce lifecycle rules
        try:
            ride_service.update_ride_status(ride, new_status_enum)
        except RideStatusError as rse:
            raise BadRequest(str(rse))

        db.session.commit()

        # Notify ride participants asynchronously
        try:
            notification_service.send_ride_status_update(ride)
        except NotificationError as ne:
            logger.warning(f"Notification failed for ride {ride_id} status update: {ne}")

        logger.info(f"Ride {ride_id} status updated to {new_status_enum.value}")
        return jsonify({"message": f"Ride status updated to {new_status_enum.value}"}), 200
    except (BadRequest, NotFound) as e:
        raise e
    except Exception as e:
        logger.error(f"Failed to update ride status for {ride_id}: {e}", exc_info=True)
        raise InternalServerError("Failed to update ride status")


@admin_routes.route("/notifications/test", methods=["POST"])
@admin_auth_required
def send_test_notification():
    """
    Send a test notification to a user.
    Payload:
        {
            "user_id": "<uuid>",
            "title": "Notification title",
            "message": "Notification message"
        }
    """
    try:
        payload = request.get_json(force=True)
        user_id = payload.get("user_id")
        title = payload.get("title")
        message = payload.get("message")

        if not user_id or not title or not message:
            raise BadRequest("Missing required fields: user_id, title, message")

        validate_uuid(user_id)
        sanitized_title = sanitize_input_for_encryption(title)
        sanitized_message = sanitize_input_for_encryption(message)

        notification_service.send_custom_notification(user_id=user_id, title=sanitized_title, message=sanitized_message)
        return jsonify({"message": "Test notification sent"}), 200
    except BadRequest as e:
        raise e
    except NotificationError as ne:
        logger.error(f"Failed to send test notification: {ne}", exc_info=True)
        raise InternalServerError("Failed to send test notification")
    except Exception as e:
        logger.error(f"Unexpected error sending test notification: {e}", exc_info=True)
        raise InternalServerError("Internal server error sending test notification")