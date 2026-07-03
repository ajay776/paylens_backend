# PayLens Backend — Security & Code Review

> **Remediation status (2026-07-03):** Most findings below are now **FIXED** in code — see the status line under each. Two items require **action only you can take**:
> - 🔴 **Rotate the leaked Google OAuth client secret and Groq API key** in their respective consoles. They were present in `.env` and in any Docker image built before the `.dockerignore` was added — treat both as compromised.
> - After rotating, put the new values in `.env` (never commit them).
>
> Remaining deferred (low priority): L3 invite-redeem endpoint (product feature), L4 friend↔friend debts (documented design limitation), and moving to a per-request async Drive client. Everything else is addressed.

**Date:** 2026-07-03
**Scope:** Full repository (`app/`, `alembic/`, Docker/config files) at commit `67004b1`.
**Stack:** FastAPI + SQLAlchemy (async) + PostgreSQL + Google OAuth + Groq (LLM) + Google Drive.

Severity legend: 🔴 Critical · 🟠 High · 🟡 Medium · 🔵 Low · ⚪ Code quality / correctness

---

## 🔴 Critical

### C1. JWT signing key is the placeholder value — full account takeover
`.env` currently contains `SECRET_KEY=your-secret-key-here` and the app uses it directly (`app/core/config.py:9`, `app/core/security.py:9`). Anyone who guesses this well-known placeholder can mint a valid JWT for **any** user ID and read their entire financial history (`decode_access_token` only checks the signature, `app/core/deps.py:17`).

**Fix:** Generate a real key (`python -c "import secrets; print(secrets.token_hex(32))"`), set it in the environment, and consider refusing to boot when `SECRET_KEY` matches the placeholder (add a validator in `Settings`).

### C2. Live third-party credentials sitting in `.env` — and they get baked into the Docker image
`.env` contains a **real Google OAuth client secret** (`GOCSPX-…`) and a **real Groq API key** (`gsk_…`). The file is correctly gitignored and is *not* in git history — good — **but**:

- There is **no `.dockerignore`**, and `Dockerfile:14` runs `COPY . .`. Every image build embeds `.env` (plus the personal `gpay_statement_*.pdf` and the whole `.git/` directory) into image layers. Anyone who can pull the image extracts the secrets with `docker save`/`dive`.
- `docker-compose.yml:26-27` also injects `.env` via `env_file`, so copying it into the image is pure downside.

**Fix:**
1. **Rotate both credentials now** (Google Cloud Console + Groq console) — treat them as compromised.
2. Add a `.dockerignore` covering at minimum: `.env*`, `.git`, `*.pdf`, `*.png`, `__pycache__`, `venv`.
3. Keep secrets only in runtime environment / a secrets manager.

### C3. Global exception handler leaks internal error details to clients
`app/main.py:23-28` returns `str(exc)` for every unhandled exception. Raw SQLAlchemy/asyncpg errors, file paths, connection strings fragments, and stack messages go straight to the caller. `import_.py:135` (`f"PDF processing failed: {e}"`) and `drive.py:74` (`f"Could not fetch file from Drive: {e}"`) do the same deliberately.

**Fix:** Log the exception server-side, return a generic `"Internal server error"` message. Never interpolate exception text into client responses.

---

## 🟠 High

### H1. No rate limiting anywhere — cost abuse and brute force
Every endpoint is unthrottled:
- `POST /ai/chat` and `POST /import/upload` each trigger paid Groq API calls (`ai_chat.py:299`, `categorizer.py:41`). A single authenticated user (or a script with one stolen token) can drain your Groq quota/bill in minutes.
- `POST /auth/google` can be hammered for token-verification attempts.

**Fix:** Add `slowapi`/a reverse-proxy rate limit; per-user quotas on `/ai/chat` and `/import/*`.

### H2. Blocking, synchronous work inside async endpoints — trivial denial of service
These run on the event loop thread and freeze the **entire server** while they execute:
- `parse_pdf()` — CPU-bound PDF parsing (`import_.py:50` → `pdf_parser.py:114`).
- `categorize_merchants()` — synchronous OpenAI/Groq HTTP call (`import_.py:71`).
- `_groq_client.chat.completions.create(...)` — synchronous call in async `handle_chat` (`ai_chat.py:299`).
- All Google Drive calls (`drive.py`) use the blocking `googleapiclient`.

