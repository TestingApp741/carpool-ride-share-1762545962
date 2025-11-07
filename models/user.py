import uuid
import logging
from typing import Optional, Dict, Any
from datetime import datetime

from sqlalchemy import Column, String, Text, DateTime, func, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declarative_base, validates, Session

from werkzeug.security import generate_password_hash, check_password_hash

Base = declarative_base()
logger = logging.getLogger(__name__)


class User(Base):
    __tablename__ = "users"

    user_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, unique=True, nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=True)
    phone_number = Column(String(20), unique=True, index=True, nullable=True)
    password_hash = Column(Text, nullable=True)
    oauth_provider = Column(String(50), index=True, nullable=True)
    oauth_provider_id = Column(String(255), index=True, nullable=True)
    first_name = Column(String(100), nullable=True)
    last_name = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), nullable=True)

    __table_args__ = (
        Index("ix_users_email_oauth_provider_id", "email", "oauth_provider_id"),
    )

    def __repr__(self) -> str:
        return f"<User(user_id={self.user_id}, email={self.email}, oauth_provider={self.oauth_provider})>"

    @validates("email")
    def validate_email(self, key: str, address: Optional[str]) -> Optional[str]:
        if address is None:
            return None
        address = address.strip().lower()
        if "@" not in address or len(address) > 255:
            logger.warning(f"Invalid email address attempted: {address}")
            raise ValueError("Invalid email address format.")
        return address

    @validates("phone_number")
    def validate_phone_number(self, key: str, number: Optional[str]) -> Optional[str]:
        if number is None:
            return None
        number = number.strip()
        if not number.isdigit() and not (number.startswith("+") and number[1:].isdigit()):
            logger.warning(f"Invalid phone number attempted: {number}")
            raise ValueError("Phone number must contain only digits and optional leading '+'.")
        if len(number) > 20:
            logger.warning(f"Phone number too long: {number}")
            raise ValueError("Phone number exceeds maximum length of 20 characters.")
        return number

    def set_password(self, password: str) -> None:
        if not password or len(password) < 8:
            logger.warning("Attempted to set a password that is too short or empty.")
            raise ValueError("Password must be at least 8 characters long.")
        self.password_hash = generate_password_hash(password)
        logger.debug(f"Password hash set for user {self.user_id}")

    def check_password(self, password: str) -> bool:
        if not self.password_hash:
            logger.debug(f"No password hash set for user {self.user_id}")
            return False
        return check_password_hash(self.password_hash, password)

    @classmethod
    def create_user(
        cls,
        session: Session,
        email: Optional[str] = None,
        phone_number: Optional[str] = None,
        password: Optional[str] = None,
        oauth_provider: Optional[str] = None,
        oauth_provider_id: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
    ) -> "User":
        if not (email or phone_number or (oauth_provider and oauth_provider_id)):
            logger.error("User creation failed: missing authentication identifiers.")
            raise ValueError("Must provide email, phone number, or OAuth provider info to create a user.")

        user = cls(
            email=email,
            phone_number=phone_number,
            oauth_provider=oauth_provider,
            oauth_provider_id=oauth_provider_id,
            first_name=first_name,
            last_name=last_name,
        )

        if password:
            user.set_password(password)
        elif not oauth_provider:
            logger.error("User creation failed: password required for non-OAuth users.")
            raise ValueError("Password is required for users without OAuth provider.")

        session.add(user)
        try:
            session.commit()
            logger.info(f"User created with user_id={user.user_id}")
        except Exception as e:
            session.rollback()
            logger.error(f"Failed to create user: {e}")
            raise

        return user

    def update_profile(self, session: Session, **kwargs: Any) -> None:
        allowed_fields = {"email", "phone_number", "first_name", "last_name"}
        for key, value in kwargs.items():
            if key in allowed_fields:
                setattr(self, key, value)
            else:
                logger.warning(f"Attempted to update disallowed field '{key}' on user {self.user_id}")

        try:
            session.commit()
            logger.info(f"User profile updated for user_id={self.user_id}")
        except Exception as e:
            session.rollback()
            logger.error(f"Failed to update user profile: {e}")
            raise

    @classmethod
    def find_by_email(cls, session: Session, email: str) -> Optional["User"]:
        email = email.strip().lower()
        user = session.query(cls).filter(cls.email == email).one_or_none()
        logger.debug(f"find_by_email({email}) returned {user}")
        return user

    @classmethod
    def find_by_oauth(cls, session: Session, provider: str, provider_id: str) -> Optional["User"]:
        user = session.query(cls).filter(
            cls.oauth_provider == provider,
            cls.oauth_provider_id == provider_id,
        ).one_or_none()
        logger.debug(f"find_by_oauth({provider}, {provider_id}) returned {user}")
        return user

    @classmethod
    def find_by_user_id(cls, session: Session, user_id: uuid.UUID) -> Optional["User"]:
        user = session.query(cls).filter(cls.user_id == user_id).one_or_none()
        logger.debug(f"find_by_user_id({user_id}) returned {user}")
        return user

    def to_dict(self, include_sensitive: bool = False) -> Dict[str, Any]:
        data = {
            "user_id": str(self.user_id),
            "email": self.email,
            "phone_number": self.phone_number,
            "oauth_provider": self.oauth_provider,
            "oauth_provider_id": self.oauth_provider_id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_sensitive:
            data["password_hash"] = self.password_hash
        return data