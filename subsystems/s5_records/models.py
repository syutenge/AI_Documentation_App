"""Database tables. Times are stored timezone-aware, in the server's local time (Singapore)."""

from datetime import datetime

from sqlmodel import Field, SQLModel

ROLE_USER = "user"
ROLE_ADMIN = "admin"


def now() -> datetime:
    """Return the current local time (with timezone, no microseconds), used as the default for timestamps."""
    return datetime.now().astimezone().replace(microsecond=0)


class User(SQLModel, table=True):
    """A login account. Accounts are deactivated, never deleted, so documents keep their author."""

    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(unique=True, index=True)
    password_hash: str
    role: str = Field(default=ROLE_USER)  # "user" or "admin"
    is_active: bool = Field(default=True)
    created_at: datetime = Field(default_factory=now)
    last_login_at: datetime | None = None
    # Raised when the password changes or the account is deactivated: every open session with an
    # older number is logged out.
    session_version: int = Field(default=0)
    # Set for accounts created or reset by an admin: the user must choose their own password first.
    must_change_password: bool = Field(default=False)


class Chat(SQLModel, table=True):
    """One conversation, which produces one document."""

    __tablename__ = "chats"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    title: str = Field(default="New document")
    template_id: str | None = None
    language: str = Field(default="English")
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)
    # Set when the chat was opened from "My documents" to make a new version of a finalized document.
    continues_document_id: int | None = None


class Message(SQLModel, table=True):
    """One chat message. Deleted together with its chat."""

    __tablename__ = "messages"

    id: int | None = Field(default=None, primary_key=True)
    chat_id: int = Field(foreign_key="chats.id", index=True, ondelete="CASCADE")
    role: str  # "user" or "assistant"
    content: str
    # For assistant messages: the document the AI produced in that turn (lets a draft be rebuilt).
    document_md: str | None = None
    created_at: datetime = Field(default_factory=now)


class Document(SQLModel, table=True):
    """A finalized document. Its details cannot be changed or deleted (enforced by database triggers)."""

    __tablename__ = "documents"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    # Kept when the chat is deleted: the link is simply cleared.
    chat_id: int | None = Field(default=None, foreign_key="chats.id", ondelete="SET NULL")
    template_id: str
    title: str
    company: str = ""
    topic: str = ""
    language: str = "English"
    created_at: datetime = Field(default_factory=now, index=True)


class DocumentVersion(SQLModel, table=True):
    """One finalized version of a document. Finalizing again adds a new version; old ones never change."""

    __tablename__ = "document_versions"

    id: int | None = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key="documents.id", index=True)
    version_no: int
    content_md: str
    created_by: int = Field(foreign_key="users.id")
    created_at: datetime = Field(default_factory=now)


class ExportFile(SQLModel, table=True):
    """A DOCX or PDF file produced from a document version."""

    __tablename__ = "export_files"

    id: int | None = Field(default=None, primary_key=True)
    version_id: int = Field(foreign_key="document_versions.id", index=True)
    format: str  # "docx" or "pdf"
    file_path: str  # Relative to the exports folder.
    sha256: str
    created_at: datetime = Field(default_factory=now)


EXAMPLE_SHARED = "shared"  # Any user's AI may use it as a writing example.
EXAMPLE_EXCLUDED = "excluded"  # Never used as an example, not even for its author.


class ExampleDocument(SQLModel, table=True):
    """An admin's choice about using a finalized document as a writing example (RAG).

    Kept apart from the document itself, which cannot be changed. Without a row here, a document is
    used only as an example for its own author.
    """

    __tablename__ = "example_documents"

    document_id: int = Field(primary_key=True, foreign_key="documents.id")
    status: str  # EXAMPLE_SHARED or EXAMPLE_EXCLUDED
    updated_at: datetime = Field(default_factory=now)
    updated_by: int | None = Field(default=None, foreign_key="users.id")


class CustomTemplate(SQLModel, table=True):
    """A document type an admin created in the app (built-in types live in code, in the template catalog).

    Never deleted, because finalized documents refer to it by id: it is switched off instead.
    """

    __tablename__ = "custom_templates"

    id: str = Field(primary_key=True)  # "custom_<name>", fixed once created.
    name: str = Field(index=True)
    category: str
    description: str
    instructions: str
    headings: str = ""  # One required section heading per line.
    ready_when: str = ""
    name_chinese: str = ""
    name_malay: str = ""
    # Text of a sample document the template was made from: new drafts follow its layout (never its facts).
    sample_text: str = ""
    is_active: bool = True
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class AppSetting(SQLModel, table=True):
    """One setting an admin can change in the app (organisation name, logo, header alignment...)."""

    __tablename__ = "app_settings"

    key: str = Field(primary_key=True)
    value: str
    updated_at: datetime = Field(default_factory=now)
    updated_by: int | None = Field(default=None, foreign_key="users.id")


class ApiToken(SQLModel, table=True):
    """A login for the REST API. Only a SHA-256 fingerprint of the token is stored, never the token itself."""

    __tablename__ = "api_tokens"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    token_hash: str = Field(unique=True, index=True)
    # The account's session version when issued: a password change or deactivation ends the token too.
    session_version: int = 0
    created_at: datetime = Field(default_factory=now)
    expires_at: datetime
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None


class AuditLog(SQLModel, table=True):
    """A record of an important action (login, user created, chat deleted, document finalized)."""

    __tablename__ = "audit_log"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(default=None, foreign_key="users.id")
    action: str
    target_type: str = ""
    target_id: int | None = None
    detail: str = ""
    created_at: datetime = Field(default_factory=now, index=True)
