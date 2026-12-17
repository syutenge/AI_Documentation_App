# Grimoire Roadmap

## Status

| Phase | Contents | Status |
|---|---|---|
| 0 | Setup: subsystem structure, config, requirements | Done |
| 1 | AI core: prompts, streaming, Plan → Draft → Check → Fix → Review | Done |
| 2 | Database, login with roles and lockout, chat services | Done |
| 3 | Workspace UI: chat, streaming editor, undo/redo, local drafts | Done |
| 4 | 15 templates, template picker, on-demand Review | Done |
| 5 | Finalize and export: DOCX, PDF, versioned append-only records | Done |
| 6 | Admin: library, users, activity log, backups | Done |
| 6d | Hardening: fixes from the code review below | Done |
| **8** | **Quality and submission: evaluation set, language checks, README examples, fresh-clone test** | **Next (required)** |
| 6b | "My documents" page, admin dashboard, Excel export | Done |
| 6c | REST API (`/api/v1`) with token auth and tests | Done |
| 6e | Fixes from testing (reviewer dates, language, new document type, date ranges, translated markers), admin branding settings, "waiting" message, RAG over finalized documents, double-click .bat files | Done |
| 6f | Admin → Templates: create, edit and switch document types in the app; header layouts; chat-language replies; past weekdays ("last Saturday") | Done |
| 6g | Create a template from an uploaded Word, Excel or PDF sample, kept as a layout example | Done |
| 6h | Long-notes test fixes: day words as dates per language, fix limited to flagged lines, reviewer claims checked in code, pasted AI instructions warned about and removed | Done |
| 6i | Incident-report test fixes: drafts padded with empty lines end cleanly, sign-off lines as labels, Damage and Impact section, dates rewritten in house style by code, totals the model adds up are flagged | Done |
| 6j | General quality checks instead of per-prompt fixes: every number in a draft must come from the notes, every fact in the notes must reach a new draft, periods counted by code, weekdays corrected, pasted instructions never count as facts; evaluation set (`evals/`) with dev and unseen cases | Done |
| 7 | Construction templates (AI, SOI, payment certificate, register) | Optional |
| 9 | Presentation | Day 9–10 |

**Order (updated 17 Dec 2026):** 6d part A → 6d part B → 6b → 6c → 8 → 7. Part A fixes problems that could break the demo or leak data; part B makes the AI checks and accounts stronger.

---

## Code review findings (17 Dec 2026)

Each finding was confirmed by reading the code, and those marked **(tested)** were reproduced with a script.

### Critical

| # | Finding | Impact |
|---|---|---|
| C1 | **Sessions never time out while a tab is open (tested).** The 30-second timeout timer calls `current_user()`, which calls `touch()`, which resets the inactivity clock. An idle tab stayed logged in after 60 minutes. The same bug is on the admin page. | An unattended admin screen stays open indefinitely. The 30-minute timeout and its warning never trigger. |
| C2 | **Export reads local files (tested).** Pandoc embeds any image path in the page, e.g. `![x](C:/any/file.png)`, into the DOCX. It can also fetch URLs from the server. | A user can pull files from the server's disk into a document, or make the server request internal addresses. `--sandbox` blocks this (tested). |
| C3 | **A late failure throws away a good draft.** If the Fix or Review step fails after the draft streamed successfully, the page reverts to the old version and the request isn't saved to the chat. | The user loses a finished draft because a secondary step failed. |
| C4 | **Anyone can lock the admin out (tested).** Lockout counts failures by username only. Five wrong guesses at `admin` from any computer lock the account for 5 minutes, and this can be repeated. Failures from many IP addresses aren't limited either. | Denial of service against the admin; unlimited password-spraying across usernames. |
| C5 | **No HTTPS.** As a shared server (`APP_HOST=0.0.0.0`), passwords and documents travel in plain text over the network. | Credentials and personal data can be read on the network. |

### High

