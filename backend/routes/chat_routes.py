import logging
from typing import List, Optional

from flask import Blueprint, request, jsonify, current_app
from werkzeug.exceptions import BadRequest, Unauthorized, NotFound, InternalServerError

from backend.services.chat_service import ChatService, ChatMessageValidationError, ChatMessageNotFoundError
from backend.services.notification_service import NotificationService, NotificationDispatchError
from backend.services.auth_service import AuthService, AuthorizationError
from utils.validation import validate_chat_message_payload, validate_pagination_params
from utils.encryption import sanitize_input_for_encryption
from models.chat import ChatMessage

logger = logging.getLogger(__name__)

chat_routes = Blueprint('chat_routes', __name__, url_prefix='/api/chat')

# Dependency injection placeholders (to be initialized in app factory or similar)
chat_service: ChatService = None
notification_service: NotificationService = None
auth_service: AuthService = None


def init_routes(chat_svc: ChatService, notif_svc: NotificationService, auth_svc: AuthService):
    global chat_service, notification_service, auth_service
    chat_service = chat_svc
    notification_service = notif_svc
    auth_service = auth_svc


@chat_routes.before_request
def authenticate_request():
    """
    Middleware to authenticate user before processing any chat route.
    Sets current_user in flask.g for downstream handlers.
    """
    try:
        token = request.headers.get('Authorization')
        if not token:
            raise Unauthorized("Missing Authorization header")
        user = auth_service.authenticate_token(token)
        if not user:
            raise Unauthorized("Invalid or expired token")
        # Attach user to flask global context for route handlers
        setattr(request, 'current_user', user)
    except AuthorizationError as e:
        logger.warning(f"Authorization failed: {e}")
        raise Unauthorized(str(e))


