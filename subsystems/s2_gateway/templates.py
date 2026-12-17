"""The one place the rest of the app gets document types from: the built-in catalog (code) plus templates an
admin creates in Admin > Templates (database). Admins can also switch built-in types off.

Templates are never deleted, because finalized documents refer to them by id; switching one off only
hides it from the Templates menu and from the AI's choices. Old documents keep showing its name.
"""

import asyncio
import logging
import re
import threading
from dataclasses import dataclass

from core.errors import AuthError, GrimoireError, NotFoundError
from subsystems.s2_gateway.auth import CurrentUser, require_admin
from subsystems.s4_documents.catalog import LOCAL_NAMES, TEMPLATES, Template
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.database import current_database_path, is_initialised
from subsystems.s5_records.models import CustomTemplate
from subsystems.s5_records.privacy import mask_nric
from subsystems.s4_documents.samples import MAX_SAMPLE_CHARS

FALLBACK_ID = "general"  # Always available: requests that fit nothing else use it.
DISABLED_SETTING = "disabled_templates"
CUSTOM_PREFIX = "custom_"
CHINESE, MALAY = "Chinese (Simplified)", "Bahasa Melayu"

MAX_NAME, MIN_NAME = 60, 3
MAX_CATEGORY = 40
MIN_DESCRIPTION, MAX_DESCRIPTION = 10, 300
MIN_INSTRUCTIONS, MAX_INSTRUCTIONS = 20, 3000
MAX_HEADINGS, MAX_HEADING_LENGTH = 12, 60
MAX_READY_WHEN = 200
MAX_LOCAL_NAME = 60

# Reading templates happens on every page and request, so they are cached and reloaded only after a change.
_cache_lock = threading.Lock()
_cache: dict[str, object] | None = None
_cache_key: object = None  # The database the cache was read from (tests switch databases).


@dataclass(frozen=True)
class TemplateRow:
    """One template as the admin page lists it."""

    template: Template
    built_in: bool
    active: bool
    name_chinese: str
    name_malay: str


@dataclass(frozen=True)
class TemplateForm:
    """What an admin types into the template form."""

    name: str
    category: str
    description: str
    instructions: str
    headings: str  # One per line.
    ready_when: str = ""
    name_chinese: str = ""
    name_malay: str = ""
    sample_text: str = ""  # From an uploaded sample; new drafts follow its layout.


@dataclass(frozen=True)
class LayoutSample:
    """A sample document attached to a template, shown to the AI as a layout example."""

    template_id: str
    name: str
    text: str


def _to_template(row: CustomTemplate) -> Template:
    """Turn a database row into the same shape as a built-in template."""
    headings = [h.strip() for h in row.headings.splitlines() if h.strip()]
    return Template(row.id, row.name, row.category, row.description, row.instructions, headings, [], row.ready_when)


def _load() -> dict[str, object]:
    """Read built-in and custom templates, which are switched off, and their local names."""
    custom = repo.list_custom_templates() if is_initialised() else []
    saved = repo.get_settings() if is_initialised() else {}
    disabled = {t for t in saved.get(DISABLED_SETTING, "").split(",") if t and t != FALLBACK_ID}
    by_id: dict[str, Template] = {t.id: t for t in TEMPLATES}
    local = {tid: dict(names) for tid, names in LOCAL_NAMES.items()}
    inactive = set(disabled)
    for row in custom:
        by_id[row.id] = _to_template(row)
        local[row.id] = {k: v for k, v in ((CHINESE, row.name_chinese), (MALAY, row.name_malay)) if v}
        if not row.is_active:
            inactive.add(row.id)
    samples = {r.id: r.sample_text for r in custom if r.sample_text}
    return {"by_id": by_id, "inactive": inactive, "local": local, "custom_ids": {r.id for r in custom}, "samples": samples}


def _state() -> dict[str, object]:
    """The cached templates, loading them if needed."""
    global _cache, _cache_key
    key = str(current_database_path()) if is_initialised() else None
    with _cache_lock:
        if _cache is None or key != _cache_key:
            _cache, _cache_key = _load(), key
        return _cache


def refresh() -> None:
    """Forget the cached templates (after a change, or when the database is switched in tests)."""
    global _cache
    with _cache_lock:
        _cache = None


