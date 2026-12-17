# Grimoire — AI Document Assistant for the Office

> **Status:** work in progress (capstone project, DigiPen Institute of Technology Singapore — AI Application Development 2026).
> Sections marked _TODO_ will be completed as features are built.

## 1. Project Title and Description

**Grimoire** turns rough notes and plain-language requests into finished, house-style office documents. It asks for missing details, checks its own work, and runs entirely on your own computer.

It is built for staff in small and mid-sized offices in Singapore — admin, HR and operations teams, clinic staff, and architecture/construction practices. You describe the document you need in a chat (or paste rough notes). Grimoire writes it onto an editable page in your organisation's house style and asks about anything missing. When you are satisfied, you export it to Word or PDF. Every finalized document is kept in a central record that administrators can search by date, type, company and topic.

> "Grimoire Pte Ltd" and "Grimoire Medical Clinic" used throughout the templates and examples are **fictional**.

## 2. Problem Statement

Office staff spend hours turning meeting notes, emails and site observations into formal documents. Fixed templates only help once you already know exactly what to write: they cannot interpret rough input, notice missing information, or check a draft for mistakes. Sending confidential company, client or patient information to cloud AI services also raises privacy and PDPA concerns. Grimoire uses a **local** language model to do the interpretation, drafting and checking, so no data leaves the machine.

### Key features

- **Chat + live document page:** chat on the left; the blank page turns into the document as the AI writes it.
- **Messy input → structured document:** notes, transcripts or a pasted email become minutes, reports or letters.
- **Asks follow-up questions** when key details are missing; gaps it cannot fill are marked `[TO BE CONFIRMED]`.
- **AI Review:** a second pass flags contradictions, missing sections, wrong tone and calculation mismatches. It runs after every draft, and a **Review** button re-checks the page after your own edits.
- **Grounding checks in code:** dates the user never gave and typical made-up details (dummy addresses, names, phone numbers) are caught and sent back to be replaced with `[TO BE CONFIRMED]`.
- **Generation loop:** Plan → Draft → Check (code) → Fix (max 2 attempts) → Review, shown live in the interface.
- **Templates:** general office, HR, legal (draft only), clinic, and construction contract administration (extra templates).
- **Languages:** English, 中文, தமிழ் (beta) and Bahasa Melayu.
- **Export:** DOCX and PDF. Downloading finalizes the document and saves it permanently (append-only, versioned).
- **Two roles:** `user` and `admin`. Admins manage accounts and see all finalized documents, but **cannot read chats**.
- **Admin library:** finalized documents grouped by month, filtered by type, company, author, language, date and search; every version can be previewed and downloaded. Files are checked against their SHA-256 fingerprint before download, so a file changed on disk is refused.
- **My documents:** every user can find, read and download their own finalized documents, and start a **new version** of one. The old version stays exactly as it was.
- **Admin dashboard:** totals, documents finalized per month, and the most used types, authors and languages.
- **Excel export:** the document list (with the current filters) and the activity log export to `.xlsx`. Cells are always saved as text, so Excel never runs a title as a formula.
- **REST API:** other programs can generate documents and read the finalized records at `/api/v1`, with token login, the same permissions as the website, and interactive documentation at `/api/docs` (see below).
- **Activity log and backups:** an audit trail of logins, account changes, finalizations and downloads; one-click or scheduled backups of the database and exported files.
- **Learns your organisation's layout (RAG):** new drafts follow the layout and standard wording of similar approved documents of the same type: the user's own, plus any an admin marks as shared examples. Retrieval is read-only, uses keyword ranking (BM25, which also handles Chinese), and the reply says which documents were followed. Examples are never treated as facts: a date or name copied from one is caught by the grounding check.
- **Admin settings:** change the organisation and clinic names, the tagline, the logo (PNG/JPEG), the header layout (logo beside or above the name, logo only, name only, or no header for pre-printed letterhead) and whether it is left, centred or right, with a live preview. Documents already finalized keep their original branding. Examples can be switched off, and any document can be shared or excluded from the library.
- **Language and document type are enforced in code:** a draft mostly in the wrong language is sent back to be rewritten, and asking for a different kind of document (e.g. a leave request while minutes are open) starts a fresh page and a separate record.
- **Fair sharing of the AI:** the GPU writes one document at a time; a second person sees "Waiting for another document to finish" instead of a silent spinner.
- **Privacy:** runs 100% locally; NRIC numbers are masked automatically; the AI never performs arithmetic (code does).

### Template library

