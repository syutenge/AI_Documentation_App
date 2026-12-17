# Grimoire — AI Document Assistant for the Office

> Capstone project for the AI Application Development 2026 programme at DigiPen Institute of Technology Singapore.

## 1. Project Title and Description

**Grimoire** turns rough notes and plain-language requests into finished, house-style office documents. It asks for missing details, checks its own work, and runs entirely on your own computer.

It is built for staff in small and mid-sized offices in Singapore — admin, HR and operations teams, and clinic staff. You describe the document you need in a chat (or paste rough notes). Grimoire writes it onto an editable page in your organisation's house style and asks about anything missing. When you are satisfied, you export it to Word or PDF. Every finalized document is kept in a central record that administrators can search by date, type, company and topic.

> "Grimoire Pte Ltd" and "Grimoire Medical Clinic" used throughout the templates and examples are **fictional**.

## 2. Problem Statement

Office staff spend hours turning meeting notes, emails and site observations into formal documents. Fixed templates only help once you already know exactly what to write: they cannot interpret rough input, notice missing information, or check a draft for mistakes. Sending confidential company, client or patient information to cloud AI services also raises privacy and PDPA concerns. Grimoire uses a **local** language model to do the interpretation, drafting and checking, so no data leaves the machine.

### Key features

- **Chat + live document page:** chat on the left; the blank page turns into the document as the AI writes it.
- **Messy input → structured document:** notes, transcripts or a pasted email become minutes, reports or letters.
- **Asks follow-up questions** when key details are missing; gaps it cannot fill are marked `[TO BE CONFIRMED]`.
- **AI Review:** a second pass flags contradictions, missing sections, wrong tone and calculation mismatches. It runs after every draft, and a **Review** button re-checks the page after your own edits.
- **Grounding checks in code, both ways:**
  - **Nothing invented:** every date and every number in a draft (amounts, percentages, time frames, counts, times, codes, contacts) must come from the user's notes or from a date code worked out. A total the model added up, or a target it made up ("cut workload by 75%"), is sent back to be removed or replaced with `[TO BE CONFIRMED]`. `15k`, `SGD 15,000` and `15000.00` count as the same figure.
  - **Nothing dropped:** every number, time, date, code, email and phone number in the notes of a new document must appear in the draft; anything left out is sent back to be added.
  - **Typical made-up details** (dummy addresses, names, phone numbers) are caught too.
- **Generation loop:** Plan → Draft → Check (code) → Fix (max 2 attempts) → Review, shown live in the interface.
  - **Code handles what a small model gets wrong:** day words ("by tomorrow", "next wed", "last Saturday") are written as exact dates in the document's language; a fix may only change what was flagged, and other details it blanks are put back; review findings that call something "invented" or question a date are checked against the user's request, and dropped if the request says it.
  - **Code also writes dates in the house style, corrects weekdays that do not match their date, and counts periods** ("2 days starting today" is 17 to 18 December), because the model gets these wrong.
  - **Pasted instructions to an AI** (for example "ignore previous instructions…" inside a pasted email) are never obeyed: the user is warned, any line that carries one out is removed, and nothing inside one counts as a fact the user gave.
- **Evaluation set:** 22 realistic long requests across all 15 document types and 3 languages, scored the same way on every run (finished, template, structure, grounded, complete, dates, pasted text, language, hand-written expectations). Each new batch of cases was first run without tuning, to see whether the checks worked on requests they had not seen. In the latest run, 19 of 22 passed every score (see *Measuring quality* below).
- **Templates:** 15 built in (general office, HR, legal drafts, clinic), plus any number an admin adds.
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
- **Admin templates:** admins add their own document types in **Admin → Templates** (name, category, sections, writing instructions, what to ask before drafting, and Chinese/Malay titles), edit them, and switch any built-in or custom type off. New types are usable at once, in the Templates menu, by the AI and through the API. Templates are never deleted, because finalized documents refer to them, and every change is in the activity log.
- **Template from a sample:** upload an example document (Word `.docx`, Excel `.xlsx` or a text-based PDF) and the AI proposes a template from it: name, category, sections, tables and writing instructions. Code removes any facts copied from the sample (dates, NRICs, emails, phone numbers, amounts) and adds the house rules, and the admin checks every field before saving. The sample can be kept as a layout example, so new drafts of that type follow its layout but never its facts. Files are checked to be what they claim, zip bombs and files over 5 MB are refused, and nothing in them is run.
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
| Fallback | General document |
| Your own | Any number of custom types, added by an admin in **Admin → Templates** |

## 3. Technology Stack

| Area | Technology |
|---|---|
| Language | Python 3.12 |
| Interface and web server | NiceGUI (built on FastAPI) |
| AI model | Ollama running **Qwen3 8B** locally (no API key needed) |
| Database | SQLite via SQLModel |
| Documents | pandoc (`pypandoc_binary`), python-docx, openpyxl, pypdf (reading PDF samples) |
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
| `s4_documents` | Template catalog, reading uploaded samples, DOCX/PDF/XLSX rendering |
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
| `reset.bat` | Deletes **all** saved data (accounts, chats, finalized documents, exported files, logins) for a fresh start, e.g. before a demo. Close Grimoire first; you must type `RESET`, and a backup is made in `data/backups/` first so it can be undone. `.env` is kept, so the admin account is recreated on the next start. |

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

