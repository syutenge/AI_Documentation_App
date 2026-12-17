"""Database queries. Every function opens its own short session; callers never write SQL."""

from dataclasses import dataclass
from datetime import datetime

from sqlmodel import col, func, or_, select

from subsystems.s5_records.database import get_session
from subsystems.s5_records.models import EXAMPLE_EXCLUDED, EXAMPLE_SHARED
from subsystems.s5_records.models import (
    ROLE_ADMIN,
    ApiToken,
    AppSetting,
    AuditLog,
    Chat,
    CustomTemplate,
    ExampleDocument,
    Document,
    DocumentVersion,
    ExportFile,
    Message,
    User,
    now,
)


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


def create_user(username: str, password_hash: str, role: str, must_change_password: bool = False) -> User:
    """Add a new user account."""
    with get_session() as session:
        user = User(username=username, password_hash=password_hash, role=role, must_change_password=must_change_password)
        session.add(user)
        session.flush()
        session.refresh(user)
        return user


def list_users() -> list[User]:
    """Return all users, admins first, then alphabetically."""
    with get_session() as session:
        return list(session.exec(select(User).order_by(User.role != ROLE_ADMIN, User.username)))


def set_user_active(user_id: int, active: bool) -> None:
    """Activate or deactivate a user account; this also ends all of the user's open sessions."""
    with get_session() as session:
        user = session.get(User, user_id)
        if user:
            user.is_active = active
            user.session_version += 1


def set_password_hash(user_id: int, password_hash: str, must_change_password: bool = False) -> int:
    """Replace a user's password hash and end their open sessions; return the new session version."""
    with get_session() as session:
        user = session.get(User, user_id)
        if not user:
            return 0
        user.password_hash = password_hash
        user.must_change_password = must_change_password
        user.session_version += 1
        return user.session_version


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
def create_chat(user_id: int, language: str = "English", title: str | None = None,
                template_id: str | None = None, continues_document_id: int | None = None) -> Chat:
    """Start a new chat for a user (optionally continuing a finalized document)."""
    with get_session() as session:
        chat = Chat(user_id=user_id, language=language, template_id=template_id,
                    continues_document_id=continues_document_id)
        if title:
            chat.title = title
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


def latest_ai_document(chat_id: int, roles: tuple[str, ...] = ("assistant", "note")) -> str | None:
    """Return the most recent document stored with a message of these roles in this chat, if any.

    "assistant" messages hold the AI's drafts; "note" messages can hold a finalized version the user
    started a new version from.
    """
    with get_session() as session:
        return session.exec(
            select(Message.document_md)
            .where(Message.chat_id == chat_id, Message.document_md.is_not(None), col(Message.role).in_(roles))
            .order_by(Message.id.desc())
        ).first()


def documents_for_chat(chat_id: int) -> list[Document]:
    """Return finalized documents created from a chat, oldest first."""
    with get_session() as session:
        return list(session.exec(select(Document).where(Document.chat_id == chat_id).order_by(Document.id)))


def get_document(document_id: int) -> Document | None:
    """Return a finalized document by id."""
    with get_session() as session:
        return session.get(Document, document_id)


def latest_version_no(document_id: int) -> int:
    """Return the highest version number of a document (0 if it has none yet)."""
    with get_session() as session:
        value = session.exec(
            select(func.max(DocumentVersion.version_no)).where(DocumentVersion.document_id == document_id)
        ).one()
        return value or 0


def versions_for_document(document_id: int) -> list[DocumentVersion]:
    """Return every version of a document, newest first."""
    with get_session() as session:
        return list(session.exec(
            select(DocumentVersion).where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_no.desc())
        ))


def export_files_for_version(version_id: int) -> list[ExportFile]:
    """Return the DOCX/PDF files produced for a version."""
    with get_session() as session:
        return list(session.exec(select(ExportFile).where(ExportFile.version_id == version_id).order_by(ExportFile.id)))


