"""REST API (/api/v1): a second front end on the same gateway (S2) services the web interface uses.

Other programs (a script, an intranet page, a Teams bot) can generate documents and read the
finalized records with it. It follows the same rules as the website:
- log in with a username and password to get a token; send it as "Authorization: Bearer <token>"
- users see only their own finalized documents; admins see everyone's
- records are read-only: there are no endpoints that change or delete them
- chats are never exposed
Interactive documentation is served at /api/docs.
"""

import asyncio
import logging
from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from core.errors import (
    AIUnavailableError,
    AuthError,
    ExportError,
    GrimoireError,
    NotFoundError,
    PermissionDeniedError,
)
from subsystems.s2_gateway import admin, records
from subsystems.s2_gateway.auth import CurrentUser, issue_api_token, revoke_api_token, user_for_api_token
from subsystems.s2_gateway.orchestrator import (
    MAX_REQUEST_CHARS,
    SUPPORTED_LANGUAGES,
    ErrorEvent,
    ResultEvent,
    generate,
    system_status,
)
from subsystems.s2_gateway import templates as template_service

logger = logging.getLogger("grimoire.api")

API_VERSION = "1.0"
MAX_DOCUMENT_CHARS = 60_000  # A long report; anything bigger would not fit the model's memory anyway.
MAX_GENERATIONS_AT_ONCE = 1  # One laptop GPU: further requests wait their turn by retrying (HTTP 429).
LIST_LIMIT = 500

bearer = HTTPBearer(auto_error=False, description="The token from POST /api/v1/auth/token")


# ---------------------------------------------------------------------------
# Request and response shapes (these also produce the /api/docs page)
# ---------------------------------------------------------------------------
class TokenRequest(BaseModel):
    """Username and password, as on the login page."""

    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class TokenResponse(BaseModel):
    """A token to send with every other request."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime


class Health(BaseModel):
    """Whether the service and its AI model are ready. Needs no token."""

    status: Literal["ok"]
    ai_ready: bool
    api_version: str


class Me(BaseModel):
    """The account the token belongs to."""

    username: str
    role: str


class TemplateOut(BaseModel):
    """A document type Grimoire can write."""

    id: str
    name: str
    category: str
    description: str


class GenerateRequest(BaseModel):
    """Ask for a new document, or send an existing one with a change to make."""

    message: str = Field(min_length=1, max_length=MAX_REQUEST_CHARS, examples=[
        "Minutes: budget meeting 3pm today with Tan (chair) and Priya. Budget of SGD 15,000 approved. "
        "Priya to chase the vendor by Friday."])
    document: str = Field("", max_length=MAX_DOCUMENT_CHARS, description="Current document (Markdown) to revise; empty for a new one.")
    template_id: str | None = Field(None, description="Document type id from GET /templates; leave empty to let the AI choose.")
    language: Literal["English", "Chinese (Simplified)", "Tamil", "Bahasa Melayu"] = "English"


class ReviewIssueOut(BaseModel):
    """A problem the AI reviewer found."""

    severity: str
    problem: str
    suggestion: str


class GenerateResponse(BaseModel):
    """The AI's reply and the document. Nothing is saved: finalizing happens in the web interface."""

    reply: str
    document: str
    template_id: str
    title: str
    needs_input: bool
    questions: list[str]
    placeholders: list[str]
    unresolved_problems: list[str]
    review_issues: list[ReviewIssueOut]
    review_summary: str
    warnings: list[str]
    references: list[str] = Field(description="Finalized documents whose layout was followed (RAG).")


class DocumentOut(BaseModel):
    """A finalized document."""

    id: int
    title: str
    type: str
    company: str
    topic: str
    language: str
    author: str
    finalized: str
    versions: int
    latest_version: str


class FileOut(BaseModel):
    """A downloadable file (GET /files/{id})."""

    id: int
    format: str


class VersionOut(BaseModel):
    """One version of a finalized document."""

    id: int
    version_no: int
    created: str
    author: str
    files: list[FileOut]


class VersionTextOut(BaseModel):
    """The full text of one version, in Markdown."""

    id: int
    document_id: int
    version_no: int
    created: str
    content_md: str


class Problem(BaseModel):
    """Every error has this shape; 'detail' is safe to show to a person."""

    detail: str


ERRORS = {code: {"model": Problem} for code in (400, 401, 403, 404, 409, 422, 429, 503)}


# ---------------------------------------------------------------------------
# Login and errors
# ---------------------------------------------------------------------------
def current_api_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> CurrentUser:
    """Return the user the Bearer token belongs to, or answer 401."""
    user = user_for_api_token(credentials.credentials) if credentials else None
    if user is None:
        raise ApiProblem(401, "Missing, expired or revoked token. Get a new one from POST /api/v1/auth/token.")
    return user


