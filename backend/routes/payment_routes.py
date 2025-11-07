import logging
from typing import Any, Dict, Optional

from flask import Blueprint, request, jsonify
from werkzeug.exceptions import BadRequest, Unauthorized, NotFound, InternalServerError

from backend.services.payment_service import (
    PaymentService,
    PaymentProcessingError,
    TransactionNotFoundError,
    ReceiptGenerationError,
)
from backend.services.auth_service import AuthService, AuthorizationError
from models.payment import PaymentStatus
from utils.validation import (
    validate_amount,
    validate_currency_code,
    validate_payment_method,
    validate_transaction_id,
)
from utils.encryption import sanitize_payment_data
from utils.gdpr import enforce_gdpr_compliance

logger = logging.getLogger(__name__)

payment_routes = Blueprint("payment_routes", __name__)
auth_service = AuthService()
payment_service = PaymentService()


def get_authenticated_user():
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        logger.warning("Missing Authorization header")
        raise Unauthorized("Authorization header is required")
    token = auth_header.split("Bearer ")[-1].strip()
    try:
        user = auth_service.validate_token(token)
        return user
    except AuthorizationError as e:
        logger.warning(f"Authorization failed: {e}")
        raise Unauthorized("Invalid or expired token")


@payment_routes.route("/payments/process", methods=["POST"])
def process_payment():
    """
    Endpoint to process a payment transaction.
    Expects JSON payload with keys: amount, currency, payment_method, payment_details.
    Requires user authentication.
    """
    try:
        user = get_authenticated_user()
        data = request.get_json(force=True)
        if not data:
            raise BadRequest("Missing JSON payload")

        amount = data.get("amount")
        currency = data.get("currency")
        payment_method = data.get("payment_method")
        payment_details = data.get("payment_details")

        # Validate inputs
        validate_amount(amount)
        validate_currency_code(currency)
        validate_payment_method(payment_method)
        if not isinstance(payment_details, dict) or not payment_details:
            raise BadRequest("Invalid or missing payment_details")

        # Sanitize sensitive payment details before processing
        sanitized_payment_details = sanitize_payment_data(payment_details)

        # Enforce GDPR compliance on payment data handling
        enforce_gdpr_compliance(user.id, data)

        # Process payment via service
        transaction = payment_service.process_payment(
            user_id=user.id,
            amount=amount,
            currency=currency,
            payment_method=payment_method,
            payment_details=sanitized_payment_details,
        )

        response = {
            "transaction_id": transaction.transaction_id,
            "status": transaction.status.value,
            "amount": transaction.amount,
            "currency": transaction.currency,
            "created_at": transaction.created_at.isoformat(),
        }
        return jsonify(response), 201

    except (BadRequest, Unauthorized) as e:
        logger.info(f"Client error during payment processing: {e}")
        return jsonify({"error": str(e)}), e.code
    except PaymentProcessingError as e:
        logger.error(f"Payment processing failed: {e}")
        return jsonify({"error": "Payment processing failed"}), 502
    except Exception as e:
        logger.exception(f"Unexpected error during payment processing: {e}")
        return jsonify({"error": "Internal server error"}), 500


@payment_routes.route("/payments/<transaction_id>/status", methods=["GET"])
def get_payment_status(transaction_id: str):
    """
    Endpoint to retrieve the status of a payment transaction by transaction_id.
    Requires user authentication.
    """
    try:
        user = get_authenticated_user()
        validate_transaction_id(transaction_id)

        transaction = payment_service.get_transaction(transaction_id)
        if transaction.user_id != user.id:
            logger.warning(f"User {user.id} unauthorized to access transaction {transaction_id}")
            raise Unauthorized("Access denied to this transaction")

        response = {
            "transaction_id": transaction.transaction_id,
            "status": transaction.status.value,
            "amount": transaction.amount,
            "currency": transaction.currency,
            "created_at": transaction.created_at.isoformat(),
            "updated_at": transaction.updated_at.isoformat(),
        }
        return jsonify(response), 200

    except (BadRequest, Unauthorized) as e:
        logger.info(f"Client error retrieving payment status: {e}")
        return jsonify({"error": str(e)}), e.code
    except TransactionNotFoundError:
        logger.info(f"Transaction not found: {transaction_id}")
        return jsonify({"error": "Transaction not found"}), 404
    except Exception as e:
        logger.exception(f"Unexpected error retrieving payment status: {e}")
        return jsonify({"error": "Internal server error"}), 500