One user uploading a large/malformed PDF (or one slow Groq response) stalls every other request.

**Fix:** Use `await run_in_threadpool(...)` (FastAPI/Starlette) or the async OpenAI client (`AsyncOpenAI`); move PDF parsing to a background worker.

### H3. Unbounded memory reads on file ingestion
- `POST /import/upload`: `await file.read()` loads the whole body into RAM **before** the 20 MB check (`import_.py:150-152`). A multi-GB upload OOMs the process; the size check is too late.
- `POST /import/drive`: `download_file_from_drive()` has **no size limit at all** (`drive.py:60-70`) — a user can point it at a huge Drive file. There is also no check that the downloaded bytes are actually a PDF.

**Fix:** Stream uploads with a chunked read that aborts past the limit (or rely on a reverse-proxy `client_max_body_size`); check Drive file metadata (`size`, `mimeType`) before downloading; validate the `%PDF` magic bytes instead of trusting the filename extension (`import_.py:147`).

### H4. CORS: wildcard origins combined with credentials
`allow_origins=["*"]` with `allow_credentials=True` (`app/main.py:14-20`, default from `config.py:25`). With this combination Starlette reflects the requesting origin for credentialed requests, so effectively **any website** may call the API cross-origin. Auth is header-based (not cookies) which limits classic CSRF, but this still removes the browser same-origin safety net and will silently carry to production since `["*"]` is the shipped default.

**Fix:** Set explicit origins in production; make the wildcard a dev-only default; consider `allow_credentials=False` since bearer tokens don't need it.

### H5. Vulnerable JWT library: `python-jose 3.3.0`
`requirements.txt:11`. Affected by **CVE-2024-33663** (algorithm-confusion with ECDSA keys) and **CVE-2024-33664** (JWE decompression DoS); both fixed in 3.4.0. The library is also barely maintained.

**Fix:** Upgrade to `python-jose>=3.4.0`, or better, migrate to `PyJWT` (2 call sites in `app/core/security.py`).

### H6. Prompt injection via unvalidated chat roles and PDF content
- `ConversationMessage.role` is a bare `str` (`app/schemas/ai.py:5`). A client can send `{"role": "system", "content": "…"}` in `conversation_history` and it is appended verbatim (`ai_chat.py:294-295`), letting users override your system prompt.
- Merchant names extracted from an attacker-crafted PDF flow directly into the categorizer prompt (`categorizer.py:39`). Impact is limited (wrong categories), but it's uncontrolled input to an LLM.

**Fix:** Constrain `role` with `Literal["user", "assistant"]`; cap `conversation_history` length and per-message size (also a cost control, see H1).

---

## 🟡 Medium

### M1. Long-lived bearer tokens with no revocation
Tokens live 7 days (`config.py:11`) and there is no refresh flow, logout, `jti`, or server-side revocation. A leaked token grants a week of full access to financial data, and Google account de-authorization does not invalidate it.

### M2. Raw `str` IDs compared against UUID columns → 500s instead of 401/404
- `get_current_user` feeds the JWT `sub` string straight into `User.id == user_id` (`deps.py:21`). A token whose `sub` is not a valid UUID makes asyncpg raise → 500 (with leaked detail per C3) instead of 401.
- Same pattern in `DELETE /import/{import_id}` (`import_.py:197`) and `PATCH /transactions/{id}/category` (`transactions.py:129`) — send `/import/abc` and you get a 500. The splits router parses UUIDs properly; these two don't.

**Fix:** Parse with `uuid.UUID(...)` and return 401/400/404 on failure (or declare path params as `uuid.UUID`).

### M3. `email_verified` is not checked on Google sign-in
`verify_google_id_token` (`google_auth.py:10-19`) accepts any valid ID token for the client ID without checking `idinfo.get("email_verified")`. Unverified Google-account emails get trusted and stored.

### M4. UPI dedup logic can silently drop real transactions
- `_UPI_RE = r"\b(\d{12})\b"` (`pdf_parser.py:36`) treats **any** 12-digit number as the UPI ref — account numbers, reference IDs, phone-like numbers match too. Two distinct transactions whose blocks contain the same false-positive 12-digit number are deduplicated: one is **silently discarded** (`pdf_parser.py:169`, `import_.py:63`).
- Dedup across imports is read-then-insert with no DB constraint (`import_.py:53-67`). Two concurrent uploads race and insert duplicates. There is no unique index on `(user_id, upi_ref)`.

