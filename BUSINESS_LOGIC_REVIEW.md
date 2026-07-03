# PayLens Backend — Business Logic Review

**Date:** 2026-07-03
**Scope:** Correctness of the domain logic — splits money math, PDF import pipeline, analytics computations, AI assistant payloads. (Security findings live in `SECURITY_AUDIT.md`.)

**Overall verdict:** The core pairwise balance formula, group/expense ownership checks, and most analytics aggregations are **correct**. But there are **real money-math bugs in splits** (wrong simplify hint, vanishing remainders, double-charging on duplicate IDs, settlements that don't reconcile between group and global views), and the **import pipeline can both duplicate and silently drop transactions**, which corrupts every analytics number downstream.

---

## ✅ What is correct

Verified by tracing the code and testing the math:

| Logic | Verdict |
|---|---|
| `_compute_balance` sign convention (`splits.py:95-151`): (friend's shares of my payments) − (my shares of friend's payments) − (friend→me settlements) + (me→friend settlements) | ✅ Correct pairwise formula |
| Payer included in `split_among` gets their own `ExpenseSplit` row — but q1/q2 only count the *other* party's shares, so self-shares never distort balances | ✅ Correct |
| Settle direction: recording "I paid friend ₹X" moves a negative balance toward zero; overpaying flips it to "they owe me" — semantically consistent | ✅ Correct |
| Group/member ownership validation on group create, expense add (payer + all splitters must be group members), settle | ✅ Correct |
| Monthly boundaries (`_month_bounds`), December→January rollover, previous-month math in AI compare (`ai_chat.py:220-222`) | ✅ Correct |
| `monthly-trend` month back-stepping across year boundaries (`analytics.py:153-160`) | ✅ Correct |
| Top-spend percentage guards division by zero (`ai_chat.py:144`, `or 1`) | ✅ Correct |
| Deleting an import cascades to exactly its own transactions via FK `ondelete=CASCADE`; pre-feature rows (`pdf_import_id=NULL`) untouched | ✅ Correct, matches README |
| `sent`/`recv` filters, category filter, pagination offset math in `/transactions` | ✅ Correct |
| Categorizer output validation (length match, category whitelist, fallback to `others`) | ✅ Correct defensive handling |

---

## ❌ Splits — money math bugs

### B1. `simplify_hint` gives wrong advice (wrong actor, wrong amount)
`splits.py:173-201`. When you both owe someone and are owed by someone else, the hint pairs **two unrelated debts** and takes the `min`:

> State: I owe Aman ₹500, Priya owes me ₹100.
> Output (verified by execution): **"Pay Aman ₹100 to clear most debts"**

Paying Aman ₹100 clears nothing — I still owe ₹400. The `min(debt, credit)` transfer is the classic debt-simplification step, but it belongs to a *triangular* instruction ("Priya pays Aman ₹100 directly"), and the code attributes it to the wrong payer with a misleading amount. The two fallback branches (only-I-owe / only-they-owe) are correct; the main branch — the common case — is not.

**Fix:** Either suggest the true triangular transfer ("Ask Priya to pay Aman ₹100"), or drop the pairing and just surface the largest single debt ("Pay Aman ₹500 to settle up").

### B2. Equal-split remainder silently vanishes — balances can never settle to zero
`splits.py:485-489`: `share = amount // n`, remainder discarded. Verified: ₹3,200 split 3 ways records 3 × ₹1,066 = ₹3,198; ₹2 disappear from the ledger. The recorded expense `amount` (3200) and the sum of shares (3198) disagree, so `total_spent` and the sum of member shares diverge on almost every expense, and pairwise balances carry permanent dust that no settlement can clear exactly.

**Fix:** Distribute the remainder — first `amount % n` members get `share + 1`.

### B3. Duplicate member IDs in `split_among` double-charge that member
`splits.py:440` parses `split_among` into a **list** (duplicates kept); validation at `:463` uses a `set` so duplicates pass; the insert loop at `:488` creates one `ExpenseSplit` per occurrence. Verified: `["A", "A", "B"]` on ₹3,200 → n=3, A owes 2 × ₹1,066 = ₹2,132 for a two-person split. One accidental double-tap in the UI corrupts the balance.

**Fix:** `split_ids = list(dict.fromkeys(...))` (dedupe) before computing `n`.

### B4. Global settlements are invisible to group balances — the two views contradict each other
`_compute_balance` with a `group_id` filters settlements by `SplitSettlement.group_id == group_id` (`splits.py:143-144`). A settlement recorded **without** `group_id` (allowed — it's optional, `schemas/splits.py:41`) therefore:

- **does** clear the friend-level balance in `/splits/friends` and `/splits/summary` (unscoped query), but
- **does not** appear in any group's `my_balance` or `simplify_hint`.

So after "settling up" with Aman globally, `/splits/friends` shows ₹0 while the Goa Trip group still shows "you owe Aman ₹450" and tells you to pay him again. The reverse asymmetry also holds: group-scoped settlements *do* count globally, so per-group settlements are the only consistent path, but nothing steers the client toward it.

**Fix:** Either require `group_id` on settlements, or make group-scoped balance include a friend's unscoped settlements (e.g. `group_id == gid OR group_id IS NULL`, with care not to double-count across groups — requiring `group_id` is the cleaner fix).

### B5. There is no way to record money you *receive*
The settle endpoint hard-codes `from_member = self` (`splits.py:593-599`), so the `q3` branch of the balance formula (friend paid me) is dead code. If Aman owes you ₹500 and hands you cash, the debt stays on the books forever. Sending a "reverse settle" isn't possible, and settling ₹500 *to* him would make it ₹1,000.

**Fix:** Add a `direction` field (or `from_member_id`) to `SettleCreate`.

### B6. Friend-to-friend debts inside a group are never tracked
Expenses where friend A pays and friend B shares create an A↔B debt that no query ever computes — `_compute_balance` is strictly self↔friend. `my_balance` is still correct for the current user, so this is a **design limitation** rather than a bug, but it means `simplify_hint` can never truly simplify (it doesn't know Priya owes Aman), and group members' debts don't sum to zero from any view. Worth documenting as intended single-user-ledger behavior.

### B7. Deleting a group silently re-scopes its settlements to "global"
`SplitSettlement.group_id` is `ondelete="SET NULL"` (`models/splits.py:121-123`) while expenses are `CASCADE`-deleted. Delete a group and its expenses vanish but its settlements survive as global ones — friend balances jump by the settled amounts with the offsetting expenses gone. (There's no delete-group endpoint yet, but the schema encodes this trap for when one is added.) Expenses and their settlements should live and die together.

---

## ❌ PDF import — data-integrity bugs

### B8. Transactions without a UPI ref are duplicated on every re-upload
Dedup relies **entirely** on `upi_ref` (`import_.py:63`, `pdf_parser.py:169`). Any parsed transaction lacking a 12-digit match gets re-inserted every time the same statement is uploaded. Upload April's statement twice → every non-UPI-ref transaction is double-counted in `total_spent`, trends, heatmap, and AI answers. There is no "this exact file was already imported" check (e.g. content hash) either.

### B9. The 12-digit regex both *over*-matches and drives silent drops
`_UPI_RE = r"\b(\d{12})\b"` (`pdf_parser.py:36`) matches any 12-digit number — account numbers, order IDs, reference numbers. Two *different* transactions whose text blocks happen to contain the same 12-digit number are treated as duplicates and one is **silently discarded** (`pdf_parser.py:169`, and again cross-import at `import_.py:63`). Combined with B8 you get both false duplicates and false drops, with no user-visible report of skipped rows.

**Fix for B8/B9:** anchor the regex to its label ("UPI transaction ID: …"), add a unique DB constraint on `(user_id, upi_ref)`, report skipped/deduped counts in the import response, and hash the PDF to detect re-uploads.

### B10. Statement headers/summaries can be parsed as transactions
Block splitting starts a new block at **any** line containing a date (`pdf_parser.py:139`), and a block becomes a transaction if it contains any date + any ₹ amount (`pdf_parser.py:153-156`). A statement header like *"Statement period 01 Apr 2026 to 30 Apr 2026 … Total money sent ₹45,000"* satisfies all three conditions — and `\bTo\b` in `_SENT_RE` (`pdf_parser.py:39`) even matches the "to" in the date range, marking it `sent`. Result: a phantom ₹45,000 expense that dwarfs the real data in every analytic. The amount regex also takes the *first* ₹ figure in a block, which on multi-amount lines (fee + amount, or running balance) may be the wrong number.

### B11. Unrecognized direction defaults to "sent"
`is_sent = True` is the default when neither "Paid to" nor "Received from" matches (`pdf_parser.py:159-163`). Any layout drift in Google's PDF turns received money into expenses. A safer default is to skip the block and count it as unparsed.

### B12. Failed imports never show as FAILED
`_process_pdf` sets `status = FAILED` and flushes, then raises (`import_.py:132-135`) — but the raised exception makes `get_db` roll back the whole session (`database.py:30-32`), erasing the FAILED record. `/import/history` can never show a failed import, contradicting the documented `PROCESSING | DONE | FAILED` lifecycle. (Also listed as M7 in the security audit; it's equally a logic bug.)

### B13. Importing *from* Drive re-uploads a duplicate copy *to* Drive
`/import/drive` passes the access token into `_process_pdf`, which uploads the just-downloaded PDF back into the PayLens folder plus a JSON snapshot (`import_.py:105-126`), then the router overwrites `drive_file_id` with the original file's ID (`import_.py:171`). Every Drive import leaves an orphaned duplicate PDF in the user's Drive that nothing references.

---

## ⚠️ Analytics — mostly right, three deviations

### B14. Timezone skew shifts every monthly/daily bucket for IST users
`transaction_date` is a timezone-aware column, but parsed datetimes are naive (`pdf_parser.py:64`) and all range filters compare against naive `datetime(year, m, 1)` (`analytics.py:42-45`, `transactions.py:74-77`, `ai_chat.py:37-42`). Plus `date.today()` / `datetime.now()` are server-local (`analytics.py:38,77,233`). Deployed on a UTC server for IST users, transactions between midnight and 05:30 IST land in the wrong day/month, "Today/Yesterday" labels are wrong for 5.5 h a day, and month totals differ from what the user's phone shows.

### B15. Heatmap: last cell is Sunday of the current week, not "today"
The grid runs Monday-aligned for 12 full weeks (`analytics.py:234-237`, `270-274`), so index 83 is the **upcoming Sunday**; days after today render as 0-spend rather than "future". README's "index 83 = today" only holds on Sundays. Doc or logic — one of them should change.

### B16. `avg_per_day` and grouped amounts truncate
Integer division (`analytics.py:82`) and `int(...)` casts on `Numeric(10,2)` sums drop paise; small but systematic understatement. Related: transactions are stored with 2 decimals but every response rounds to whole rupees (`transactions.py:29`), so displayed line-items won't sum to statement totals.

---

## ⚠️ AI assistant — payloads don't always match the words

### B17. Keyword intent detection misfires constantly
`ai_chat.py:21-31`: `"most"`/`"where"` → topspend ("Where should I eat?" gets a top-spend card), the literal substring `"2000"` → savings ("I spent 2000 on rent" gets savings tips), `"last"` → compare ("How much did I spend last Tuesday?" gets a month comparison). The structured card shown in the UI will frequently contradict the user's question — and the LLM text is generated *independently* of the payload, so the two halves of the response can disagree with each other.

### B18. "Savings" numbers are fabricated constants
`_build_savings_payload` (`ai_chat.py:175-193`) returns hardcoded amounts (food → save ₹800, shopping → ₹500 …) regardless of whether the user spent ₹200 or ₹2,00,000 in the category. `total_savings` is a sum of made-up constants presented as personalized analysis — while the system prompt instructs the model to "never make up transaction data." Derive estimates from actual category spend (e.g. a percentage) or label them as generic tips.

### B19. Chat answers are locked to the current calendar month
`handle_chat` always summarizes `datetime.now()`'s month (`ai_chat.py:272-276`). Asking "how much did I spend in April?" produces an answer built from *this* month's numbers. Combined with B14, early-month queries (e.g. July 1st) reflect an almost-empty month.

---

## Fix priority (business logic only)

1. **B8/B9 — import dedup** (corrupts all downstream numbers: double-counting + silent drops)
2. **B10/B11 — phantom/misdirected transactions from statement headers**
3. **B2 + B3 — split remainder & duplicate-member double-charge** (wrong money owed)
4. **B4 + B5 — settlement scoping asymmetry & missing receive direction** (balances that can't reconcile)
5. **B1 — simplify hint** (actively wrong advice)
6. **B14 — timezone normalization** (decide: store UTC, compute buckets in IST)
7. **B17-B19 — AI intent/payload accuracy**
8. **B12, B13, B15, B16** — lower impact, quick wins