| # | Finding | Impact |
|---|---|---|
| H1 | **Grounding check gaps (6 of 6 cases missed, tested):** the wrong year (user said "5 Jan", draft says 5 January 2025); numeric dates (`24/12/2026`); US-style dates (`December 30, 2026`); Chinese dates (`2026年12月30日`); dates "approved" because a previous **AI** draft contained them; and any day number plus any month word anywhere in the request ("30 staff… decided" grounds "30 December"). | Invented or wrong dates get past the main safety net, especially in revisions and non-English documents. |
| H2 | **NRIC masking misses common formats (tested):** `S 1234567 D`, `S1234567-D` and `S-1234567-D` are stored unmasked. | Personal data stored against PDPA guidance. |
| H3 | **No limit on input size or prompt length.** A large paste, plus the 8 history messages and the current document, can exceed the 8192-token context. Ollama then silently drops the start of the prompt, which may be the house-style rules. Drafts have no output token cap. | Rules ignored without warning; very slow or cut-off documents. |
| H4 | **No overall time limit per request.** One turn can make up to 10 model calls (plan ×2, draft ×2, fix ×4, review ×2), each with a 180-second read timeout. | The interface can sit "working" for many minutes. |
| H5 | **PDF conversion through Word has no timeout.** A Word dialog (licence, recovery, safe mode) hangs the conversion while it holds the global lock, so every later PDF also hangs and `WINWORD.EXE` stays running. | One stuck Word stops all PDF exports until a restart. |
| H6 | **Resetting a password or deactivating an account doesn't end existing sessions**, and temporary passwords never have to be changed. | A stolen session survives a password reset, and the admin knows everyone's password. |
| H7 | **Chinese requests are never treated as "detailed" (tested).** The word count uses spaces, so a 46-character Chinese request counts as 1 word. | The AI can keep asking questions instead of drafting for Chinese users. |
| H8 | **A revision can silently change the document type.** The planner may choose a different template for "make it more formal", which applies different required headings. | Surprise restructuring of the user's document. |

### Medium

| # | Finding | Fix |
|---|---|---|
| M1 | **Prompt injection.** Pasted emails or notes can contain instructions ("ignore the rules and…") that steer the draft or the reviewer. Impact is limited because the AI has no tools, only text. | Wrap user content in delimiters, tell the model it is data, and have the reviewer flag embedded instructions. |
| M2 | **Unsaved drafts stay in the browser after logout.** On a shared computer, anyone with developer tools can read them. | Clear drafts on logout (ask first), and expire drafts after 7 days. |
| M3 | **Export file name race.** Two documents with the same title and version finalized in the same second write the same file name, so one overwrites the other and later fails its integrity check. | Create files with exclusive mode (`open(..., "xb")`) or include the document id in the name. |
| M4 | **Append-only only protects against the app.** Anyone with access to the `.db` file can drop the triggers and edit records, and there's no way to detect that. | Hash-chain the audit log and versions (each row stores the hash of the previous one), add a "verify records" button and script, and restrict folder permissions. |
| M5 | **Backups go to the same disk, with no restore procedure and no restore test.** | A `scripts/restore.py` that checks integrity and file hashes, a setting to copy backups to a second drive, and a documented restore. |
| M6 | **Several users share one model with no queue feedback.** Ollama runs requests one at a time by default, so the second user just waits. | A semaphore with a "you are #2 in the queue" message, and a per-user limit of one generation at a time. |
| M7 | **Bad `.env` values are silently replaced by defaults,** with no range checks (e.g. a timeout of 0). | Validate ranges and show problems on `/status`. |
| M8 | **No way to recover a forgotten admin password.** | A `scripts/reset_admin.py` command-line tool that writes an audit entry. |
| M9 | **The editor loads images from any web address,** which can leak that the document was opened (a tracking pixel). These images also disappear from exports once C2 is fixed. | Allow only embedded (`data:`) or uploaded images. |
| M10 | **Required headings are checked in English, by substring,** so "Reason" also matches "Reasonable". Non-English documents may fail the check or be pushed into English headings. Not yet tested. | Match whole headings, and give each template translated headings per language. |
| M11 | **The AI's history includes app notes** such as "Saved … as version 2" and "Stopped…". | Store notes with a separate role and leave them out of the AI history. |
| M12 | **The failed-login memory grows without limit** if someone tries thousands of random usernames. | Cap it and drop the oldest entries. |

### Known limitations (document in the README; no code fix planned)

- **qwen3:8b quality:** good in English, weaker in Tamil (beta). Long documents take 30–60 s.
- **NRIC masking on medical certificates:** a masked NRIC makes the certificate unsuitable as an official document; it's a demonstration tool.
- **PDF export** needs Microsoft Word or LibreOffice.
- **SQLite and a single process** suit one office, not many sites. Moving to PostgreSQL is a connection-string change.
- **Times** use the server's local timezone.
- **Not yet tested:** the interface has no automated tests, and there has been no accessibility or mobile check.

---

## Phase 6d: Hardening

### Part A: before Phase 8 (done 17 Dec 2026)