| Category | Templates |
|---|---|
| General office | Formal letter, memo, meeting minutes, business report, project proposal, incident report, SOP |
| HR | Leave request, job offer letter, reference letter, resignation letter |
| Legal (draft only, not legal advice) | Service agreement, NDA |
| Clinic | Medical certificate (for clinic staff; medical details are entered by the doctor) |
| Construction (extra) | Architect's Instruction (SIA), Superintending Officer's Instruction (PSSCOC), Payment Certificate + Payment Response (SIA / PSSCOC), instruction register (Excel) |
| Fallback | General document |

## 3. Technology Stack

| Area | Technology |
|---|---|
| Language | Python 3.12 |
| Interface and web server | NiceGUI (built on FastAPI) |
| AI model | Ollama running **Qwen3 8B** locally (no API key needed) |
| Database | SQLite via SQLModel |
| Documents | pandoc (`pypandoc_binary`), docxtpl, python-docx, openpyxl |
| PDF export | Microsoft Word via pywin32 (a hidden, separate Word instance), LibreOffice as fallback |
| Security and config | bcrypt, nh3, python-dotenv |
| Testing | pytest |

### Architecture

Grimoire is a modular application split into five subsystems with strict boundaries:

| Subsystem | Responsibility |
|---|---|
| `s1_presentation` | Two front ends: the NiceGUI pages and the REST API (`/api/v1`). Neither touches the database or the AI directly |
| `s2_gateway` | Orchestrates workflows, authentication, sessions and API tokens, permission checks |
| `s3_ai` | System prompts, Ollama provider, generation loop, validators |
| `s4_documents` | Template catalog, DOCX/PDF/XLSX rendering, calculators |
| `s5_records` | Database models, repositories, audit log, privacy (NRIC masking) |

`s1` only talks to `s2`; `s3`, `s4` and `s5` never import each other. The AI sits behind an `LLMProvider` interface, so switching from Ollama to another provider means adding one class.

```
User request / rough notes
   → Grimoire picks a template and asks for anything missing
   → Local AI (Qwen3 8B via Ollama) drafts the document
   → Code checks the draft → AI fixes problems (max 2 tries) → AI reviews it
   → User edits → Finalize → DOCX / PDF + saved record
```

## 4. Setup Instructions

### Prerequisites

