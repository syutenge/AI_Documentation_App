"""Settings an admin changes in the app: organisation and clinic names, tagline, logo, header alignment,
and whether finalized documents are used as writing examples.

Changes apply to documents finalized afterwards. Documents already finalized keep the branding they
were saved with, because they are permanent records.
"""

import base64
import hashlib
from dataclasses import dataclass
from pathlib import Path

from docx.image.image import Image

from core.config import settings
from core.errors import AuthError
from subsystems.s2_gateway.auth import CurrentUser, require_admin
from subsystems.s4_documents.catalog import CLINIC_NAME, ORGANISATION_NAME
from subsystems.s4_documents.export import DEFAULT_LOGO, HeaderBranding
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.database import is_initialised

DEFAULT_TAGLINE = "Fictional company used for demonstration"
ALIGNMENTS = {"left": "Left", "center": "Centre", "right": "Right"}
HEADER_LAYOUTS = {
    "beside": "Logo beside the name",
    "above": "Logo above the name",
    "logo_only": "Logo only",
    "text_only": "Name only (no logo)",
    "none": "No header (pre-printed letterhead)",
}
MAX_NAME_LENGTH = 80
MAX_TAGLINE_LENGTH = 120
MAX_LOGO_BYTES = 2 * 1024 * 1024
MIN_LOGO_PIXELS, MAX_LOGO_PIXELS = 16, 5000
# The first bytes of each accepted image type: the file must really be one, whatever its name says.
LOGO_SIGNATURES = {b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg"}


@dataclass(frozen=True)
class AppSettings:
    """The settings currently in force."""

    organisation_name: str
    clinic_name: str
    tagline: str
    header_alignment: str
    header_layout: str
    logo_file: str  # File name in data/branding/, or "" for the default logo.
    use_examples: bool  # Use finalized documents as writing examples (RAG).

    @property
    def logo_path(self) -> Path:
        """The logo to use: the uploaded one if it is still there, otherwise the default."""
        custom = settings.branding_dir / self.logo_file if self.logo_file else None
        return custom if custom and custom.exists() else DEFAULT_LOGO

    @property
    def header(self) -> HeaderBranding:
        """The page header for exported documents."""
        return HeaderBranding(self.organisation_name, self.tagline, self.logo_path, self.header_alignment,
                              self.header_layout)


def current() -> AppSettings:
    """Return the settings in force (defaults for anything an admin has not changed). Needs no login."""
    saved = repo.get_settings() if is_initialised() else {}  # e.g. scripts.try_generate runs without a database.
    alignment = saved.get("header_alignment", "left")
    layout = saved.get("header_layout", "beside")
    return AppSettings(
        organisation_name=saved.get("organisation_name") or ORGANISATION_NAME,
        clinic_name=saved.get("clinic_name") or CLINIC_NAME,
        tagline=saved.get("tagline", DEFAULT_TAGLINE),
        header_alignment=alignment if alignment in ALIGNMENTS else "left",
        header_layout=layout if layout in HEADER_LAYOUTS else "beside",
        logo_file=saved.get("logo_file", ""),
        use_examples=saved.get("use_examples", "on") == "on",
    )


def _clean(text: str, limit: int, label: str, required: bool = True) -> str:
    """Collapse whitespace and check the length of a text setting."""
    value = " ".join((text or "").split())
    if required and not value:
        raise AuthError(f"{label} cannot be empty.")
    if len(value) > limit:
        raise AuthError(f"{label} is too long (at most {limit} characters).")
    return value


def save(admin: CurrentUser, organisation_name: str, clinic_name: str, tagline: str, header_alignment: str,
         use_examples: bool, header_layout: str = "beside") -> AppSettings:
    """Save the text settings, after checking them; returns the settings now in force."""
    require_admin(admin)
    if header_alignment not in ALIGNMENTS:
        raise AuthError("Choose left, centre or right for the header.")
    if header_layout not in HEADER_LAYOUTS:
        raise AuthError("Choose one of the header layouts.")
    values = {
        "organisation_name": _clean(organisation_name, MAX_NAME_LENGTH, "The organisation name"),
        "clinic_name": _clean(clinic_name, MAX_NAME_LENGTH, "The clinic name"),
        "tagline": _clean(tagline, MAX_TAGLINE_LENGTH, "The tagline", required=False),
        "header_alignment": header_alignment,
        "header_layout": header_layout,
        "use_examples": "on" if use_examples else "off",
    }
    before = current()
    repo.save_settings(values, admin.id)
    changed = [k for k, v in values.items() if str(getattr(before, k) if k != "use_examples" else
                                                     ("on" if before.use_examples else "off")) != v]
    repo.log_action(admin.id, "settings_changed", "settings", None, ", ".join(changed) or "no changes")
    return current()


def upload_logo(admin: CurrentUser, data: bytes) -> AppSettings:
    """Check an uploaded logo is a real PNG or JPEG of sensible size, store it, and use it from now on."""
    require_admin(admin)
    if not data:
        raise AuthError("The file is empty.")
    if len(data) > MAX_LOGO_BYTES:
        raise AuthError("The logo must be smaller than 2 MB.")
    extension = next((ext for sig, ext in LOGO_SIGNATURES.items() if data.startswith(sig)), None)
    if extension is None:
        raise AuthError("The logo must be a PNG or JPEG image.")
    try:
        image = Image.from_blob(data)  # Reads the image's own header, as Word will.
    except Exception as error:  # noqa: BLE001 - any parsing failure means the file is not a usable image.
        raise AuthError("This file could not be read as an image.") from error
    if not (MIN_LOGO_PIXELS <= image.px_width <= MAX_LOGO_PIXELS and MIN_LOGO_PIXELS <= image.px_height <= MAX_LOGO_PIXELS):
        raise AuthError(f"The logo must be between {MIN_LOGO_PIXELS} and {MAX_LOGO_PIXELS} pixels wide and high.")
    # The stored name comes from the content, never from the uploaded file name.
    name = f"logo_{hashlib.sha256(data).hexdigest()[:16]}{extension}"
    settings.branding_dir.mkdir(parents=True, exist_ok=True)
    (settings.branding_dir / name).write_bytes(data)
    repo.save_settings({"logo_file": name}, admin.id)
    repo.log_action(admin.id, "logo_changed", "settings", None, name)
    return current()


def reset_logo(admin: CurrentUser) -> AppSettings:
    """Go back to the default Grimoire logo."""
    require_admin(admin)
    repo.save_settings({"logo_file": ""}, admin.id)
    repo.log_action(admin.id, "logo_changed", "settings", None, "default logo")
    return current()


def logo_data_uri(app_settings: AppSettings | None = None) -> str:
    """The current logo as a data: URI, for showing it in the browser without serving a file."""
    path = (app_settings or current()).logo_path
    media = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{media};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def database_id() -> str:
    """The random id of the current database file ('' before it exists); browser drafts are stored under it."""
    return repo.get_settings().get("database_id", "") if is_initialised() else ""