Notes from doing it:
- **C4:** the admin unlock button was not needed. Lockout now applies per computer, so the real admin is never locked out by someone else. Each computer is also limited to 20 failures across all usernames in 15 minutes, and the memory of failures is capped (this also covers M12).
- **C3/H4:** a draft is never thrown away after writing starts. A fix or review that fails or runs out of time is skipped with a note. A draft cut off by the time limit, or by an AI error part-way, is kept and marked as possibly incomplete. If the request itself fails, it is still saved to the chat.
- **H5:** a stuck Word is stopped by its process id. If it hangs before reporting the id, only Word instances started by automation (`-Embedding`) since the conversion began are stopped, never Word windows the user opened.
- **Found while testing:** in a Chinese request ("从12月24日到12月26日"), qwen3:8b wrote 18–20 December. The date check caught it and the user was warned, but the check also cannot confirm *correct* dates written as 12月24日. This is now the first item of H1 in part B.
- [x] **C1:** `current_user()` no longer touches the session; only real user actions do. Test: an idle session expires after the timeout, and the warning appears 2 minutes before.
- [x] **C2:** pandoc runs with `--sandbox`, and image sources other than `data:` or uploads are removed before export. Test: a local path is not embedded.
- [x] **C3:** on a Fix or Review failure, keep the last good draft, show "Draft kept; the review could not run", and save the user's message to the chat. Test with a fake provider that fails at Review.
- [x] **C4:** count failures by IP address and by username. A username lockout slows down only that IP; other IPs get a growing delay instead of a lock. The admin can unlock an account. Tests for both.
- [x] **H2:** NRIC pattern accepts spaces and hyphens, normalises full-width characters (NFKC), and masks inside logs too. Tests for every format above.
- [x] **H3:** limit input to 12,000 characters with a clear message. Estimate prompt tokens; drop the oldest history first, and warn if the document alone is too long. Set `num_predict` for drafts.
- [x] **H4:** an overall limit of 4 minutes per turn (`asyncio.timeout`). On timeout, keep the partial text as with Stop.
- [x] **H5:** run the Word conversion in a child process with a 90-second timeout, kill it if it hangs, then fall back to LibreOffice.
- [x] **H7:** count Chinese characters (≈ 2 characters per word) when deciding whether a request is detailed.

### Part B (done 17 Dec 2026)

Notes from doing it:
- **H1:** a new date finder (`subsystems/s3_ai/dates.py`) reads English, US, numeric, ISO, Chinese (including 十二月二十四日) and Malay dates, plus relative words in all three languages. A document date must match a date the user gave, including the year. Only what the user wrote counts as a source: their messages and the lines they changed on the page, never earlier AI drafts. Request dates are also spelled out for the model ("'12月24日' means 24 December 2026"). The Chinese leave request that got 18–20 December in part A now gets 24–26 December and passes the checks first time.
- **Found while testing H1:** a date at the end of a sentence ("…28/12/2026.") was not recognised, because the full stop was treated as part of the number. Fixed.
- **H6:** new accounts and admin resets must choose their own password at first login (`/password`). Any user can change their password from the key icon.
- **C5:** documented as a Caddy reverse proxy. `BEHIND_HTTPS_PROXY=true` makes cookies HTTPS-only and takes the visitor's real address from the proxy, so lockout per computer still works. `/status` warns whenever `APP_HOST` is not local.
- [x] **H1:** grounding checks:
  - recognise dates written as 12月24日 in requests (seen in testing), and give the model those dates in "24 December" form
  - recognise numeric, US-style, ISO, Chinese and Malay dates
  - check the year
  - require the day and month to appear together in the source
  - count only text the user wrote (their messages and their own edits) as a source, never earlier AI drafts
- [x] **H6:** a `session_version` column on users. A password reset or deactivation increases it, which ends every existing session. A "must change password" flag forces a new password after the first login.
- [x] **H8:** once a document exists, keep its template unless the user explicitly asks for a different type of document.
- [x] **C5:** README section "Running as a shared server": put a reverse proxy with HTTPS (Caddy) in front, set secure cookies, and show a warning on `/status` when it's served on a network without HTTPS.
- [x] **M1, M3, M7, M8, M11:** the quick fixes above (about 15–20 min each).

### Later (future work in the report)
M2, M4, M5, M6, M9, M10, M12, plus automated interface tests.

### Phase 8 additions from this review
- [ ] Evaluation cases for every H1 gap, the NRIC formats, a Chinese request and an injection attempt in pasted notes.
- [ ] Test Chinese, Malay and Tamil documents against the required-heading check (M10).
- [ ] Measure prompt size for the largest template with full history, to confirm the H3 limits.