- **Python 3.10+** (tested on **3.12**)
- **Ollama** — download from [ollama.com](https://ollama.com/download) and install
- **Microsoft Word** _or_ **LibreOffice** — only needed for PDF export (DOCX export works without either)
- Recommended hardware: 16 GB RAM; an NVIDIA GPU with 8 GB VRAM makes generation much faster (CPU-only works, but slower)

### Easiest: double-click (Windows)

For people who do not use the terminal, three files in the project folder do everything:

| File | What it does |
|---|---|
| `setup.bat` | Run once. Creates the Python environment, installs packages, creates `.env` with a random session secret, asks you to choose the admin password (typing is hidden), and downloads the AI model. Safe to run again. |
| `start.bat` | Starts Grimoire and opens it in your browser. Keep its window open while you use Grimoire; close it to stop. |
| `run_tests.bat` | Runs the automated tests (about a minute; no AI model needed) and says whether they passed. |

Python 3.12 and Ollama must be installed first (see Prerequisites); `setup.bat` says so if either is missing.

### Steps (Windows PowerShell)

1. Clone the repository:
   ```powershell
   git clone https://github.com/syutenge/AI_Documentation_App.git
   cd AI_Documentation_App
   ```
2. Download the AI model (about 5 GB):
   ```powershell
   ollama pull qwen3:8b
   ```
3. Create and activate a virtual environment:
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
4. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
5. Create your settings file and set an admin password:
   ```powershell
   Copy-Item .env.example .env
   ```
   Then open `.env` and change `ADMIN_PASSWORD` and `SESSION_SECRET`.
6. Run the application:
   ```powershell
   python main.py
   ```
7. Open http://127.0.0.1:8080 and log in with the admin account from `.env`. If something is not set up correctly, http://127.0.0.1:8080/status shows what is missing.
8. As admin, open **Admin → Users** to create accounts for other people. They must choose their own password the first time they log in.
9. Optional: back up the database and exported files (safe while the app is running; the newest 10 are kept in `data/backups/`):
   ```powershell
   python -m scripts.backup
   ```
10. If the admin password is forgotten, reset it on the server (it asks for the new password twice):
   ```powershell
   python -m scripts.reset_admin admin
   ```

### Using the REST API

With Grimoire running, open http://127.0.0.1:8080/api/docs to see and try every endpoint (the page loads its styling from the internet). From PowerShell:

```powershell
$login = Invoke-RestMethod -Method Post http://127.0.0.1:8080/api/v1/auth/token -ContentType "application/json" -Body '{"username":"admin","password":"<your password>"}'
$auth = @{ Authorization = "Bearer $($login.access_token)" }
Invoke-RestMethod http://127.0.0.1:8080/api/v1/documents -Headers $auth
Invoke-RestMethod -Method Post http://127.0.0.1:8080/api/v1/generate -Headers $auth -ContentType "application/json" -Body '{"message":"memo: the office moves to level 5 next week"}'
```

- Tokens last 8 hours and stop working at once on log out (`DELETE /api/v1/auth/token`), a password change or deactivation. Only a fingerprint of each token is stored.
- Users see only their own finalized documents; admins see everyone's. Records are read-only and chats are never exposed.
- `POST /generate` runs the full Plan → Draft → Check → Fix → Review loop but saves nothing; finalizing happens in the web interface. One document is generated at a time; a second request gets HTTP 429.

### Running as a shared server

By default Grimoire only accepts connections from the computer it runs on (`APP_HOST=127.0.0.1`). To let colleagues use it, **do not** simply set `APP_HOST=0.0.0.0`: passwords and documents would then cross the network unencrypted. Put an HTTPS reverse proxy in front instead. With [Caddy](https://caddyserver.com) (a single program) this is one line in a file called `Caddyfile`:

```
grimoire.office.lan {
    tls internal
    reverse_proxy 127.0.0.1:8080
}
```

1. Run `caddy run` in the folder with the `Caddyfile`. `tls internal` creates a certificate for an internal name; colleagues' computers need to trust Caddy's root certificate once, or use a name with a real certificate.
2. Keep `APP_HOST=127.0.0.1` and set `BEHIND_HTTPS_PROXY=true` in `.env`, then restart Grimoire. Login cookies are then sent over HTTPS only, and login lockout uses each visitor's real address.
3. Open `https://grimoire.office.lan`. If Grimoire is still reachable over plain HTTP from the network, `/status` shows a warning.

## 5. Usage Examples

_TODO — two real input/output examples with screenshots will be added once the app runs, e.g.:_

1. **Meeting minutes from rough notes** — paste unstructured notes → formal minutes with an action-item table.
2. **Leave request from one sentence** — "I need leave next week for my sister's wedding" → Grimoire asks for the dates and cover arrangements, then writes the request.

## 6. Known Limitations

- **Tamil output** is noticeably weaker than English or Chinese with an 8B model, so it is labelled beta.
- **Unsaved drafts** are stored only in the browser that created them; they are not synced across devices until finalized.
- **PDF export** requires Microsoft Word or LibreOffice to be installed, and takes about 10 seconds. Without either, the Word file is still saved and the app says why the PDF is missing.
- **Size and time limits:** a chat message can be up to 8,000 characters, and one request has 4 minutes. If time runs out, the text written so far is kept and marked as possibly incomplete. Very long documents may need to be revised one section at a time, because the model's memory (`OLLAMA_NUM_CTX`) is limited.
- **Date checks** recognise English, Chinese and Malay date formats and words like "next week", 明天 and esok. Dates in Tamil script are not checked yet.
- **Login lockout** is kept in memory: after 5 wrong passwords, that username is locked for 5 minutes on that computer only. Restarting the app clears it.
- **Branding:** the organisation name, tagline, logo and header alignment are changed in Admin → Settings. Fonts and colours live in `assets/reference.docx`, generated by `python -m scripts.build_assets`.
- **Translated wording:** an 8B model sometimes picks a slightly wrong term in Chinese (in testing it titled a leave request 离职申请, "resignation application"). Code now gives it the correct title for each document type in Chinese and Malay, but wording inside the document can still need a touch-up; the page is editable. Dates in non-English documents may be written in the English house style ("24 December 2026").
- **Chat language:** replies and review comments follow the language you type in; the document follows the language chosen in the dropdown. A few fixed app messages (such as "This is a new Leave Request on a fresh page") are always in English.
- **Writing examples (RAG)** use keyword ranking, not meaning: a request worded very differently from an approved document may not find it. Malay and English share an alphabet, so code cannot check that a "Bahasa Melayu" draft is not actually English.

## 7. Future Improvements

- Semantic (embedding) search for writing examples, alongside the current keyword ranking.
- Admin-editable prompts and a contract clause library for assembling agreements from approved clauses.
