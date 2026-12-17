"""Tests for the REST API (/api/v1): tokens, permissions, read-only records, generation and errors."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from core.config import settings
from subsystems.s1_presentation import api as api_module
from subsystems.s2_gateway import admin, auth, documents, orchestrator, records
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s3_ai.provider import LLMProvider, ProviderStatus
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER

PASSWORD = "Correct-Horse-42"


class FakeAI(LLMProvider):
    """Stand-in model: plans a memo, writes a short one, and finds nothing to review."""

    def health(self):
        """Report the model as ready."""
        return ProviderStatus(True, "ready")

    async def stream_text(self, messages, temperature, max_tokens=None):
        """Write a short memo."""
        yield "# Internal Memo\n\n**To:** All staff\n\n**From:** Admin\n\n**Date:** [TO BE CONFIRMED]\n\n" \
              "**Subject:** Office move\n\nThe office will move. Details will follow."

    async def chat_json(self, messages, schema, temperature):
        """Plan first, then an empty review."""
        if "on_topic" in str(schema):
            return {"on_topic": True, "template_id": "memo", "different_document": False, "title": "Office move",
                    "ready": True, "questions": [], "reply": "Here is the memo."}
        return {"issues": [], "summary": "Looks fine."}


@pytest.fixture
def client(db, tmp_path, monkeypatch):
    """An API client, an admin, two users, one finalized document each, and a stand-in AI."""
    test_settings = dataclasses.replace(settings, data_dir=tmp_path / "data")
    for module in (documents, admin, records):
        monkeypatch.setattr(module, "settings", test_settings)
    monkeypatch.setattr(orchestrator, "get_provider", lambda: FakeAI())
    auth.login_guard.clear()
    for name, role in (("boss", ROLE_ADMIN), ("alice", ROLE_USER), ("bob", ROLE_USER)):
        repo.create_user(name, auth.hash_password(PASSWORD), role)
    for name in ("alice", "bob"):
        user = repo.get_user_by_username(name)
        current = CurrentUser(user.id, name, ROLE_USER)
        chat_id = repo.create_chat(user.id).id
        draft = documents.FinalizeDraft(f"{name} memo", "Acme", "Topic", "memo", "Internal Memo", "English", 1, None, [])
        documents.finalize(current, chat_id, f"# {name} memo\n\nText.", draft, f"{name} memo", "Acme", "Topic", want_pdf=False)
    return TestClient(api_module.create_api())


def login(client, username="alice", password=PASSWORD):
    """Get a token and return the Authorization header that carries it."""
    response = client.post("/v1/auth/token", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_health_needs_no_token(client):
    """Health is public and reveals no settings."""
    body = client.get("/v1/health").json()
    assert body == {"status": "ok", "ai_ready": True, "api_version": api_module.API_VERSION}


def test_requests_without_a_valid_token_are_refused(client):
    """No token, a made-up token, and a wrong password all get 401."""
    assert client.get("/v1/me").status_code == 401
    assert client.get("/v1/me", headers={"Authorization": "Bearer grm_made_up"}).status_code == 401
    wrong = client.post("/v1/auth/token", json={"username": "alice", "password": "wrong-password"})
    assert wrong.status_code == 401 and "Incorrect" in wrong.json()["detail"]


def test_token_is_stored_only_as_a_fingerprint(client):
    """The database never holds the token itself."""
    headers = login(client)
    token = headers["Authorization"].split()[1]
    assert token.startswith("grm_") and repo.get_api_token(token) is None
    assert client.get("/v1/me", headers=headers).json() == {"username": "alice", "role": "user"}


def test_logout_and_password_change_end_the_token(client):
    """DELETE /auth/token, or a password reset, stops the token working."""
    headers = login(client)
    assert client.delete("/v1/auth/token", headers=headers).status_code == 204
    assert client.get("/v1/me", headers=headers).status_code == 401
    headers = login(client)
    boss = auth.authenticate("boss", PASSWORD)
    auth.reset_password(boss, repo.get_user_by_username("alice").id, "Temporary-Pass-9")
    assert client.get("/v1/me", headers=headers).status_code == 401
    # A temporary password must be changed on the website before the API can be used.
    refused = client.post("/v1/auth/token", json={"username": "alice", "password": "Temporary-Pass-9"})
    assert refused.status_code == 403


def test_lockout_applies_to_the_api(client):
    """Five wrong passwords lock the account for that computer, as on the login page."""
    for _ in range(auth.MAX_FAILED_LOGINS):
        client.post("/v1/auth/token", json={"username": "alice", "password": "wrong-password"})
    locked = client.post("/v1/auth/token", json={"username": "alice", "password": PASSWORD})
    assert locked.status_code == 401 and "Too many failed attempts" in locked.json()["detail"]


def test_users_see_only_their_own_records(client):
    """A user lists, reads and downloads only their own documents; others get 404."""
    alice = login(client)
    docs = client.get("/v1/documents", headers=alice).json()
    assert [d["title"] for d in docs] == ["alice memo"]
    versions = client.get(f"/v1/documents/{docs[0]['id']}/versions", headers=alice).json()
    assert client.get(f"/v1/versions/{versions[0]['id']}", headers=alice).json()["content_md"].startswith("# alice memo")
    download = client.get(f"/v1/files/{versions[0]['files'][0]['id']}", headers=alice)
    assert download.status_code == 200 and download.content[:2] == b"PK"  # A .docx is a zip file.

    bob = login(client, "bob")
    bobs_doc = client.get("/v1/documents", headers=bob).json()[0]
    bobs_version = client.get(f"/v1/documents/{bobs_doc['id']}/versions", headers=bob).json()[0]
    assert client.get(f"/v1/documents/{bobs_doc['id']}/versions", headers=alice).status_code == 404
    assert client.get(f"/v1/versions/{bobs_version['id']}", headers=alice).status_code == 404
    assert client.get(f"/v1/files/{bobs_version['files'][0]['id']}", headers=alice).status_code == 404
    assert client.get("/v1/documents?company=Acme", headers=alice).status_code == 403
    assert client.get("/v1/admin/dashboard", headers=alice).status_code == 403


def test_admin_sees_everyone(client):
    """An admin lists everyone's documents, filters by author, and sees the dashboard."""
    boss = login(client, "boss")
    assert {d["title"] for d in client.get("/v1/documents", headers=boss).json()} == {"alice memo", "bob memo"}
    assert [d["author"] for d in client.get("/v1/documents?author=bob", headers=boss).json()] == ["bob"]
    assert client.get("/v1/documents?author=nobody", headers=boss).json() == []
    assert client.get("/v1/admin/dashboard", headers=boss).json()["total_documents"] == 2
    assert client.get("/v1/documents?date_from=17-12-2026", headers=boss).status_code == 400


