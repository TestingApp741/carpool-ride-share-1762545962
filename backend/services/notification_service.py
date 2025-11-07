import logging
import asyncio
from typing import Any, Dict, List, Optional, Union

from utils.encryption import sanitize_input_for_encryption
from backend.services.auth_service import AuthService, AuthorizationError
from backend.services.ride_service import RideService
from backend.services.chat_service import ChatService

logger = logging.getLogger(__name__)


class NotificationError(Exception):
    """Custom exception for notification service errors."""


class NotificationService:
    """
    Singleton service responsible for managing push notifications related to ride events,
    chat messages, and user engagement within the carpool application.
    """

    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super(NotificationService, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        # Cache for user device tokens and preferences to reduce DB load
        self._device_token_cache: Dict[int, List[str]] = {}
        self._user_notification_preferences: Dict[int, Dict[str, bool]] = {}
        # Async event loop for dispatching notifications
        self._loop = asyncio.get_event_loop()

    async def _send_push_notification_async(
        self,
        user_id: int,
        title: str,
        body: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Internal async method to send a push notification to a user.

        Args:
            user_id: ID of the user to notify.
            title: Notification title.
            body: Notification body message.
            data: Optional additional payload data.

        Raises:
            NotificationError: If sending fails.
        """
        try:
            device_tokens = await self._get_user_device_tokens(user_id)
            if not device_tokens:
                logger.info(f"No device tokens found for user {user_id}. Skipping notification.")
                return

            preferences = await self._get_user_notification_preferences(user_id)
            if not preferences.get("push_notifications_enabled", True):
                logger.info(f"User {user_id} has disabled push notifications.")
                return

            sanitized_title = sanitize_input_for_encryption(title)
            sanitized_body = sanitize_input_for_encryption(body)
            sanitized_data = sanitize_input_for_encryption(data) if data else {}

            # Simulate sending notifications to all device tokens asynchronously
            send_tasks = [
                self._dispatch_to_device(token, sanitized_title, sanitized_body, sanitized_data)
                for token in device_tokens
            ]
            await asyncio.gather(*send_tasks)
            logger.debug(f"Sent notification to user {user_id} on {len(device_tokens)} devices.")
        except Exception as e:
            logger.error(f"Failed to send notification to user {user_id}: {e}")
            raise NotificationError(f"Notification dispatch failed for user {user_id}") from e

    async def _dispatch_to_device(
        self,
        device_token: str,
        title: str,
        body: str,
        data: Dict[str, Any],
    ) -> None:
        """
        Simulate dispatching a push notification to a single device token.

        Args:
            device_token: Device token string.
            title: Notification title.
            body: Notification body.
            data: Additional payload data.

        This method should integrate with actual push notification providers (e.g., FCM, APNs).
        """
        # Placeholder for integration with push notification provider SDK/API
        await asyncio.sleep(0.01)  # Simulate network latency
        logger.debug(f"Dispatched notification to device token {device_token} with title '{title}'.")

    async def _get_user_device_tokens(self, user_id: int) -> List[str]:
        """
        Retrieve cached or fresh device tokens for a user.

        Args:
            user_id: User ID.

        Returns:
            List of device tokens.
        """
        if user_id in self._device_token_cache:
            return self._device_token_cache[user_id]

        # Placeholder: Fetch device tokens from database or external service
        # For demonstration, return an empty list to avoid sending notifications
        tokens = []  # Replace with actual DB call
        self._device_token_cache[user_id] = tokens
        logger.debug(f"Fetched {len(tokens)} device tokens for user {user_id}.")
        return tokens

    async def _get_user_notification_preferences(self, user_id: int) -> Dict[str, bool]:
        """
        Retrieve cached or fresh notification preferences for a user.

        Args:
            user_id: User ID.

        Returns:
            Dictionary of notification preferences.
        """
        if user_id in self._user_notification_preferences:
            return self._user_notification_preferences[user_id]

        # Placeholder: Fetch preferences from database or external service
        preferences = {"push_notifications_enabled": True}  # Default to enabled
        self._user_notification_preferences[user_id] = preferences
        logger.debug(f"Fetched notification preferences for user {user_id}: {preferences}")
        return preferences

    def send_ride_request_notification(
        self,
        driver_id: int,
        passenger_id: int,
        ride_id: int,
        message: Optional[str] = None,
    ) -> None:
        """
        Public method to notify a driver of a new ride request.

        Args:
            driver_id: Driver user ID.
            passenger_id: Passenger user ID.
            ride_id: Ride ID.
            message: Optional custom message.
        """
        title = "New Ride Request"
        body = message or f"You have a new ride request from user {passenger_id}."
        data = {"ride_id": ride_id, "passenger_id": passenger_id, "type": "ride_request"}

        logger.info(f"Triggering ride request notification for driver {driver_id} from passenger {passenger_id}.")
        asyncio.ensure_future(self._send_push_notification_async(driver_id, title, body, data), loop=self._loop)

    def send_ride_confirmation_notification(
        self,
        passenger_id: int,
        driver_id: int,
        ride_id: int,
        message: Optional[str] = None,
    ) -> None:
        """
        Public method to notify a passenger that their ride request was confirmed.

        Args:
            passenger_id: Passenger user ID.
            driver_id: Driver user ID.
            ride_id: Ride ID.
            message: Optional custom message.
        """
        title = "Ride Confirmed"
        body = message or f"Your ride request has been confirmed by driver {driver_id}."
        data = {"ride_id": ride_id, "driver_id": driver_id, "type": "ride_confirmation"}

        logger.info(f"Triggering ride confirmation notification for passenger {passenger_id} from driver {driver_id}.")
        asyncio.ensure_future(self._send_push_notification_async(passenger_id, title, body, data), loop=self._loop)

    def send_ride_update_notification(
        self,
        user_id: int,
        ride_id: int,
        status: str,
        message: Optional[str] = None,
    ) -> None:
        """
        Notify a user about updates to a ride they are involved in.

        Args:
            user_id: User ID to notify.
            ride_id: Ride ID.
            status: Updated ride status.
            message: Optional custom message.
        """
        title = "Ride Update"
        body = message or f"Ride {ride_id} status updated to {status}."
        data = {"ride_id": ride_id, "status": status, "type": "ride_update"}

        logger.info(f"Triggering ride update notification for user {user_id} about ride {ride_id} status {status}.")
        asyncio.ensure_future(self._send_push_notification_async(user_id, title, body, data), loop=self._loop)

    def send_chat_message_notification(
        self,
        recipient_id: int,
        sender_id: int,
        message_preview: str,
        chat_id: int,
    ) -> None:
        """
        Notify a user of a new chat message.

        Args:
            recipient_id: User ID receiving the notification.
            sender_id: User ID who sent the message.
            message_preview: Short preview of the message content.
            chat_id: Chat conversation ID.
        """
        title = "New Message"
        sanitized_preview = sanitize_input_for_encryption(message_preview)
        body = f"New message from user {sender_id}: {sanitized_preview}"
        data = {"chat_id": chat_id, "sender_id": sender_id, "type": "chat_message"}

        logger.info(f"Triggering chat message notification for user {recipient_id} from sender {sender_id}.")
        asyncio.ensure_future(self._send_push_notification_async(recipient_id, title, body, data), loop=self._loop)

    def clear_cache_for_user(self, user_id: int) -> None:
        """
        Clear cached device tokens and notification preferences for a user.

        Args:
            user_id: User ID whose cache should be cleared.
        """
        self._device_token_cache.pop(user_id, None)
        self._user_notification_preferences.pop(user_id, None)
        logger.debug(f"Cleared notification cache for user {user_id}.")

    def shutdown(self) -> None:
        """
        Cleanly shutdown the notification service, cancelling pending tasks.
        """
        pending = asyncio.all_tasks(loop=self._loop)
        for task in pending:
            task.cancel()
        self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self._loop.close()
        logger.info("NotificationService shutdown complete.")