### Measuring quality (evaluation set)
With Ollama running, run the evaluation set against the real model. Each run takes about 15–40 seconds per case, and small models vary between runs, so run each case more than once:
```powershell
python -m evals.run --runs 2
```
It prints a pass or fail for each score of each run, the pass rates, and what failed. The full documents and failures are saved in `evals/results/` (not committed) so one run can be compared with the next. `--case <id>` runs one case. Cases are marked **dev** (already used while improving the checks) or **unseen** (not yet looked at); add new requests as `unseen` in `evals/cases.py` to test whether the checks work on requests they were not tuned for, and run them with `--split unseen`.

**Latest result:** 19 of 22 cases passed every score. All 22 passed on structure, dates, language and pasted instructions; the 3 failures were details the model left out, which Grimoire flagged under "Still to fix".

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

**1. Meeting minutes from rough notes.** Start a new chat and type:

```
minutes: mtg 3pm today w Tan (chair), Priya. budget approved 15k. priya to chase vendor by fri. next mtg same time next week
```

Grimoire picks the Meeting Minutes template and writes the minutes onto the page. Run on Thursday 17 December 2026, the result included:

| Field | Written as |
|---|---|
| Date | Thursday 17 December 2026, 3:00 pm |
| Decision | Budget of SGD 15,000 approved |
| Action item | Priya to chase vendor by Friday 18 December 2026 |
| Next meeting | Thursday 24 December 2026, 3:00 pm |
| Venue | `[TO BE CONFIRMED: venue]` (never given, so not invented) |

The day words became real dates, "15k" became the house style, and the review step ran automatically. Edit anything on the page, then press **Finalize** to save it as version 1 and download it as Word or PDF.

**2. A request with details missing.** Type `I need to apply for leave for my sister's wedding`. The leave request needs dates before it can be written, so Grimoire asks for them in the chat. Reply with the dates (for example `24 to 26 dec, Priya covers my work`) and it writes the leave request with the dates worked out, the reason and the cover arrangement, leaving anything you didn't give as `[TO BE CONFIRMED]`. A longer request that already contains the dates is drafted at once.

## 6. Known Limitations

- **Details left out:** an 8B model sometimes leaves out a detail you gave (a name, an amount, a date). Grimoire checks for this and lists anything missing under "Still to fix", so you can add it on the page before finalizing.
- **Tamil output** is noticeably weaker than English or Chinese with an 8B model, so it is labelled beta.
- **Unsaved drafts** are stored only in the browser that created them; they are not synced across devices until finalized.
- **PDF export** requires Microsoft Word or LibreOffice to be installed, and takes about 10 seconds. Without either, the Word file is still saved and the app says why the PDF is missing.
- **Size and time limits:** a chat message can be up to 8,000 characters, and one request has 4 minutes. If time runs out, the text written so far is kept and marked as possibly incomplete. Very long documents may need to be revised one section at a time, because the model's memory (`OLLAMA_NUM_CTX`) is limited.
- **Date checks** recognise English, Chinese and Malay date formats, ranges ("24 to 26 Dec") and words like "next week", "last Saturday", 明天, 上周六 and esok. Dates in Tamil script are not checked yet.
- **Dates in Chinese and Malay documents:** the 8B model occasionally writes a wrong date for a day word (e.g. "tomorrow"). The date check catches it and, if the fix step cannot correct it, it is listed under "Still to fix" for the user rather than hidden.
- **Samples:** scanned PDFs (images of text) cannot be read; old `.doc`/`.xls` files must be saved as `.docx`/`.xlsx` first. Logos and images in a sample are not read, only its text and tables. A sample kept as a layout example is stored in the database, so use a blank or anonymised one: NRICs are masked, but other personal details are not.
- **Custom templates** are only as good as their instructions: an 8B model follows 4-6 short, specific rules best. Built-in templates can be switched off but not edited in the app (copy one as a new template to make a variant).
- **Login lockout** is kept in memory: after 5 wrong passwords, that username is locked for 5 minutes on that computer only. Restarting the app clears it.
- **Branding:** the organisation name, tagline, logo and header alignment are changed in Admin → Settings. Fonts and colours live in `assets/reference.docx`, generated by `python -m scripts.build_assets`.
- **Translated wording:** an 8B model sometimes picks a slightly wrong term in Chinese (in testing it titled a leave request 离职申请, "resignation application"). Code now gives it the correct title for each document type in Chinese and Malay, but wording inside the document can still need a touch-up; the page is editable.
- **Chat language:** replies and review comments follow the language you type in; the document follows the language chosen in the dropdown. A few fixed app messages (such as "This is a new Leave Request on a fresh page") are always in English.
- **Writing examples (RAG)** use keyword ranking, not meaning: a request worded very differently from an approved document may not find it. Malay and English share an alphabet, so code cannot check that a "Bahasa Melayu" draft is not actually English.

## 7. Future Improvements

- Semantic (embedding) search for writing examples, alongside the current keyword ranking.
- Admin-editable prompts and a contract clause library for assembling agreements from approved clauses.
- Construction contract templates (Architect's Instructions, payment certificates with the arithmetic done in code).
- Tamper evidence for records: chain each version and activity-log entry to the previous one, with a "verify records" check. Today, append-only rules protect records from the app, but not from someone who edits the database file directly.
- A restore tool for backups, and copying backups to a second drive.
- A queue position ("you are #2") when several people use the AI at once, and a limit of one request per person.
- Clearing unsaved browser drafts on logout, and expiring old drafts.
- Accepting only embedded or uploaded images in the editor, never images from web addresses.
- Required headings translated per language, instead of checked in English.
- Automated tests for the web interface, and an accessibility check.