def save_finalized(
    *,
    user_id: int,
    chat_id: int | None,
    document_id: int | None,
    template_id: str,
    title: str,
    company: str,
    topic: str,
    language: str,
    content_md: str,
    version_no: int,
    files: list[tuple[str, str, str]],
) -> tuple[Document, DocumentVersion]:
    """Save a finalized version and its files in one transaction: all of it is stored, or none of it.

    document_id=None creates a new document; otherwise the version is added to that document.
    files holds (format, path relative to the exports folder, sha256) for each exported file.
    """
    with get_session() as session:
        if document_id is None:
            document = Document(user_id=user_id, chat_id=chat_id, template_id=template_id, title=title,
                                company=company, topic=topic, language=language)
            session.add(document)
            session.flush()  # Assigns document.id.
        else:
            document = session.get(Document, document_id)
        version = DocumentVersion(document_id=document.id, version_no=version_no, content_md=content_md, created_by=user_id)
        session.add(version)
        session.flush()
        for file_format, path, digest in files:
            session.add(ExportFile(version_id=version.id, format=file_format, file_path=path, sha256=digest))
        session.add(AuditLog(user_id=user_id, action="document_finalized", target_type="document",
                             target_id=document.id, detail=f"v{version_no}: {title}"[:500]))
        return document, version


@dataclass(frozen=True)
class DocumentFilters:
    """Filters for the admin document library. Empty values mean 'any'."""

    search: str = ""  # Matches title, company or topic.
    template_id: str = ""
    company: str = ""
    author_id: int | None = None
    language: str = ""
    date_from: datetime | None = None
    date_to: datetime | None = None  # Exclusive upper bound.


@dataclass(frozen=True)
class DocumentListing:
    """One row of the library: the document, its author's name, and version information."""

    document: Document
    author: str
    version_count: int
    latest_version_at: datetime


def _escape_like(text: str) -> str:
    """Escape % and _ so a search for '50%' means the text '50%', not a wildcard."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_documents(filters: DocumentFilters, limit: int = 500) -> list[DocumentListing]:
    """Return finalized documents matching the filters, newest first (admin library)."""
    versions = (
        select(DocumentVersion.document_id, func.count(DocumentVersion.id).label("n"),
               func.max(DocumentVersion.created_at).label("latest"))
        .group_by(DocumentVersion.document_id)
        .subquery()
    )
    query = (
        select(Document, User.username, versions.c.n, versions.c.latest)
        .join(User, User.id == Document.user_id)
        .join(versions, versions.c.document_id == Document.id)
    )
    if filters.search.strip():
        pattern = f"%{_escape_like(filters.search.strip())}%"
        query = query.where(or_(*(col(c).ilike(pattern, escape="\\") for c in (Document.title, Document.company, Document.topic))))
    if filters.company.strip():
        query = query.where(col(Document.company).ilike(f"%{_escape_like(filters.company.strip())}%", escape="\\"))
    if filters.template_id:
        query = query.where(Document.template_id == filters.template_id)
    if filters.author_id is not None:
        query = query.where(Document.user_id == filters.author_id)
    if filters.language:
        query = query.where(Document.language == filters.language)
    if filters.date_from is not None:
        query = query.where(Document.created_at >= filters.date_from)
    if filters.date_to is not None:
        query = query.where(Document.created_at < filters.date_to)
    query = query.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit)
    with get_session() as session:
        return [DocumentListing(doc, author, count, latest) for doc, author, count, latest in session.exec(query)]


@dataclass(frozen=True)
class DocumentFact:
    """The few details of a finalized document the dashboard counts."""

    created_at: datetime
    template_id: str
    user_id: int
    language: str


def document_facts() -> list[DocumentFact]:
    """Return when, what type, by whom and in which language every finalized document was made."""
    with get_session() as session:
        rows = session.exec(select(Document.created_at, Document.template_id, Document.user_id, Document.language))
        return [DocumentFact(*row) for row in rows]


def count_versions() -> int:
    """Return how many finalized versions exist in total."""
    with get_session() as session:
        return session.exec(select(func.count(DocumentVersion.id))).one()


def distinct_companies() -> list[str]:
    """Return every company named on a finalized document, for the filter list."""
    with get_session() as session:
        rows = session.exec(select(Document.company).where(Document.company != "").distinct().order_by(Document.company))
        return list(rows)


def get_version(version_id: int) -> DocumentVersion | None:
    """Return one document version by id."""
    with get_session() as session:
        return session.get(DocumentVersion, version_id)


def get_export_file(file_id: int) -> ExportFile | None:
    """Return one exported file record by id."""
    with get_session() as session:
        return session.get(ExportFile, file_id)


# ---------------------------------------------------------------------------
# Writing examples (RAG)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ExampleRow:
    """The latest version of a finalized document that may serve as a writing example."""

    document_id: int
    title: str
    template_id: str
    language: str
    version_no: int
    content_md: str


def example_statuses() -> dict[int, str]:
    """Return document id -> 'shared' or 'excluded' for every document an admin has marked."""
    with get_session() as session:
        return {row.document_id: row.status for row in session.exec(select(ExampleDocument))}


def set_example_status(document_id: int, status: str | None, user_id: int | None) -> None:
    """Mark a document as shared or excluded, or (status None) return it to the default."""
    with get_session() as session:
        row = session.get(ExampleDocument, document_id)
        if status is None:
            if row is not None:
                session.delete(row)
        elif row is None:
            session.add(ExampleDocument(document_id=document_id, status=status, updated_by=user_id))
        else:
            row.status, row.updated_at, row.updated_by = status, now(), user_id


def example_candidates(user_id: int, limit: int = 300) -> list[ExampleRow]:
    """Latest versions of the user's own documents and shared ones, newest first, never excluded ones."""
    latest = (
        select(DocumentVersion.document_id, func.max(DocumentVersion.version_no).label("latest_no"))
        .group_by(DocumentVersion.document_id).subquery()
    )
    query = (
        select(Document, DocumentVersion, ExampleDocument.status)
        .join(latest, latest.c.document_id == Document.id)
        .join(DocumentVersion, (DocumentVersion.document_id == Document.id)
              & (DocumentVersion.version_no == latest.c.latest_no))
        .join(ExampleDocument, ExampleDocument.document_id == Document.id, isouter=True)
        .where(or_(ExampleDocument.status.is_(None), ExampleDocument.status != EXAMPLE_EXCLUDED))
        .where(or_(Document.user_id == user_id, ExampleDocument.status == EXAMPLE_SHARED))
        .order_by(Document.id.desc())
        .limit(limit)
    )
    with get_session() as session:
        return [ExampleRow(d.id, d.title, d.template_id, d.language, v.version_no, v.content_md)
                for d, v, _ in session.exec(query)]