**Fix:** Anchor the UPI regex to its label ("UPI transaction ID", etc.), add a partial unique index on `(user_id, upi_ref) WHERE upi_ref IS NOT NULL`, and handle conflict on insert.

### M5. Money-handling inconsistencies lose paise and rupees
- Transactions are stored as `Numeric(10,2)` but every API response rounds to whole rupees (`transactions.py:29`, `int(row.total)` in analytics). Sums of rounded values won't reconcile with statements.
- Splits use integer division and the remainder simply vanishes: ₹3200 split 3 ways records 3 × ₹1066 = ₹3198 (`splits.py:485-489`, the code even comments "remainder absorbed silently"). Balances will never fully settle to zero.
- Split/settlement amounts have no upper bound → values > 2³¹−1 overflow the `Integer` column into a 500 error (`schemas/splits.py:28,40`).

**Fix:** Distribute the remainder (first *r* members get +1), add sane `le=` bounds on amounts, and decide on paise-vs-rupee precision end-to-end.

### M6. Timezone bugs across all date logic
- `transaction_date` is `DateTime(timezone=True)` (`models/transaction.py:27`) but the PDF parser produces **naive** datetimes (`pdf_parser.py:64`), and every analytics filter compares against naive `datetime(year, mon, 1)` boundaries (`analytics.py:42-45`, `transactions.py:74-77`, `ai_chat.py:37`). Whether this errors or silently assumes UTC depends on the driver — either way month boundaries are wrong for IST users.
- `datetime.now()` / `date.today()` use **server local time** (`analytics.py:38`, `ai_chat.py:272`, `transactions.py:15`), so "this month", "today/yesterday" labels, and the heatmap shift depending on where the server runs, not where the user is.

### M7. Failed-import records are never persisted
In `_process_pdf`, on error the code sets `status = FAILED`, flushes, then raises `HTTPException` (`import_.py:132-135`). The exception propagates through `get_db`, which **rolls back the whole session** (`database.py:30-32`) — the FAILED record (and the import row itself) is erased. `/import/history` will never show a failed import, contradicting the documented `FAILED` status.

**Fix:** Commit the failure status in a separate transaction/session before raising.

### M8. `X-Google-Access-Token` design
Full-scope Google OAuth access tokens are shipped on every request in a custom header (`import_.py:143,161`). Headers get captured by proxies/gateways/log pipelines far more often than bodies. The token is also never verified as belonging to the authenticated user, and Drive upload failures are swallowed with `except Exception: pass` (`import_.py:127-128`) — the user is told the import succeeded to Drive when it may not have.

### M9. Interactive API docs and infrastructure exposure
- `/docs` and `/redoc` are always on (`main.py:10-11`) — fine for dev, but they map your whole attack surface publicly in production.
- Postgres is published to the host on port 5435 with the hardcoded password `paylens_password` committed in `docker-compose.yml:9,14`. On a cloud VM with an open firewall, that database is directly reachable.
- The container runs as **root** (no `USER` directive in `Dockerfile`), and `gcc` stays in the final image.

---

## 🔵 Low

| # | Issue | Location |
|---|-------|----------|
| L1 | 500 responses from the global handler bypass `CORSMiddleware`, so browsers can't even read the error envelope | `main.py:23` |
| L2 | `search` filter passes user input into `ILIKE` without escaping `%`/`_` — users can inject wildcards (not SQL injection; parameters are bound) | `transactions.py:82` |
| L3 | Invite codes: 8 bytes urlsafe is fine, but there is **no redeem endpoint** — codes accumulate forever, the "feature" is dead code, and `invite_url` is a bare string without scheme | `splits.py:687-710` |
| L4 | Settlements can only go self → friend; `_compute_balance` branch q3 (friend paid you) is unreachable, so you can never record receiving money | `splits.py:550`, `splits.py:128` |
| L5 | `SettleCreate` doesn't verify the friend is a member of the given `group_id`, so group-scoped balances can be skewed by settlements with non-members | `splits.py:567-591` |
| L6 | `MemberCreate.name`, `GroupCreate.name`, `ExpenseCreate.description` have no max length; `phone` is unvalidated free text | `schemas/splits.py` |
| L7 | JWT has no `iat`/`jti`/`aud` claims; `ALGORITHM` being env-configurable invites a weaker algorithm being set by mistake | `security.py:6-9` |
| L8 | `.env.example` documents `CORS_ORIGINS` as "comma-separated" but pydantic-settings parses it as JSON — a comma-separated value crashes startup | `.env.example`, `config.py:25` |
| L9 | Google token error detail echoes the library's exception message to the client | `google_auth.py:23` |
| L10 | A real personal GPay statement PDF and screenshot sit in the working directory; gitignored, but see C2 for the Docker copy path | repo root |