class ApiProblem(Exception):
    """An HTTP error with a message safe to show."""

    def __init__(self, status: int, detail: str):
        """Store the HTTP status and message."""
        super().__init__(detail)
        self.status, self.detail = status, detail


def _status_for(error: GrimoireError) -> int:
    """Pick the HTTP status for one of Grimoire's errors."""
    if isinstance(error, NotFoundError):
        return 404
    if isinstance(error, PermissionDeniedError):
        return 403
    if isinstance(error, AIUnavailableError):
        return 503
    if isinstance(error, ExportError):
        return 409  # The record exists, but its file is missing or was changed on disk.
    if isinstance(error, AuthError):
        return 400  # Refused input, such as a date in the wrong format.
    return 500


# ---------------------------------------------------------------------------
# The API
# ---------------------------------------------------------------------------
def create_api() -> FastAPI:
    """Build the API application; main.py mounts it at /api."""
    api = FastAPI(
        title="Grimoire API",
        version=API_VERSION,
        description="Generate office documents with the local AI and read finalized records. "
                    "Start with **POST /v1/auth/token**, then press **Authorize** and paste the token.",
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    busy = asyncio.Semaphore(MAX_GENERATIONS_AT_ONCE)

    @api.exception_handler(ApiProblem)
    async def _problem(_: Request, error: ApiProblem) -> JSONResponse:
        """Turn an ApiProblem into a JSON error."""
        headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
        return JSONResponse({"detail": error.detail}, status_code=error.status, headers=headers)

    @api.exception_handler(GrimoireError)
    async def _grimoire(_: Request, error: GrimoireError) -> JSONResponse:
        """Turn one of Grimoire's errors into a JSON error with the right status."""
        status = _status_for(error)
        if status == 500:
            logger.warning("API error: %s | %s", error.user_message, error.detail)
        return JSONResponse({"detail": error.user_message}, status_code=status)

    @api.exception_handler(Exception)
    async def _unexpected(_: Request, error: Exception) -> JSONResponse:
        """Never show internal details: log them and answer with a plain message."""
        logger.exception("Unexpected API error")
        return JSONResponse({"detail": "Something unexpected went wrong. Please try again."}, status_code=500)

    # ---------------------------------------------------------------- service
    @api.get("/v1/health", response_model=Health, tags=["service"])
    async def health() -> Health:
        """Check that Grimoire is running and whether the AI model is ready."""
        status = await asyncio.to_thread(system_status)
        return Health(status="ok", ai_ready=status.ai_ok, api_version=API_VERSION)

    @api.post("/v1/auth/token", response_model=TokenResponse, responses=ERRORS, tags=["login"])
    async def get_token(body: TokenRequest, request: Request) -> TokenResponse:
        """Log in. Wrong passwords count towards the same lockout as the login page."""
        ip = request.client.host if request.client else "unknown"
        try:
            issued = await asyncio.to_thread(issue_api_token, body.username, body.password, ip)
        except PermissionDeniedError as error:
            raise ApiProblem(403, error.user_message) from error
        except AuthError as error:
            raise ApiProblem(401, error.user_message) from error
        return TokenResponse(access_token=issued.token, expires_at=issued.expires_at)

    @api.delete("/v1/auth/token", status_code=204, responses=ERRORS, tags=["login"])
    async def delete_token(user: CurrentUser = Depends(current_api_user),
                           credentials: HTTPAuthorizationCredentials = Depends(bearer)) -> None:
        """Log out: the token stops working immediately."""
        await asyncio.to_thread(revoke_api_token, credentials.credentials)

    @api.get("/v1/me", response_model=Me, responses=ERRORS, tags=["login"])
    async def me(user: CurrentUser = Depends(current_api_user)) -> Me:
        """Show which account the token belongs to."""
        return Me(username=user.username, role=user.role)

    # ---------------------------------------------------------------- AI
    @api.get("/v1/templates", response_model=list[TemplateOut], responses=ERRORS, tags=["documents"])
    async def templates(user: CurrentUser = Depends(current_api_user)) -> list[TemplateOut]:
        """List the document types Grimoire can write."""
        return [TemplateOut(id=t.id, name=t.name, category=t.category, description=t.description) for t in template_service.active_templates()]

    @api.post("/v1/generate", response_model=GenerateResponse, responses=ERRORS, tags=["documents"])
    async def generate_document(body: GenerateRequest, user: CurrentUser = Depends(current_api_user)) -> GenerateResponse:
        """Write or revise a document with the full loop: plan, draft, check, fix and review.

        Takes 10-60 seconds. Nothing is stored; to keep a document, finalize it in the web interface.
        Only one document is generated at a time; a second request gets 429 and should retry shortly.
        """
        if body.template_id and not template_service.is_active(body.template_id):
            raise ApiProblem(400, f"Unknown template_id '{body.template_id}'. See GET /api/v1/templates.")
        if busy.locked():
            raise ApiProblem(429, "Grimoire is writing another document. Please try again in a minute.")
        async with busy:
            result: ResultEvent | None = None
            async for event in generate(body.message, None, body.document, body.template_id,
                                        body.language if body.language in SUPPORTED_LANGUAGES else "English", user=user):
                if isinstance(event, ErrorEvent):
                    raise ApiProblem(503, event.message)
                if isinstance(event, ResultEvent):
                    result = event
        if result is None:
            raise ApiProblem(503, "The AI did not return a document. Please try again.")
        logger.info("API generation by user %s: %s", user.id, result.template_id)
        return GenerateResponse(
            reply=result.reply, document=result.document, template_id=result.template_id, title=result.title,
            needs_input=result.needs_input, questions=result.questions, placeholders=result.placeholders,
            unresolved_problems=result.unresolved_problems,
            review_issues=[ReviewIssueOut(severity=i.severity, problem=i.problem, suggestion=i.suggestion)
                           for i in result.review_issues],
            review_summary=result.review_summary, warnings=result.warnings, references=result.references,
        )

    # ---------------------------------------------------------------- records (read-only)
    @api.get("/v1/documents", response_model=list[DocumentOut], responses=ERRORS, tags=["records"])
    async def list_documents(
        user: CurrentUser = Depends(current_api_user),
        search: str = Query("", max_length=200, description="Text in the title, company or topic"),
        template_id: str = Query("", max_length=60),
        date_from: str | None = Query(None, description="YYYY-MM-DD"),
        date_to: str | None = Query(None, description="YYYY-MM-DD, inclusive"),
        company: str = Query("", max_length=120, description="Admins only"),
        author: str = Query("", max_length=100, description="Username; admins only"),
        language: str = Query("", max_length=40, description="Admins only"),
    ) -> list[DocumentOut]:
        """List finalized documents, newest first: your own, or everyone's for an admin."""
        if user.is_admin:
            author_id = None
            if author:
                ids = [k for k, v in admin.filter_options(user).authors.items() if v == author]
                if not ids:
                    return []
                author_id = ids[0]
            rows = await asyncio.to_thread(admin.library, user, search, template_id, company, author_id, language,
                                           date_from, date_to)
        else:
            if company or author or language:
                raise ApiProblem(403, "The company, author and language filters are for administrators.")
            rows = await asyncio.to_thread(records.my_documents, user, search, template_id, date_from, date_to)
        return [DocumentOut(id=r.id, title=r.title, type=r.template_name, company=r.company, topic=r.topic,
                            language=r.language, author=r.author, finalized=r.created, versions=r.version_count,
                            latest_version=r.latest) for r in rows[:LIST_LIMIT]]

    @api.get("/v1/documents/{document_id}/versions", response_model=list[VersionOut], responses=ERRORS, tags=["records"])
    async def list_versions(document_id: int, user: CurrentUser = Depends(current_api_user)) -> list[VersionOut]:
        """List every version of a document, newest first, with its file ids."""
        items = admin.versions(user, document_id) if user.is_admin else records.my_versions(user, document_id)
        return [VersionOut(id=v.id, version_no=v.version_no, created=v.created, author=v.author,
                           files=[FileOut(id=f.id, format=f.format) for f in v.files]) for v in items]

    @api.get("/v1/versions/{version_id}", response_model=VersionTextOut, responses=ERRORS, tags=["records"])
    async def get_version(version_id: int, user: CurrentUser = Depends(current_api_user)) -> VersionTextOut:
        """Get the full text of one version in Markdown."""
        text = admin.version_text(user, version_id) if user.is_admin else records.my_version_text(user, version_id)
        return VersionTextOut(**text.__dict__)

    @api.get("/v1/files/{file_id}", responses={200: {"content": {"application/octet-stream": {}}}, **ERRORS},
             tags=["records"])
    async def download_file(file_id: int, user: CurrentUser = Depends(current_api_user)) -> FileResponse:
        """Download a DOCX or PDF. Its SHA-256 fingerprint is checked first; a changed file is refused (409)."""
        service = admin.file_for_download if user.is_admin else records.my_file
        path, name = await asyncio.to_thread(service, user, file_id)
        return FileResponse(path, filename=name)

    @api.get("/v1/admin/dashboard", responses=ERRORS, tags=["admin"])
    async def dashboard(user: CurrentUser = Depends(current_api_user)) -> dict:
        """Totals and counts of finalized documents (admins only)."""
        return (await asyncio.to_thread(admin.dashboard, user)).__dict__

    return api
