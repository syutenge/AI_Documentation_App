"""Chat services: create, list, open and delete chats, and save each turn. Users only ever see their own chats."""

from dataclasses import dataclass

from core.errors import NotFoundError
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s3_ai.provider import Message
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import Chat
from subsystems.s5_records.privacy import mask_nric

ROLE_USER_MESSAGE = "user"
ROLE_ASSISTANT_MESSAGE = "assistant"
# Notes from the app itself ("Saved as version 2", "Stopped"): shown in the chat, never sent to the AI.
ROLE_NOTE_MESSAGE = "note"


@dataclass(frozen=True)
class ChatSummary:
    """A chat as listed in the sidebar."""

    id: int
    title: str
    template_id: str | None
    language: str
    updated_at: str


@dataclass(frozen=True)
class ChatMessage:
    """One message as shown in the chat panel."""

    role: str
    content: str
    created_at: str


def _summary(chat: Chat) -> ChatSummary:
    """Convert a database chat into the shape the interface uses."""
    return ChatSummary(chat.id, chat.title, chat.template_id, chat.language, f"{chat.updated_at.astimezone():%d %b %H:%M}")  # Stored as UTC; shown in local time.


def _owned_chat(user: CurrentUser, chat_id: int) -> Chat:
    """Return the chat if this user owns it, otherwise raise (admins cannot open other users' chats)."""
    chat = repo.get_chat(chat_id, user.id)
    if chat is None:
        raise NotFoundError("That chat does not exist or is not yours.")
    return chat


def start_chat(user: CurrentUser, language: str = "English") -> ChatSummary:
    """Create a new, empty chat (the blank page)."""
    return _summary(repo.create_chat(user.id, language))


def list_my_chats(user: CurrentUser) -> list[ChatSummary]:
    """List the user's own chats, most recent first."""
    return [_summary(c) for c in repo.list_chats(user.id)]


def open_chat(user: CurrentUser, chat_id: int) -> tuple[ChatSummary, list[ChatMessage]]:
    """Return a chat and its messages, if the user owns it."""
    chat = _owned_chat(user, chat_id)
    messages = [ChatMessage(m.role, m.content, f"{m.created_at.astimezone():%H:%M}") for m in repo.list_messages(chat.id)]
    return _summary(chat), messages


def history_for_ai(user: CurrentUser, chat_id: int) -> list[Message]:
    """Return the chat's messages in the format the AI expects."""
    _owned_chat(user, chat_id)
    return [{"role": m.role, "content": m.content} for m in repo.list_messages(chat_id) if m.role != ROLE_NOTE_MESSAGE]


def save_turn(user: CurrentUser, chat_id: int, user_message: str | None, assistant_reply: str,
              document_md: str | None = None, title: str | None = None, template_id: str | None = None,
              note: bool = False) -> None:
    """Store one turn (NRICs masked) and update the chat's title/type. user_message is None for a regenerate.

    note=True stores the reply as an app note (shown in the chat, left out of what the AI sees).
    """
    _owned_chat(user, chat_id)
    if user_message:
        repo.add_message(chat_id, ROLE_USER_MESSAGE, mask_nric(user_message))
    if assistant_reply:
        masked_doc = mask_nric(document_md) if document_md else None
        role = ROLE_NOTE_MESSAGE if note else ROLE_ASSISTANT_MESSAGE
        repo.add_message(chat_id, role, mask_nric(assistant_reply), masked_doc)
    if title or template_id:
        repo.update_chat(chat_id, user.id, title=title or None, template_id=template_id)


def latest_document(user: CurrentUser, chat_id: int) -> str | None:
    """Return the chat's latest document: the AI's last draft, or the finalized version it started from."""
    _owned_chat(user, chat_id)
    return repo.latest_ai_document(chat_id)


def latest_ai_draft(user: CurrentUser, chat_id: int) -> str | None:
    """Return the last document the AI itself wrote in this chat (its lines are not the user's words)."""
    _owned_chat(user, chat_id)
    return repo.latest_ai_document(chat_id, roles=(ROLE_ASSISTANT_MESSAGE,))


def approved_document(user: CurrentUser, chat_id: int) -> str | None:
    """Return the finalized version this chat started from, if any: the user approved everything in it."""
    _owned_chat(user, chat_id)
    return repo.latest_ai_document(chat_id, roles=(ROLE_NOTE_MESSAGE,))


def set_chat_language(user: CurrentUser, chat_id: int, language: str) -> None:
    """Change the language the chat's document is written in."""
    _owned_chat(user, chat_id)
    repo.update_chat(chat_id, user.id, language=language)


def finalized_count(user: CurrentUser, chat_id: int) -> int:
    """How many finalized documents came from this chat (they survive deletion)."""
    _owned_chat(user, chat_id)
    return len(repo.documents_for_chat(chat_id))


def delete_my_chat(user: CurrentUser, chat_id: int) -> None:
    """Delete the chat history. Finalized documents are kept for the records."""
    _owned_chat(user, chat_id)
    repo.delete_chat(chat_id, user.id)
    repo.log_action(user.id, "chat_deleted", "chat", chat_id)