---

## ⚪ Correctness / quality issues (not security)

1. **Missing direct dependency:** `app/services/pdf_parser.py` imports `pypdfium2`, which is only available as a *transitive* dependency of `pdfplumber` (which is itself never imported). If pdfplumber ever drops it, the app breaks. Pin `pypdfium2` explicitly; drop `pdfplumber` if unused. The Dockerfile comment ("needed by pdfplumber") and `libpoppler-cpp-dev`/`gcc` installs are likewise stale — pypdfium2 ships its own binary wheel.
2. **N+1 query storms in splits:** `_compute_balance` issues 4 queries per friend; `/splits/summary`, `/splits/friends`, `/splits/groups`, and `/splits/groups/{id}` loop it per member (and per group). A user with 20 friends in 5 groups triggers hundreds of queries per request. `/splits/groups/{id}` also runs 2 extra queries per expense (`splits.py:381-400`). Aggregate with grouped SQL.
3. **`/splits/activity` loads everything:** both full tables are fetched and paginated in Python (`splits.py:616-680`), plus one query per settlement for its group name. This degrades linearly forever.
4. **`/analytics/monthly-trend`** runs 6 sequential queries where one `GROUP BY month` would do (`analytics.py:162-175`).
5. **Categorizer truncation:** all merchant names go in a single Groq call capped at `max_tokens=512` (`categorizer.py:47`). A large statement truncates the JSON array → length mismatch → **every** transaction falls back to `others`. Batch the input or raise the cap.
6. **Intent detection is keyword-matching** (`ai_chat.py:21-31`): "Where should I eat?" → `topspend`; the literal string `"2000"` → `savings`; "last week" → `compare`. The structured payload frequently won't match the user's question. Consider LLM function-calling for intent.
7. **Parser fragility:** `is_sent` defaults to `True`, and the `\bTo\b` pattern matches "Received from X to account…" style text (`pdf_parser.py:39,159`); `_extract_merchant`'s split on `-`/`–` corrupts hyphenated merchant names ("7-Eleven" → "7"). Amount regex takes the *first* ₹ figure in a block, which may be a running balance rather than the transaction amount.
8. **`%-d` strftime** (`transactions.py:21`, `splits.py:409`) is glibc/BSD-specific — crashes on Windows.
9. **`get_db` commits on every request** including pure GETs (`database.py:29`) — harmless but wasteful; commit explicitly in write paths.
10. **`/auth/google` response builds `UserSchema` before commit**; if the later commit fails the client already got a 200 with a token for a user row that was rolled back.
11. **No tests, no CI, no linting config** anywhere in the repository.
12. **`docker-compose.yml` `version: "3.9"` key is deprecated** in Compose v2.
13. **README drift:** README documents splits responses as bare objects (`{"id": ...}`) but the router wraps everything in the `{success, data, message}` envelope (`splits.py:46`); the Drive-import 20 MB limit documented in README is not actually enforced on that path.

---

## Top-priority action list

1. **Rotate the Google client secret and Groq API key; set a real `SECRET_KEY`** (C1, C2).
2. **Add `.dockerignore`** excluding `.env*`, `.git`, `*.pdf`, `*.png` (C2).
3. **Stop leaking exception text** in the global handler and HTTPException details (C3).
4. Add **rate limiting** on `/ai/chat`, `/import/*`, `/auth/google` (H1).
5. Move PDF parsing + LLM + Drive calls **off the event loop**; enforce upload/download size limits before reading (H2, H3).
6. Lock down **CORS** for production and upgrade/replace **python-jose** (H4, H5).
7. Constrain chat `role` to `user|assistant` and cap history size (H6).
8. Fix UUID parsing, dedup constraint, split remainder, and timezone handling (M2, M4, M5, M6).