def active_templates() -> list[Template]:
    """Document types users and the AI can choose from now (built-in first, then custom)."""
    state = _state()
    return [t for t in state["by_id"].values() if t.id not in state["inactive"]]


def get(template_id: str | None) -> Template:
    """Any template by id, including switched-off ones (old documents still need their name)."""
    by_id = _state()["by_id"]
    return by_id.get(template_id or "", by_id[FALLBACK_ID])


def local_names(template_id: str) -> dict[str, str]:
    """The usual titles of a document type in other languages."""
    return dict(_state()["local"].get(template_id, {}))


def layout_samples() -> list[LayoutSample]:
    """Samples attached to switched-on templates, for the AI to follow (layout only)."""
    state = _state()
    return [LayoutSample(tid, state["by_id"][tid].name, text) for tid, text in state["samples"].items()
            if tid not in state["inactive"]]


def sample_of(template_id: str) -> str:
    """The sample text attached to a template ('' if none)."""
    return _state()["samples"].get(template_id, "")


def is_active(template_id: str) -> bool:
    """True if the template can be chosen now."""
    state = _state()
    return template_id in state["by_id"] and template_id not in state["inactive"]


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
def admin_list(admin: CurrentUser) -> list[TemplateRow]:
    """Every template, built-in and custom, with whether it is switched on."""
    require_admin(admin)
    refresh()
    state = _state()
    rows = []
    for template in state["by_id"].values():
        names = state["local"].get(template.id, {})
        rows.append(TemplateRow(template, template.id not in state["custom_ids"], template.id not in state["inactive"],
                                names.get(CHINESE, ""), names.get(MALAY, "")))
    return rows


def categories() -> list[str]:
    """Categories already in use, for the form's suggestions."""
    return sorted({t.category for t in _state()["by_id"].values()})


def _text(value: str, label: str, minimum: int, maximum: int) -> str:
    """Trim a field and check its length."""
    value = (value or "").strip()
    if len(value) < minimum:
        raise AuthError(f"{label} is too short (at least {minimum} characters)." if minimum > 1 else f"{label} is required.")
    if len(value) > maximum:
        raise AuthError(f"{label} is too long (at most {maximum} characters).")
    return value


def _headings(text: str) -> list[str]:
    """Check the section headings: one per line, short, no duplicates, no Markdown symbols."""
    headings = [" ".join(line.split()) for line in (text or "").splitlines() if line.strip()]
    if len(headings) > MAX_HEADINGS:
        raise AuthError(f"Use at most {MAX_HEADINGS} section headings.")
    seen = set()
    for heading in headings:
        if len(heading) > MAX_HEADING_LENGTH:
            raise AuthError(f"The heading '{heading[:30]}...' is too long (at most {MAX_HEADING_LENGTH} characters).")
        if re.search(r"[#*`|<>\[\]]", heading):
            raise AuthError(f"Write the heading '{heading}' as plain words, without symbols such as # or *.")
        if heading.lower() in seen:
            raise AuthError(f"The heading '{heading}' is listed twice.")
        seen.add(heading.lower())
    return headings


def _checked(form: TemplateForm, own_id: str | None) -> CustomTemplate:
    """Validate the form and return the row to store (without saving it)."""
    name = " ".join(_text(form.name, "The name", MIN_NAME, MAX_NAME).split())
    clash = next((t for t in _state()["by_id"].values() if t.name.lower() == name.lower() and t.id != own_id), None)
    if clash:
        raise AuthError(f"A template called '{clash.name}' already exists. Choose another name.")
    headings = _headings(form.headings)
    return CustomTemplate(
        id=own_id or "",
        name=name,
        category=" ".join(_text(form.category, "The category", 1, MAX_CATEGORY).split()),
        description=_text(form.description, "The description", MIN_DESCRIPTION, MAX_DESCRIPTION),
        instructions=_text(form.instructions, "The writing instructions", MIN_INSTRUCTIONS, MAX_INSTRUCTIONS),
        headings="\n".join(headings),
        ready_when=_text(form.ready_when, "'Needs before drafting'", 0, MAX_READY_WHEN),
        name_chinese=_text(form.name_chinese, "The Chinese title", 0, MAX_LOCAL_NAME),
        name_malay=_text(form.name_malay, "The Malay title", 0, MAX_LOCAL_NAME),
        sample_text=mask_nric((form.sample_text or "")[:MAX_SAMPLE_CHARS]),
    )


