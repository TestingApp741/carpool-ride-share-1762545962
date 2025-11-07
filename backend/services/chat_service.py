import logging
from typing import List, Optional, Tuple
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from models.chat import ChatMessage
from models.user import User
from utils.validation import validate_chat_message_content
from utils.encryption import sanitize_input_for_encryption
from backend.services.notification_service import NotificationService
from backend.services.auth_service import AuthService
from app import db

logger = logging.getLogger(__name__)


class ChatService:
    def __init__(
        self,
        db_session: Session,
        auth_service: AuthService,
        notification_service: NotificationService,
    ):
        self.db_session = db_session
        self.auth_service = auth_service
        self.notification_service = notification_service

    def send_message(
        self,
        sender_id: UUID,
        recipient_id: UUID,
        content: str,
        ride_id: Optional[UUID] = None,
    ) -> ChatMessage:
        """
        Validate, sanitize, store a chat message and trigger notification.

        Args:
            sender_id (UUID): UUID of the sender user.
            recipient_id (UUID): UUID of the recipient user.
            content (str): Raw chat message content.
            ride_id (Optional[UUID]): Associated ride UUID if applicable.

        Returns:
            ChatMessage: Persisted chat message ORM instance.

        Raises:
            ValueError: If validation fails or users do not exist.
            RuntimeError: On database or notification failures.
        """
        logger.debug(
            "Sending message from %s to %s for ride %s", sender_id, recipient_id, ride_id
        )

        # Validate sender and recipient existence
        sender = self._get_user_by_id(sender_id)
        recipient = self._get_user_by_id(recipient_id)

        # Validate message content
        if not validate_chat_message_content(content):
            logger.warning("Invalid chat message content from user %s", sender_id)
            raise ValueError("Chat message content failed validation.")

        # Sanitize content before storage and transmission
        sanitized_content = sanitize_input_for_encryption(content)

        # Create ChatMessage instance
        chat_message = ChatMessage(
            sender_id=sender.user_id,
            recipient_id=recipient.user_id,
            content=sanitized_content,
            ride_id=ride_id,
        )

        try:
            self.db_session.add(chat_message)
            self.db_session.commit()
            logger.info(
                "Stored chat message %s from %s to %s", chat_message.message_id, sender_id, recipient_id
            )
        except SQLAlchemyError as e:
            self.db_session.rollback()
            logger.error("Database error storing chat message: %s", e, exc_info=True)
            raise RuntimeError("Failed to store chat message.") from e

        # Trigger real-time notification asynchronously
        try:
            self.notification_service.notify_new_chat_message(
                recipient_id=recipient.user_id,
                message=chat_message,
            )
            logger.debug(
                "Notification triggered for new chat message %s to user %s",
                chat_message.message_id,
                recipient.user_id,
            )
        except Exception as e:
            # Log but do not fail the message send on notification failure
            logger.error(
                "Failed to send notification for chat message %s: %s",
                chat_message.message_id,
                e,
                exc_info=True,
            )

        return chat_message

    def get_conversation(
        self,
        user1_id: UUID,
        user2_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> List[ChatMessage]:
        """
        Retrieve paginated chat messages between two users ordered by timestamp ascending.

        Args:
            user1_id (UUID): UUID of one participant.
            user2_id (UUID): UUID of the other participant.
            limit (int): Maximum number of messages to retrieve.
            offset (int): Number of messages to skip for pagination.

        Returns:
            List[ChatMessage]: List of chat messages in conversation.
        """
        logger.debug(
            "Retrieving conversation between %s and %s with limit %d offset %d",
            user1_id,
            user2_id,
            limit,
            offset,
        )
        try:
            query = (
                self.db_session.query(ChatMessage)
                .filter(
                    ((ChatMessage.sender_id == user1_id) & (ChatMessage.recipient_id == user2_id))
                    | ((ChatMessage.sender_id == user2_id) & (ChatMessage.recipient_id == user1_id))
                )
                .order_by(ChatMessage.timestamp.asc())
                .limit(limit)
                .offset(offset)
            )
            messages = query.all()
            logger.debug(
                "Retrieved %d messages in conversation between %s and %s",
                len(messages),
                user1_id,
                user2_id,
            )
            return messages
        except SQLAlchemyError as e:
            logger.error(
                "Database error retrieving conversation between %s and %s: %s",
                user1_id,
                user2_id,
                e,
                exc_info=True,
            )
            return []

    def _get_user_by_id(self, user_id: UUID) -> User:
        """
        Helper to retrieve a User by UUID, raising ValueError if not found.

        Args:
            user_id (UUID): User UUID.

        Returns:
            User: User ORM instance.

        Raises:
            ValueError: If user does not exist.
        """
        user = self.db_session.query(User).filter(User.user_id == user_id).one_or_none()
        if not user:
            logger.warning("User not found with id %s", user_id)
            raise ValueError(f"User with id {user_id} does not exist.")
        return user

    def delete_message(self, message_id: UUID, requesting_user_id: UUID) -> bool:
        """
        Delete a chat message if the requesting user is sender or recipient.

        Args:
            message_id (UUID): UUID of the message to delete.
            requesting_user_id (UUID): UUID of the user requesting deletion.

        Returns:
            bool: True if deletion succeeded, False otherwise.

        Raises:
            RuntimeError: On database errors.
        """
        logger.debug(
            "User %s requested deletion of message %s", requesting_user_id, message_id
        )
        try:
            message = (
                self.db_session.query(ChatMessage)
                .filter(ChatMessage.message_id == message_id)
                .one_or_none()
            )
            if not message:
                logger.info("Message %s not found for deletion", message_id)
                return False

            if requesting_user_id not in (message.sender_id, message.recipient_id):
                logger.warning(
                    "User %s unauthorized to delete message %s", requesting_user_id, message_id
                )
                return False

            self.db_session.delete(message)
            self.db_session.commit()
            logger.info("Deleted chat message %s by user %s", message_id, requesting_user_id)
            return True
        except SQLAlchemyError as e:
            self.db_session.rollback()
            logger.error(
                "Database error deleting chat message %s: %s", message_id, e, exc_info=True
            )
            raise RuntimeError("Failed to delete chat message.") from e

    def mark_message_as_read(self, message_id: UUID, user_id: UUID) -> bool:
        """
        Mark a chat message as read by the recipient.

        Args:
            message_id (UUID): UUID of the message.
            user_id (UUID): UUID of the user marking as read.

        Returns:
            bool: True if update succeeded, False otherwise.

        Raises:
            RuntimeError: On database errors.
        """
        logger.debug("User %s marking message %s as read", user_id, message_id)
        try:
            message = (
                self.db_session.query(ChatMessage)
                .filter(ChatMessage.message_id == message_id)
                .one_or_none()
            )
            if not message:
                logger.info("Message %s not found to mark as read", message_id)
                return False

            if message.recipient_id != user_id:
                logger.warning(
                    "User %s unauthorized to mark message %s as read", user_id, message_id
                )
                return False

            if not message.is_read:
                message.is_read = True
                self.db_session.commit()
                logger.info("Message %s marked as read by user %s", message_id, user_id)
            else:
                logger.debug("Message %s was already marked as read", message_id)
            return True
        except SQLAlchemyError as e:
            self.db_session.rollback()
            logger.error(
                "Database error marking message %s as read: %s", message_id, e, exc_info=True
            )
            raise RuntimeError("Failed to mark message as read.") from e

    def get_unread_count(self, user_id: UUID) -> int:
        """
        Get the count of unread messages for a user.

        Args:
            user_id (UUID): UUID of the user.

        Returns:
            int: Number of unread messages.
        """
        logger.debug("Counting unread messages for user %s", user_id)
        try:
            count = (
                self.db_session.query(ChatMessage)
                .filter(ChatMessage.recipient_id == user_id, ChatMessage.is_read.is_(False))
                .count()
            )
            logger.debug("User %s has %d unread messages", user_id, count)
            return count
        except SQLAlchemyError as e:
            logger.error(
                "Database error counting unread messages for user %s: %s",
                user_id,
                e,
                exc_info=True,
            )
            return 0