def test_changed_file_is_refused(client):
    """A file changed on disk after finalizing gets 409, not the altered file."""
    alice = login(client)
    doc = client.get("/v1/documents", headers=alice).json()[0]
    file_id = client.get(f"/v1/documents/{doc['id']}/versions", headers=alice).json()[0]["files"][0]["id"]
    record = repo.get_export_file(file_id)
    (documents.settings.exports_dir / record.file_path).write_bytes(b"changed")
    response = client.get(f"/v1/files/{file_id}", headers=alice)
    assert response.status_code == 409 and "changed since it was finalized" in response.json()["detail"]


def test_records_cannot_be_changed_through_the_api(client):
    """There are no endpoints that change or delete records."""
    alice = login(client)
    doc_id = client.get("/v1/documents", headers=alice).json()[0]["id"]
    for method in ("put", "patch", "delete", "post"):
        assert getattr(client, method)(f"/v1/documents/{doc_id}", headers=alice).status_code in (404, 405)
        assert getattr(client, method)("/v1/documents", headers=alice).status_code == 405
    assert client.get("/v1/documents", headers=alice).json()[0]["id"] == doc_id  # Still there, unchanged.


def test_generate(client):
    """Generation runs the full loop and returns the document; bad input is refused clearly."""
    alice = login(client)
    response = client.post("/v1/generate", headers=alice, json={"message": "memo: the office is moving"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["template_id"] == "memo" and body["document"].startswith("# Internal Memo")
    assert body["review_summary"] == "Looks fine." and body["placeholders"]  # The [TO BE CONFIRMED] date.
    assert client.post("/v1/generate", headers=alice, json={"message": ""}).status_code == 422
    assert client.post("/v1/generate", headers=alice, json={"message": "x" * 9000}).status_code == 422
    unknown = client.post("/v1/generate", headers=alice, json={"message": "hi", "template_id": "nope"})
    assert unknown.status_code == 400


def test_generate_reports_ai_outage(client, monkeypatch):
    """If the AI is down the API answers 503 with a clear message, and never a stack trace."""
    class DownAI(FakeAI):
        """A model that cannot be reached."""

        async def chat_json(self, messages, schema, temperature):
            """Fail like an unreachable Ollama."""
            from core.errors import AIUnavailableError
            raise AIUnavailableError("Cannot reach Ollama. Is it running?")

    monkeypatch.setattr(orchestrator, "get_provider", lambda: DownAI())
    response = client.post("/v1/generate", headers=login(client), json={"message": "memo: office move"})
    assert response.status_code == 503 and "Ollama" in response.json()["detail"]
    assert "Traceback" not in response.text


def test_docs_page_lists_every_endpoint(client):
    """The OpenAPI description (shown at /api/docs) includes every endpoint and no write endpoints for records."""
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths) == {"/v1/health", "/v1/auth/token", "/v1/me", "/v1/templates", "/v1/generate", "/v1/documents",
                          "/v1/documents/{document_id}/versions", "/v1/versions/{version_id}", "/v1/files/{file_id}",
                          "/v1/admin/dashboard"}
    assert set(paths["/v1/documents"]) == {"get"} and set(paths["/v1/versions/{version_id}"]) == {"get"}