# ---------------------------------------------------------------------------
# Custom templates
# ---------------------------------------------------------------------------
def list_custom_templates() -> list[CustomTemplate]:
    """Every template an admin has created, active or not, oldest first."""
    with get_session() as session:
        return list(session.exec(select(CustomTemplate).order_by(CustomTemplate.created_at)))


def get_custom_template(template_id: str) -> CustomTemplate | None:
    """One admin-created template by id."""
    with get_session() as session:
        return session.get(CustomTemplate, template_id)


def save_custom_template(template: CustomTemplate) -> CustomTemplate:
    """Create or update an admin-created template."""
    with get_session() as session:
        existing = session.get(CustomTemplate, template.id)
        if existing is None:
            session.add(template)
            session.flush()
            session.refresh(template)
            return template
        for column in ("name", "category", "description", "instructions", "headings", "ready_when",
                       "name_chinese", "name_malay", "sample_text", "is_active"):
            setattr(existing, column, getattr(template, column))
        existing.updated_at = now()
        session.flush()
        session.refresh(existing)
        return existing


# ---------------------------------------------------------------------------
# App settings
# ---------------------------------------------------------------------------
def get_settings() -> dict[str, str]:
    """Return every setting an admin has saved, as key -> value."""
    with get_session() as session:
        return {row.key: row.value for row in session.exec(select(AppSetting))}


def save_settings(values: dict[str, str], user_id: int | None) -> None:
    """Create or update several settings in one transaction."""
    with get_session() as session:
        for key, value in values.items():
            row = session.get(AppSetting, key)
            if row is None:
                session.add(AppSetting(key=key, value=value, updated_by=user_id))
            else:
                row.value, row.updated_at, row.updated_by = value, now(), user_id


# ---------------------------------------------------------------------------
# API tokens
# ---------------------------------------------------------------------------
def create_api_token(user_id: int, token_hash: str, session_version: int, expires_at: datetime) -> ApiToken:
    """Store the fingerprint of a newly issued API token."""
    with get_session() as session:
        token = ApiToken(user_id=user_id, token_hash=token_hash, session_version=session_version, expires_at=expires_at)
        session.add(token)
        session.flush()
        session.refresh(token)
        return token


def get_api_token(token_hash: str) -> ApiToken | None:
    """Find an API token by its fingerprint."""
    with get_session() as session:
        return session.exec(select(ApiToken).where(ApiToken.token_hash == token_hash)).first()


def mark_api_token_used(token_id: int) -> None:
    """Record when an API token was last used."""
    with get_session() as session:
        token = session.get(ApiToken, token_id)
        if token:
            token.last_used_at = now()


def revoke_api_token(token_id: int) -> None:
    """End an API token before it expires."""
    with get_session() as session:
        token = session.get(ApiToken, token_id)
        if token and token.revoked_at is None:
            token.revoked_at = now()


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
