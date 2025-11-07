import uuid
from datetime import datetime

from sqlalchemy import Column, String, DateTime, Boolean, ForeignKey, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship, validates, Session

from app import db
from models.user import User


class ChatMessage(db.Model):
    __tablename__ = 'chat_messages'

    message_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, unique=True, nullable=False)
    sender_id = Column(UUID(as_uuid=True), ForeignKey('users.user_id', ondelete='CASCADE'), nullable=False, index=True)
    receiver_id = Column(UUID(as_uuid=True), ForeignKey('users.user_id', ondelete='CASCADE'), nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), nullable=False, default=datetime.utcnow, index=True)
    message_content = Column(String, nullable=False)
    read_status = Column(Boolean, nullable=False, default=False)

    sender = relationship('User', foreign_keys=[sender_id], backref='sent_messages', lazy='joined')
    receiver = relationship('User', foreign_keys=[receiver_id], backref='received_messages', lazy='joined')

    __table_args__ = (
        Index('ix_chat_messages_sender_receiver_timestamp', 'sender_id', 'receiver_id', 'timestamp'),
    )

    def __init__(self, sender_id: uuid.UUID, receiver_id: uuid.UUID, message_content: str, read_status: bool = False):
        self.sender_id = sender_id
        self.receiver_id = receiver_id
        self.message_content = message_content
        self.read_status = read_status
        self.timestamp = datetime.utcnow()

    @validates('message_content')
    def validate_message_content(self, key, content):
        if not content or not content.strip():
            raise ValueError("Message content cannot be empty or whitespace")
        if len(content) > 2000:
            raise ValueError("Message content exceeds maximum length of 2000 characters")
        return content.strip()

    @validates('read_status')
    def validate_read_status(self, key, status):
        if not isinstance(status, bool):
            raise ValueError("Read status must be a boolean value")
        return status

    def mark_as_read(self, session: Session):
        if not self.read_status:
            self.read_status = True
            try:
                session.add(self)
                session.commit()
            except Exception as e:
                session.rollback()
                raise e

    @classmethod
    def get_conversation(cls, session: Session, user1_id: uuid.UUID, user2_id: uuid.UUID, limit: int = 50, offset: int = 0):
        """
        Retrieve paginated chat messages between two users ordered by timestamp ascending.
        """
        if limit <= 0 or limit > 100:
            limit = 50  # enforce sensible limits

        query = session.query(cls).filter(
            ((cls.sender_id == user1_id) & (cls.receiver_id == user2_id)) |
            ((cls.sender_id == user2_id) & (cls.receiver_id == user1_id))
        ).order_by(cls.timestamp.asc()).limit(limit).offset(offset)

        return query.all()

    def to_dict(self):
        return {
            'message_id': str(self.message_id),
            'sender_id': str(self.sender_id),
            'receiver_id': str(self.receiver_id),
            'timestamp': self.timestamp.isoformat(),
            'message_content': self.message_content,
            'read_status': self.read_status,
        }