def _new_id(name: str) -> str:
    """A stable id from the name, e.g. 'Overtime Claim' -> 'custom_overtime_claim' (numbered if taken)."""
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "template"
    base, number = f"{CUSTOM_PREFIX}{slug}", 1
    candidate = base
    while candidate in _state()["by_id"]:
        number += 1
        candidate = f"{base}_{number}"
    return candidate


def create(admin: CurrentUser, form: TemplateForm) -> Template:
    """Add a new document type; users and the AI can use it straight away."""
    require_admin(admin)
    refresh()
    row = _checked(form, None)
    row.id = _new_id(row.name)
    row.created_by = admin.id
    repo.save_custom_template(row)
    repo.log_action(admin.id, "template_created", "template", None, f"{row.name} ({row.id})")
    refresh()
    return get(row.id)


def update(admin: CurrentUser, template_id: str, form: TemplateForm) -> Template:
    """Change an admin-created template. Documents already finalized are not affected."""
    require_admin(admin)
    existing = repo.get_custom_template(template_id)
    if existing is None:
        raise NotFoundError("Only templates created here can be edited; built-in ones are part of the app.")
    refresh()
    row = _checked(form, template_id)
    row.is_active = existing.is_active
    repo.save_custom_template(row)
    repo.log_action(admin.id, "template_changed", "template", None, f"{row.name} ({template_id})")
    refresh()
    return get(template_id)


def set_active(admin: CurrentUser, template_id: str, active: bool) -> None:
    """Switch a template on or off. The General template always stays on."""
    require_admin(admin)
    refresh()
    if template_id not in _state()["by_id"]:
        raise NotFoundError("That template does not exist.")
    if template_id == FALLBACK_ID and not active:
        raise AuthError("The General template is used when nothing else fits, so it cannot be switched off.")
    custom = repo.get_custom_template(template_id)
    if custom is not None:
        custom.is_active = active
        repo.save_custom_template(custom)
    else:
        disabled = {t for t in repo.get_settings().get(DISABLED_SETTING, "").split(",") if t}
        disabled = disabled - {template_id} if active else disabled | {template_id}
        repo.save_settings({DISABLED_SETTING: ",".join(sorted(disabled))}, admin.id)
    repo.log_action(admin.id, "template_switched_on" if active else "template_switched_off", "template", None,
                    f"{get(template_id).name} ({template_id})")
    refresh()


# ---------------------------------------------------------------------------
# Template from a sample document
# ---------------------------------------------------------------------------
logger = logging.getLogger("grimoire.templates")


@dataclass(frozen=True)
class SampleProposal:
    """A template the AI proposed from an uploaded sample, for the admin to check before saving."""

    form: TemplateForm
    kind: str  # Word, Excel or PDF
    truncated: bool  # The sample was longer than Grimoire keeps.


async def propose_from_sample(admin: CurrentUser, data: bytes, organisation: str) -> SampleProposal:
    """Read an uploaded Word/Excel/PDF sample and let the AI propose a template from it. Nothing is saved yet."""
    from subsystems.s3_ai.provider import get_provider
    from subsystems.s3_ai.template_designer import propose_template
    from subsystems.s4_documents.samples import read_sample

    require_admin(admin)
    sample = await asyncio.to_thread(read_sample, data)
    text = mask_nric(sample.text)
    try:
        proposal = await propose_template(get_provider(), text, sample.kind, organisation, categories())
    except GrimoireError:
        raise
    except Exception as error:  # noqa: BLE001 - never crash the admin page.
        logger.exception("Template proposal failed")
        raise AuthError("The AI could not read this sample. Please try again.") from error
    repo.log_action(admin.id, "template_sample_read", "template", None, f"{sample.kind} sample, {len(text)} characters")
    form = TemplateForm(proposal.name, proposal.category, proposal.description, proposal.instructions,
                        "\n".join(proposal.headings), proposal.ready_when, proposal.name_chinese, proposal.name_malay, text)
    return SampleProposal(form, sample.kind, sample.truncated)
