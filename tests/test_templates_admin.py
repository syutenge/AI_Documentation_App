"""Tests for Admin > Templates: creating, editing and switching document types in the app."""

import dataclasses

import pytest

from core.config import settings
from core.errors import AuthError, NotFoundError
from subsystems.s2_gateway import admin, documents, editor, orchestrator, records
from subsystems.s2_gateway import templates as service
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER

OVERTIME = service.TemplateForm(
    name="Overtime Claim",
    category="HR",
    description="An employee's claim for overtime hours worked.",
    instructions="Write an overtime claim to the manager.\n- 'Overtime Hours': a table of dates and hours.",
    headings="Employee Details\nOvertime Hours\nApproval",
    ready_when="the dates and hours worked.",
    name_chinese="加班申请",
)


@pytest.fixture
def people(db, tmp_path, monkeypatch):
    """An admin and a user, with exports in a temporary folder."""
    monkeypatch.setattr(documents, "settings", dataclasses.replace(settings, data_dir=tmp_path / "data"))
    service.refresh()
    boss = CurrentUser(repo.create_user("boss", "x", ROLE_ADMIN).id, "boss", ROLE_ADMIN)
    amy = CurrentUser(repo.create_user("amy", "x", ROLE_USER).id, "amy", ROLE_USER)
    return boss, amy


def test_created_template_is_used_everywhere(people):
    """A new template appears in the menu, the AI's choices (with its Chinese title) and the API list."""
    boss, _ = people
    created = service.create(boss, OVERTIME)
    assert created.id == "custom_overtime_claim" and created.required_headings == ["Employee Details", "Overtime Hours", "Approval"]
    assert "Overtime Claim" in [name for name, _ in editor.template_menu()["HR"]]
    spec = orchestrator.document_specs("Org", "Clinic")["custom_overtime_claim"]
    assert spec.local_names == {"Chinese (Simplified)": "加班申请"} and spec.ready_when == "the dates and hours worked."
    assert service.is_active("custom_overtime_claim")


def test_template_form_is_checked(people):
    """Duplicate names, missing fields, symbols in headings and repeated headings are refused."""
    boss, amy = people
    with pytest.raises(AuthError):
        service.create(boss, dataclasses.replace(OVERTIME, name="leave request"))  # Built-in name, any case.
    for bad in (dataclasses.replace(OVERTIME, name="ab"), dataclasses.replace(OVERTIME, description="short"),
                dataclasses.replace(OVERTIME, instructions="too short"), dataclasses.replace(OVERTIME, category=" "),
                dataclasses.replace(OVERTIME, headings="## Details"), dataclasses.replace(OVERTIME, headings="A\na"),
                dataclasses.replace(OVERTIME, headings="\n".join(f"H{i}" for i in range(13)))):
        with pytest.raises(AuthError):
            service.create(boss, bad)
    with pytest.raises(AuthError):
        service.create(amy, OVERTIME)  # Admins only.


def test_editing_changes_new_drafts_but_not_finalized_documents(people):
    """An edited template keeps its id; a document finalized earlier keeps its content and type."""
    boss, amy = people
    template = service.create(boss, OVERTIME)
    chat_id = repo.create_chat(amy.id).id
    draft = documents.FinalizeDraft("OT", "", "", template.id, template.name, "English", 1, None, [])
    saved = documents.finalize(amy, chat_id, "# OT\n\nHours.", draft, "OT", "", "", want_pdf=False)
    service.update(boss, template.id, dataclasses.replace(OVERTIME, name="Overtime Claim Form", headings="Hours"))
    assert orchestrator.document_specs("Org", "Clinic")[template.id].required_headings == ["Hours"]
    assert records.my_documents(amy)[0].template_name == "Overtime Claim Form"
    version_id = records.my_versions(amy, saved.document_id)[0].id
    assert records.my_version_text(amy, version_id).content_md == "# OT\n\nHours."
    with pytest.raises(NotFoundError):
        service.update(boss, "leave_request", OVERTIME)  # Built-in templates are not edited here.


def test_switching_off_hides_but_keeps_names(people):
    """A switched-off template leaves the menu and the AI's choices; old documents still show its name."""
    boss, amy = people
    template = service.create(boss, OVERTIME)
    service.set_active(boss, template.id, False)
    service.set_active(boss, "memo", False)
    assert template.id not in orchestrator.document_specs("Org", "Clinic")
    assert "memo" not in editor.template_names() and service.get("memo").name == "Internal Memo"
    assert template.id in orchestrator.document_specs("Org", "Clinic", keep=template.id)  # Open documents keep their type.
    with pytest.raises(AuthError):
        service.set_active(boss, "general", False)
    service.set_active(boss, "memo", True)
    assert "memo" in editor.template_names()
    assert {r.template.id: r.active for r in service.admin_list(boss)}[template.id] is False


def test_template_changes_are_logged(people):
    """Creating, editing and switching templates appear in the activity log."""
    boss, _ = people
    template = service.create(boss, OVERTIME)
    service.update(boss, template.id, OVERTIME)
    service.set_active(boss, template.id, False)
    labels = {getattr(entry, "action", "") for entry in admin.activity(boss)}
    assert {"Created a template", "Changed a template", "Switched a template off"} <= labels
