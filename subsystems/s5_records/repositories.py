"""Database queries. Every function opens its own short session; callers never write SQL."""

from sqlmodel import func, select

from subsystems.s5_records.database import get_session
from subsystems.s5_records.models import ROLE_ADMIN, AuditLog, Chat, Document, Message, User, now


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
def get_user_by_username(username: str) -> User | None:
    """Find a user by username (case-insensitive)."""
    with get_session() as session:
        return session.exec(select(User).where(func.lower(User.username) == username.lower())).first()


def get_user(user_id: int) -> User | None:
    """Find a user by id."""
    with get_session() as session:
        return session.get(User, user_id)


def create_user(username: str, password_hash: str, role: str) -> User:
    """Add a new user account."""
    with get_session() as session:
        user = User(username=username, password_hash=password_hash, role=role)
        session.add(user)
        session.flush()
        session.refresh(user)
        return user


def list_users() -> list[User]:
    """Return all users, admins first, then alphabetically."""
    with get_session() as session:
        return list(session.exec(select(User).order_by(User.role != ROLE_ADMIN, User.username)))


def set_user_active(user_id: int, active: bool) -> None:
    """Activate or deactivate a user account."""
    with get_session() as session:
        user = session.get(User, user_id)
        if user:
            user.is_active = active


def set_password_hash(user_id: int, password_hash: str) -> None:
    """Replace a user's password hash (used for password resets)."""
    with get_session() as session:
        user = session.get(User, user_id)
        if user:
            user.password_hash = password_hash


def count_active_admins() -> int:
    """Count active admin accounts (the last one must never be deactivated)."""
    with get_session() as session:
        return session.exec(
            select(func.count()).select_from(User).where(User.role == ROLE_ADMIN, User.is_active)
        ).one()


def record_login(user_id: int) -> None:
    """Store the time of a successful login."""
    with get_session() as session:
        user = session.get(User, user_id)
        if user:
            user.last_login_at = now()


# ---------------------------------------------------------------------------
# Chats and messages
# ---------------------------------------------------------------------------
def create_chat(user_id: int, language: str = "English") -> Chat:
    """Start a new, empty chat for a user."""
    with get_session() as session:
        chat = Chat(user_id=user_id, language=language)
        session.add(chat)
        session.flush()
        session.refresh(chat)
        return chat


def list_chats(user_id: int) -> list[Chat]:
    """Return a user's chats, most recently used first."""
    with get_session() as session:
        return list(session.exec(select(Chat).where(Chat.user_id == user_id).order_by(Chat.updated_at.desc(), Chat.id.desc())))


def get_chat(chat_id: int, user_id: int) -> Chat | None:
    """Return a chat only if it belongs to this user (no one can open another user's chat)."""
    with get_session() as session:
        return session.exec(select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id)).first()


def update_chat(chat_id: int, user_id: int, *, title: str | None = None, template_id: str | None = None, language: str | None = None) -> None:
    """Change a chat's title, document type or language, and mark it as recently used."""
    with get_session() as session:
        chat = session.exec(select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id)).first()
        if not chat:
            return
        if title is not None:
            chat.title = title[:120]
        if template_id is not None:
            chat.template_id = template_id
        if language is not None:
            chat.language = language
        chat.updated_at = now()


def delete_chat(chat_id: int, user_id: int) -> bool:
    """Delete a chat and its messages; finalized documents stay, with their chat link cleared."""
    with get_session() as session:
        chat = session.exec(select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id)).first()
        if not chat:
            return False
        session.delete(chat)  # Messages go with it (ON DELETE CASCADE); documents keep (SET NULL).
        return True


def add_message(chat_id: int, role: str, content: str, document_md: str | None = None) -> Message:
    """Save one chat message (with the AI's document, for assistant turns) and mark the chat as recently used."""
    with get_session() as session:
        message = Message(chat_id=chat_id, role=role, content=content, document_md=document_md)
        session.add(message)
        chat = session.get(Chat, chat_id)
        if chat:
            chat.updated_at = now()
        session.flush()
        session.refresh(message)
        return message


def list_messages(chat_id: int) -> list[Message]:
    """Return a chat's messages in the order they were sent."""
    with get_session() as session:
        return list(session.exec(select(Message).where(Message.chat_id == chat_id).order_by(Message.id)))


def latest_ai_document(chat_id: int) -> str | None:
    """Return the most recent document the AI produced in this chat, if any."""
    with get_session() as session:
        return session.exec(
            select(Message.document_md)
            .where(Message.chat_id == chat_id, Message.document_md.is_not(None))
            .order_by(Message.id.desc())
        ).first()


def documents_for_chat(chat_id: int) -> list[Document]:
    """Return finalized documents created from a chat (used to warn before deleting it)."""
    with get_session() as session:
        return list(session.exec(select(Document).where(Document.chat_id == chat_id)))


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------
def log_action(user_id: int | None, action: str, target_type: str = "", target_id: int | None = None, detail: str = "") -> None:
    """Append an entry to the audit log."""
    with get_session() as session:
        session.add(AuditLog(user_id=user_id, action=action, target_type=target_type, target_id=target_id, detail=detail[:500]))


def recent_audit_entries(limit: int = 100) -> list[AuditLog]:
    """Return the newest audit entries first."""
    with get_session() as session:
        return list(session.exec(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)))