@chat_routes.route('/messages', methods=['POST'])
def send_message():
    """
    Endpoint to send a new chat message.
    Expects JSON payload with keys: ride_id, recipient_id, content.
    Validates and sanitizes input, stores message, triggers notification.
    """
    try:
        payload = request.get_json(force=True)
        if not payload:
            raise BadRequest("Missing JSON payload")

        # Validate payload structure and content
        validate_chat_message_payload(payload)

        # Sanitize message content to prevent injection/XSS
        sanitized_content = sanitize_input_for_encryption(payload['content'])

        sender = getattr(request, 'current_user')
        ride_id = payload['ride_id']
        recipient_id = payload['recipient_id']

        # Delegate to chat service to create and persist message
        chat_message = chat_service.create_message(
            sender_id=sender.id,
            recipient_id=recipient_id,
            ride_id=ride_id,
            content=sanitized_content
        )

        # Trigger notification for recipient about new message
        try:
            notification_service.notify_new_chat_message(chat_message)
        except NotificationDispatchError as notif_err:
            logger.error(f"Notification dispatch failed for message {chat_message.id}: {notif_err}")

        response = {
            'message_id': chat_message.id,
            'ride_id': chat_message.ride_id,
            'sender_id': chat_message.sender_id,
            'recipient_id': chat_message.recipient_id,
            'content': chat_message.content,
            'timestamp': chat_message.timestamp.isoformat()
        }
        return jsonify(response), 201

    except (BadRequest, ChatMessageValidationError) as e:
        logger.info(f"Invalid chat message payload: {e}")
        return jsonify({'error': str(e)}), 400
    except AuthorizationError as e:
        logger.warning(f"Unauthorized access attempt: {e}")
        return jsonify({'error': str(e)}), 401
    except Exception as e:
        logger.exception(f"Unexpected error in send_message: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@chat_routes.route('/messages', methods=['GET'])
def get_messages():
    """
    Endpoint to retrieve chat messages for a ride conversation.
    Query parameters:
      - ride_id (required)
      - participant_id (optional, to filter messages involving a specific user)
      - page (optional, default=1)
      - per_page (optional, default=20)
    Returns paginated list of messages sorted by timestamp ascending.
    """
    try:
        ride_id = request.args.get('ride_id', type=int)
        if not ride_id:
            raise BadRequest("Missing required query parameter: ride_id")

        participant_id = request.args.get('participant_id', type=int)

        page = request.args.get('page', default=1, type=int)
        per_page = request.args.get('per_page', default=20, type=int)
        validate_pagination_params(page, per_page)

        current_user = getattr(request, 'current_user')

        # Authorization: user must be participant in the ride conversation
        if not chat_service.is_user_participant_in_ride(current_user.id, ride_id):
            raise Unauthorized("User not authorized to access messages for this ride")

        # Retrieve paginated messages
        messages_page = chat_service.get_messages(
            ride_id=ride_id,
            participant_id=participant_id,
            page=page,
            per_page=per_page
        )

        messages_list = [
            {
                'message_id': msg.id,
                'ride_id': msg.ride_id,
                'sender_id': msg.sender_id,
                'recipient_id': msg.recipient_id,
                'content': msg.content,
                'timestamp': msg.timestamp.isoformat()
            }
            for msg in messages_page.items
        ]

        response = {
            'messages': messages_list,
            'page': messages_page.page,
            'per_page': messages_page.per_page,
            'total_pages': messages_page.pages,
            'total_messages': messages_page.total
        }
        return jsonify(response), 200

    except (BadRequest, ChatMessageValidationError) as e:
        logger.info(f"Invalid request parameters for get_messages: {e}")
        return jsonify({'error': str(e)}), 400
    except AuthorizationError as e:
        logger.warning(f"Unauthorized access attempt in get_messages: {e}")
        return jsonify({'error': str(e)}), 401
    except Exception as e:
        logger.exception(f"Unexpected error in get_messages: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@chat_routes.route('/messages/<int:message_id>', methods=['DELETE'])
def delete_message(message_id: int):
    """
    Endpoint to delete a chat message by its ID.
    Only the sender of the message or an admin can delete a message.
    """
    try:
        current_user = getattr(request, 'current_user')

        # Fetch message to verify ownership and existence
        chat_message = chat_service.get_message_by_id(message_id)
        if not chat_message:
            raise NotFound(f"Chat message with ID {message_id} not found")

        # Authorization check: sender or admin only
        if chat_message.sender_id != current_user.id and not current_user.is_admin:
            raise Unauthorized("User not authorized to delete this message")

        chat_service.delete_message(message_id)

        return jsonify({'message': f'Chat message {message_id} deleted successfully'}), 200

    except NotFound as e:
        logger.info(f"Delete message failed: {e}")
        return jsonify({'error': str(e)}), 404
    except AuthorizationError as e:
        logger.warning(f"Unauthorized delete attempt: {e}")
        return jsonify({'error': str(e)}), 401
    except Exception as e:
        logger.exception(f"Unexpected error in delete_message: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@chat_routes.route('/conversations', methods=['GET'])
def get_user_conversations():
    """
    Endpoint to retrieve a list of conversations for the authenticated user.
    Supports pagination.
    Query parameters:
      - page (optional, default=1)
      - per_page (optional, default=20)
    Returns paginated list of conversations with last message preview.
    """
    try:
        page = request.args.get('page', default=1, type=int)
        per_page = request.args.get('per_page', default=20, type=int)
        validate_pagination_params(page, per_page)

        current_user = getattr(request, 'current_user')

        conversations_page = chat_service.get_user_conversations(
            user_id=current_user.id,
            page=page,
            per_page=per_page
        )

        conversations_list = []
        for conv in conversations_page.items:
            last_msg = conv.last_message
            conversations_list.append({
                'conversation_id': conv.id,
                'ride_id': conv.ride_id,
                'participant_ids': conv.participant_ids,
                'last_message': {
                    'message_id': last_msg.id if last_msg else None,
                    'sender_id': last_msg.sender_id if last_msg else None,
                    'content': last_msg.content if last_msg else None,
                    'timestamp': last_msg.timestamp.isoformat() if last_msg else None
                }
            })

        response = {
            'conversations': conversations_list,
            'page': conversations_page.page,
            'per_page': conversations_page.per_page,
            'total_pages': conversations_page.pages,
            'total_conversations': conversations_page.total
        }
        return jsonify(response), 200

    except (BadRequest, ChatMessageValidationError) as e:
        logger.info(f"Invalid request parameters for get_user_conversations: {e}")
        return jsonify({'error': str(e)}), 400
    except AuthorizationError as e:
        logger.warning(f"Unauthorized access attempt in get_user_conversations: {e}")
        return jsonify({'error': str(e)}), 401
    except Exception as e:
        logger.exception(f"Unexpected error in get_user_conversations: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# Register routes in app.py or equivalent initialization:
# from backend.routes.chat_routes import chat_routes, init_routes
# app.register_blueprint(chat_routes)
# init_routes(chat_service_instance, notification_service_instance, auth_service_instance)