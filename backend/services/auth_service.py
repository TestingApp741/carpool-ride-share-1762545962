import logging
from datetime import datetime, timedelta
from typing import Optional, Dict, Any

from flask import current_app
from sqlalchemy.exc import SQLAlchemyError

from models.user import User, OAuthProvider
from utils.encryption import PasswordHasher, TokenManager
from utils.gdpr import GDPRComplianceManager
from app import db

logger = logging.getLogger(__name__)


class AuthService:
    """
    Authentication service implementing user credential validation,
    token issuance and renewal, session management, and social login integration.
    """

    _instance = None

    def __new__(cls, *args, **kwargs):
        # Singleton pattern to ensure single instance
        if cls._instance is None:
            cls._instance = super(AuthService, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        self.password_hasher = PasswordHasher()
        self.token_manager = TokenManager(secret_key=current_app.config['SECRET_KEY'])
        self.gdpr_manager = GDPRComplianceManager()
        self.token_expiry_minutes = current_app.config.get('TOKEN_EXPIRY_MINUTES', 60)
        self.refresh_token_expiry_days = current_app.config.get('REFRESH_TOKEN_EXPIRY_DAYS', 7)

    def authenticate_user(self, email: Optional[str], password: Optional[str]) -> Dict[str, Any]:
        """
        Authenticate user by email and password.

        :param email: User email
        :param password: Plain text password
        :return: Dict with user info and tokens if successful
        :raises: ValueError on invalid credentials or missing inputs
        """
        if not email or not password:
            logger.warning("Authentication failed: missing email or password.")
            raise ValueError("Email and password must be provided.")

        try:
            user = User.query.filter_by(email=email.lower()).first()
            if not user:
                logger.info(f"Authentication failed: user not found for email {email}.")
                raise ValueError("Invalid email or password.")

            if not user.is_active:
                logger.info(f"Authentication failed: inactive user {email}.")
                raise ValueError("User account is inactive.")

            if not self.password_hasher.verify_password(password, user.password_hash):
                logger.info(f"Authentication failed: incorrect password for user {email}.")
                raise ValueError("Invalid email or password.")

            # Check GDPR consent before issuing tokens
            if not self.gdpr_manager.has_valid_consent(user):
                logger.warning(f"Authentication blocked: GDPR consent missing for user {email}.")
                raise PermissionError("User consent required for authentication.")

            tokens = self._issue_tokens(user)
            logger.info(f"User {email} authenticated successfully.")
            return {
                "user_id": user.user_id,
                "email": user.email,
                "access_token": tokens["access_token"],
                "refresh_token": tokens["refresh_token"],
                "token_expiry": tokens["expires_at"]
            }
        except SQLAlchemyError as e:
            logger.error(f"Database error during authentication for {email}: {e}")
            raise RuntimeError("Internal server error during authentication.")

    def authenticate_social(self, provider: OAuthProvider, oauth_provider_id: str, email: Optional[str] = None) -> Dict[str, Any]:
        """
        Authenticate or register user via social login.

        :param provider: OAuthProvider enum value
        :param oauth_provider_id: Unique ID from social provider
        :param email: Optional email from social provider
        :return: Dict with user info and tokens
        :raises: ValueError on missing identifiers or failure
        """
        if not provider or not oauth_provider_id:
            logger.error("Social authentication failed: missing provider or provider ID.")
            raise ValueError("OAuth provider and provider ID must be provided.")

        try:
            user = User.query.filter_by(oauth_provider=provider, oauth_provider_id=oauth_provider_id).first()
            if user:
                if not user.is_active:
                    logger.info(f"Social authentication failed: inactive user {user.email}.")
                    raise ValueError("User account is inactive.")

                if not self.gdpr_manager.has_valid_consent(user):
                    logger.warning(f"Social authentication blocked: GDPR consent missing for user {user.email}.")
                    raise PermissionError("User consent required for authentication.")

                tokens = self._issue_tokens(user)
                logger.info(f"Social user {user.email} authenticated successfully.")
                return {
                    "user_id": user.user_id,
                    "email": user.email,
                    "access_token": tokens["access_token"],
                    "refresh_token": tokens["refresh_token"],
                    "token_expiry": tokens["expires_at"]
                }

            # Register new user with social login info
            user = User(
                email=email.lower() if email else None,
                oauth_provider=provider,
                oauth_provider_id=oauth_provider_id,
                is_active=True,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(user)
            db.session.commit()

            # GDPR consent must be obtained after registration; block token issuance until consent
            if not self.gdpr_manager.has_valid_consent(user):
                logger.warning(f"New social user {email} registered without consent.")
                raise PermissionError("User consent required for authentication.")

            tokens = self._issue_tokens(user)
            logger.info(f"New social user {email} registered and authenticated successfully.")
            return {
                "user_id": user.user_id,
                "email": user.email,
                "access_token": tokens["access_token"],
                "refresh_token": tokens["refresh_token"],
                "token_expiry": tokens["expires_at"]
            }
        except SQLAlchemyError as e:
            logger.error(f"Database error during social authentication: {e}")
            db.session.rollback()
            raise RuntimeError("Internal server error during social authentication.")

    def refresh_access_token(self, refresh_token: str) -> Dict[str, Any]:
        """
        Refresh access token using a valid refresh token.

        :param refresh_token: Refresh token string
        :return: Dict with new access token and expiry
        :raises: ValueError if token invalid or expired
        """
        if not refresh_token:
            logger.warning("Token refresh failed: missing refresh token.")
            raise ValueError("Refresh token must be provided.")

        try:
            payload = self.token_manager.decode_token(refresh_token, verify_exp=True)
            if payload.get("type") != "refresh":
                logger.warning("Token refresh failed: token is not a refresh token.")
                raise ValueError("Invalid token type for refresh.")

            user_id = payload.get("sub")
            user = User.query.get(user_id)
            if not user or not user.is_active:
                logger.info(f"Token refresh failed: user not found or inactive for user_id {user_id}.")
                raise ValueError("Invalid refresh token.")

            if not self.gdpr_manager.has_valid_consent(user):
                logger.warning(f"Token refresh blocked: GDPR consent missing for user {user.email}.")
                raise PermissionError("User consent required for token refresh.")

            tokens = self._issue_tokens(user)
            logger.info(f"Access token refreshed for user {user.email}.")
            return {
                "access_token": tokens["access_token"],
                "refresh_token": tokens["refresh_token"],
                "token_expiry": tokens["expires_at"]
            }
        except (self.token_manager.TokenDecodeError, self.token_manager.TokenExpiredError) as e:
            logger.warning(f"Token refresh failed: {e}")
            raise ValueError("Invalid or expired refresh token.")
        except SQLAlchemyError as e:
            logger.error(f"Database error during token refresh: {e}")
            raise RuntimeError("Internal server error during token refresh.")

    def logout_user(self, user_id: int) -> None:
        """
        Invalidate user sessions or tokens on logout.

        :param user_id: User identifier
        """
        try:
            user = User.query.get(user_id)
            if not user:
                logger.info(f"Logout requested for non-existent user_id {user_id}. Ignored.")
                return

            # Implement token/session invalidation logic here.
            # For stateless JWT, this might involve blacklisting tokens or changing user token version.
            user.token_version = (user.token_version or 0) + 1
            user.updated_at = datetime.utcnow()
            db.session.commit()
            logger.info(f"User {user.email} logged out successfully. Token version incremented.")
        except SQLAlchemyError as e:
            logger.error(f"Database error during logout for user_id {user_id}: {e}")
            db.session.rollback()
            raise RuntimeError("Internal server error during logout.")

    def _issue_tokens(self, user: User) -> Dict[str, Any]:
        """
        Internal helper to issue access and refresh tokens for a user.

        :param user: User instance
        :return: Dict with access_token, refresh_token, expires_at
        """
        now = datetime.utcnow()
        access_exp = now + timedelta(minutes=self.token_expiry_minutes)
        refresh_exp = now + timedelta(days=self.refresh_token_expiry_days)

        access_payload = {
            "sub": user.user_id,
            "iat": int(now.timestamp()),
            "exp": int(access_exp.timestamp()),
            "type": "access",
            "token_version": user.token_version or 0
        }
        refresh_payload = {
            "sub": user.user_id,
            "iat": int(now.timestamp()),
            "exp": int(refresh_exp.timestamp()),
            "type": "refresh",
            "token_version": user.token_version or 0
        }

        access_token = self.token_manager.encode_token(access_payload)
        refresh_token = self.token_manager.encode_token(refresh_payload)

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": access_exp.isoformat() + "Z"
        }