@payment_routes.route("/payments/<transaction_id>/receipt", methods=["GET"])
def get_payment_receipt(transaction_id: str):
    """
    Endpoint to generate and retrieve a payment receipt for a transaction.
    Requires user authentication.
    """
    try:
        user = get_authenticated_user()
        validate_transaction_id(transaction_id)

        transaction = payment_service.get_transaction(transaction_id)
        if transaction.user_id != user.id:
            logger.warning(f"User {user.id} unauthorized to access receipt for transaction {transaction_id}")
            raise Unauthorized("Access denied to this transaction")

        receipt_pdf = payment_service.generate_receipt(transaction_id)
        # Return PDF as base64 encoded string or as a file attachment
        # Here we return base64 string for cross-platform compatibility
        import base64

        encoded_pdf = base64.b64encode(receipt_pdf).decode("utf-8")
        response = {
            "transaction_id": transaction.transaction_id,
            "receipt_pdf_base64": encoded_pdf,
        }
        return jsonify(response), 200

    except (BadRequest, Unauthorized) as e:
        logger.info(f"Client error retrieving payment receipt: {e}")
        return jsonify({"error": str(e)}), e.code
    except TransactionNotFoundError:
        logger.info(f"Transaction not found for receipt: {transaction_id}")
        return jsonify({"error": "Transaction not found"}), 404
    except ReceiptGenerationError as e:
        logger.error(f"Receipt generation failed for transaction {transaction_id}: {e}")
        return jsonify({"error": "Failed to generate receipt"}), 502
    except Exception as e:
        logger.exception(f"Unexpected error retrieving payment receipt: {e}")
        return jsonify({"error": "Internal server error"}), 500


@payment_routes.route("/payments/<transaction_id>/cancel", methods=["POST"])
def cancel_payment(transaction_id: str):
    """
    Endpoint to cancel a pending payment transaction.
    Requires user authentication.
    """
    try:
        user = get_authenticated_user()
        validate_transaction_id(transaction_id)

        transaction = payment_service.get_transaction(transaction_id)
        if transaction.user_id != user.id:
            logger.warning(f"User {user.id} unauthorized to cancel transaction {transaction_id}")
            raise Unauthorized("Access denied to this transaction")

        if transaction.status != PaymentStatus.PENDING:
            logger.info(f"Attempt to cancel non-pending transaction {transaction_id} with status {transaction.status}")
            return jsonify({"error": "Only pending transactions can be cancelled"}), 400

        payment_service.cancel_transaction(transaction_id)
        return jsonify({"message": "Transaction cancelled successfully"}), 200

    except (BadRequest, Unauthorized) as e:
        logger.info(f"Client error cancelling payment: {e}")
        return jsonify({"error": str(e)}), e.code
    except TransactionNotFoundError:
        logger.info(f"Transaction not found for cancellation: {transaction_id}")
        return jsonify({"error": "Transaction not found"}), 404
    except PaymentProcessingError as e:
        logger.error(f"Payment cancellation failed for transaction {transaction_id}: {e}")
        return jsonify({"error": "Failed to cancel transaction"}), 502
    except Exception as e:
        logger.exception(f"Unexpected error cancelling payment: {e}")
        return jsonify({"error": "Internal server error"}), 500


@payment_routes.route("/payments/history", methods=["GET"])
def get_payment_history():
    """
    Endpoint to retrieve paginated payment transaction history for the authenticated user.
    Supports query parameters: page (int), per_page (int).
    Requires user authentication.
    """
    try:
        user = get_authenticated_user()
        page = request.args.get("page", default=1, type=int)
        per_page = request.args.get("per_page", default=20, type=int)

        if page < 1 or per_page < 1 or per_page > 100:
            raise BadRequest("Invalid pagination parameters")

        transactions_page = payment_service.get_user_transactions(user.id, page=page, per_page=per_page)

        transactions_list = [
            {
                "transaction_id": tx.transaction_id,
                "status": tx.status.value,
                "amount": tx.amount,
                "currency": tx.currency,
                "created_at": tx.created_at.isoformat(),
                "updated_at": tx.updated_at.isoformat(),
            }
            for tx in transactions_page.items
        ]

        response = {
            "page": page,
            "per_page": per_page,
            "total": transactions_page.total,
            "pages": transactions_page.pages,
            "transactions": transactions_list,
        }
        return jsonify(response), 200

    except (BadRequest, Unauthorized) as e:
        logger.info(f"Client error retrieving payment history: {e}")
        return jsonify({"error": str(e)}), e.code
    except Exception as e:
        logger.exception(f"Unexpected error retrieving payment history: {e}")
        return jsonify({"error": "Internal server error"}), 500