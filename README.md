# PayLens API — Documentation

Personal Google Pay PDF transaction tracker with AI-powered insights for Indian users.

- **Base URL (local):** `http://localhost:8000`
- **Base URL (Docker):** `http://localhost:8000`
- **Interactive docs:** `http://localhost:8000/docs`

---

## Getting Started

```bash
cp .env.example .env
# Fill in SECRET_KEY, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GROQ_API_KEY
docker-compose up --build
```

> Postgres is exposed on port **5435** on the host. The API container connects internally on 5432.

---

## Response Envelope

Every endpoint (success or error) returns the same top-level shape:

```json
{
  "success": true,
  "data": {},
  "message": "OK"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `success` | `bool` | `true` on success, `false` on error |
| `data` | `any` | Payload — object, array, or `null` |
| `message` | `string` | Human-readable status message |

---

## Authentication

All endpoints except `POST /auth/google` and `POST /auth/refresh` require a Bearer token in the `Authorization` header:

```
Authorization: Bearer <access_token>
```

**Access tokens are short-lived (30 min).** `POST /auth/google` returns both an `access_token` and a `refresh_token`. When the access token expires, call `POST /auth/refresh` with the refresh token to get a new pair — the old refresh token is **rotated** (invalidated) on each use. Reusing an already-used refresh token revokes the whole family (theft protection). `POST /auth/logout` revokes a refresh token.

## Rate limits

| Endpoint | Limit |
|----------|-------|
| `POST /auth/google` | 10 / min |
| `POST /auth/refresh` | 10 / min |
| `POST /ai/chat` | 10 / min |
| `POST /import/upload` | 5 / min |
| `POST /import/drive` | 5 / min |

Exceeding a limit returns `429` with the standard error envelope. Limits key on the authenticated user (or client IP for unauthenticated calls).

---

## Endpoints

### AUTH

---

#### `POST /auth/google`

Verify a Google ID token (obtained by the Flutter app after Google Sign-In), upsert the user, and return a JWT.

**No auth required.**

**Request body**
```json
{
  "id_token": "eyJhbGciOiJSUzI1NiIs..."
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `id_token` | `string` | Yes | Google ID token from the Flutter Google Sign-In SDK |

**Response `200`**
```json
{
  "success": true,
  "data": {
    "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
    "user": {
      "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
      "email": "user@gmail.com",
      "name": "Ajay Vishwakarma",
      "drive_folder_id": null
    }
  },
  "message": "Login successful"
}
```

The `data` object also includes a `refresh_token` (string) and `token_type: "bearer"`.

**Response `401`** — Invalid, expired, or unverified Google token

---

#### `POST /auth/refresh`

Exchange a refresh token for a new access + refresh token pair. The presented refresh token is rotated (invalidated). **No access-token auth required.**

**Request body**
```json
{ "refresh_token": "..." }
```

**Response `200`** — `{ "access_token": "...", "refresh_token": "...", "token_type": "bearer" }` (inside the envelope)

**Response `401`** — Refresh token invalid, expired, or already used

---

#### `POST /auth/logout`

Revoke a refresh token. **Auth required.**

**Request body**
```json
{ "refresh_token": "..." }
```

---

#### `GET /auth/me`

Return the currently authenticated user's profile.

**Auth required.**

**Response `200`**
```json
{
  "success": true,
  "data": {
    "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "email": "user@gmail.com",
    "name": "Ajay Vishwakarma",
    "drive_folder_id": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs"
  },
  "message": "OK"
}
```

---

### PDF IMPORT

---

#### `POST /import/upload`

Upload a Google Pay PDF statement (multipart form). Parses the PDF, deduplicates by UPI ref, runs AI categorization, and stores transactions.

**Auth required.**

**Headers (optional)**

| Header | Description |
|--------|-------------|
| `X-Google-Access-Token` | User's Google OAuth access token. If provided, the PDF and a JSON snapshot are uploaded to the user's Google Drive under a `PayLens` folder. |

**Request** — `multipart/form-data`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `file` | `file` | Yes | PDF file. Max 20 MB. Must have `.pdf` extension. |

**Response `200`**
```json
{
  "success": true,
  "data": {
    "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "filename": "google_pay_statement.pdf",
    "drive_file_id": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs",
    "status": "DONE",
    "total_transactions": 47,
    "imported_at": "2025-05-04T10:30:00.000000",
    "parsed_count": 49,
    "skipped_duplicates": 2,
    "skipped_unparsed": 1
  },
  "message": "Imported 47 transactions"
}
```

| Extra field | Description |
|-------------|-------------|
| `parsed_count` | Transactions successfully parsed from the PDF |
| `skipped_duplicates` | Rows skipped because their UPI ref already exists (within this PDF or from earlier imports) |
| `skipped_unparsed` | Blocks with a date and amount but no recognizable direction (statement headers/summaries) |

**`status` values:** `PROCESSING` | `DONE` | `FAILED`

**Response `400`** — Not a PDF or file too large
**Response `409`** — This exact statement (same content) was already imported
**Response `500`** — PDF parsing or DB error

---

#### `POST /import/drive`

Fetch a PDF from the user's Google Drive by file ID and process it.

**Auth required.**

**Headers (required)**

| Header | Description |
|--------|-------------|
| `X-Google-Access-Token` | User's Google OAuth access token. Required to download the file from Drive. |

**Request body**
```json
{
  "drive_file_id": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `drive_file_id` | `string` | Yes | Google Drive file ID of the PDF |

**Response `200`**
```json
{
  "success": true,
  "data": {
    "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "filename": "drive_1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs.pdf",
    "drive_file_id": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs",
    "status": "DONE",
    "total_transactions": 23,
    "imported_at": "2025-05-04T10:30:00.000000"
  },
  "message": "Imported 23 transactions from Drive"
}
```

**Response `400`** — Missing access token or Drive error
**Response `409`** — This exact statement (same content) was already imported

> The response includes the same `parsed_count` / `skipped_duplicates` / `skipped_unparsed` fields as `/import/upload`. The PDF is **not** re-uploaded to Drive (it already lives there); only the JSON snapshot is stored.

---

#### `GET /import/history`

List all past PDF import records for the current user, newest first.

**Auth required.**

**Response `200`**
```json
{
  "success": true,
  "data": [
    {
      "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
      "filename": "google_pay_statement_may.pdf",
      "drive_file_id": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs",
      "status": "DONE",
      "total_transactions": 47,
      "imported_at": "2025-05-04T10:30:00.000000"
    },
    {
      "id": "7cb23a11-1234-4abc-9def-000000000001",
      "filename": "google_pay_statement_april.pdf",
      "drive_file_id": null,
      "status": "DONE",
      "total_transactions": 38,
      "imported_at": "2025-04-02T08:15:00.000000"
    }
  ],
  "message": "OK"
}
```

---

#### `DELETE /import/{id}`

Delete a PDF import record and all transactions associated with it.

**Auth required.**

**Path parameter**

| Parameter | Type | Description |
|-----------|------|-------------|
| `id` | `string` (UUID) | Import ID |

**Response `200`**
```json
{
  "success": true,
  "data": null,
  "message": "Import and associated transactions deleted"
}
```

**Response `404`** — Import not found or belongs to another user

> Transactions linked to the deleted import are removed via DB cascade. Transactions imported before this feature was added (`pdf_import_id = null`) are unaffected by any delete.

---

### TRANSACTIONS

---

#### `GET /transactions`

List transactions for the current user with optional filters. Returns newest first, paginated.

When `group_by=name` is passed, results are aggregated by merchant — individual transaction fields are replaced with per-merchant totals.

**Auth required.**

**Query parameters**

| Parameter | Type | Description |
|-----------|------|-------------|
| `type` | `string` | Filter by direction: `sent` (outflow/expenses) or `recv` (inflow/received) |
| `category` | `string` | Filter by category: `food` \| `shopping` \| `recharge` \| `travel` \| `transfer` \| `bills` \| `others` |
| `month` | `string` | Filter by month in `YYYY-MM` format, e.g. `2025-04` |
| `search` | `string` | Case-insensitive substring match on `merchant_name` |
| `group_by` | `string` | Group and aggregate results. Supported value: `name` (group by merchant name) |
| `page` | `integer` | Page number, default `1` |
| `limit` | `integer` | Items per page, default `20`, max `100` |

**Example requests**
```
GET /transactions
GET /transactions?type=sent&month=2025-04&page=1&limit=20
GET /transactions?category=food&search=swiggy
GET /transactions?type=recv
GET /transactions?group_by=name&month=2025-04
GET /transactions?group_by=name&type=sent&month=2025-04
```

**Response `200` — default (no `group_by`)**
```json
{
  "success": true,
  "data": [
    {
      "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
      "merchant": "Swiggy",
      "sub": "Biryani Blues",
      "amount": 450,
      "is_sent": true,
      "category": "food",
      "date_display": "Today, 01:42 PM",
      "upi_ref": "123456789012",
      "created_at": "2025-05-06T13:42:00.000000"
    },
    {
      "id": "7cb23a11-1234-4abc-9def-000000000001",
      "merchant": "Rahul Sharma",
      "sub": "",
      "amount": 500,
      "is_sent": false,
      "category": "transfer",
      "date_display": "Yesterday, 08:30 PM",
      "upi_ref": "987654321098",
      "created_at": "2025-05-05T20:30:00.000000"
    },
    {
      "id": "9de45c22-5678-4def-a012-000000000002",
      "merchant": "Amazon",
      "sub": "Pay Later",
      "amount": 1299,
      "is_sent": true,
      "category": "shopping",
      "date_display": "4 May, 09:48 PM",
      "upi_ref": null,
      "created_at": "2025-05-04T21:48:00.000000"
    }
  ],
  "message": "OK"
}
```

**Transaction object fields**

| Field | Type | Description |
|-------|------|-------------|
| `id` | `string` (UUID) | Transaction ID |
| `merchant` | `string` | Primary merchant name, e.g. `"Swiggy"` |
| `sub` | `string` | Sub-detail/subtitle, e.g. `"Biryani Blues"` or `""` |
| `amount` | `integer` | Amount in whole rupees (always positive, no decimals) |
| `is_sent` | `bool` | `true` = outflow/expense, `false` = inflow/received |
| `category` | `string` | Lowercase category enum value |
| `date_display` | `string` | Human-readable date: `"Today, 01:42 PM"` / `"Yesterday, 08:30 PM"` / `"4 May, 09:48 PM"` |
| `upi_ref` | `string \| null` | UPI reference number or `null` |
| `created_at` | `string` (ISO 8601) | Record creation timestamp |

---

**Response `200` — with `group_by=name`**

Results are grouped by merchant. All other filters (`type`, `category`, `month`, `search`) still apply. Ordered by `total_amount` descending.

```json
{
  "success": true,
  "data": [
    {
      "merchant": "Swiggy",
      "transaction_count": 12,
      "total_amount": 4850
    },
    {
      "merchant": "Amazon",
      "transaction_count": 5,
      "total_amount": 3200
    },
    {
      "merchant": "Uber",
      "transaction_count": 8,
      "total_amount": 1800
    }
  ],
  "message": "OK"
}
```

**Grouped object fields**

| Field | Type | Description |
|-------|------|-------------|
| `merchant` | `string` | Merchant name |
| `transaction_count` | `integer` | Number of transactions with this merchant in the timeframe |
| `total_amount` | `integer` | Sum of all transaction amounts in whole rupees |

**Category enum values**

| Value | Meaning |
|-------|---------|
| `food` | Restaurants, Swiggy, Zomato, food delivery |
| `shopping` | Amazon, Flipkart, Myntra, e-commerce |
| `recharge` | Airtel, Jio, DTH, mobile top-up |
| `travel` | Uber, Ola, IRCTC, cab, metro |
| `transfer` | Person-to-person UPI transfers |
| `bills` | Electricity, EMI, insurance, subscriptions |
| `others` | Everything else |

---

#### `PATCH /transactions/{id}/category`

Manually update the category of a transaction. Sets `is_categorized_by_ai` to `false`.

**Auth required.**

**Path parameter**

| Parameter | Type | Description |
|-----------|------|-------------|
| `id` | `string` (UUID) | Transaction ID |

**Request body**
```json
{
  "category": "food"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `category` | `string` | Yes | One of: `food` \| `shopping` \| `recharge` \| `travel` \| `transfer` \| `bills` \| `others` |

**Response `200`**
```json
{
  "success": true,
  "data": {
    "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "merchant": "Swiggy",
    "sub": "Biryani Blues",
    "amount": 450,
    "is_sent": true,
    "category": "food",
    "date_display": "Today, 01:42 PM",
    "upi_ref": "123456789012",
    "created_at": "2025-05-06T13:42:00.000000"
  },
  "message": "Category updated"
}
```

**Response `404`** — Transaction not found or belongs to another user
**Response `422`** — Invalid category value

---

### ANALYTICS

All analytics endpoints accept an optional `?month=YYYY-MM` query parameter. If omitted, the **current month** is used.

---

#### `GET /analytics/summary`

Monthly summary statistics.

**Auth required.**

**Query parameters**

| Parameter | Type | Description |
|-----------|------|-------------|
| `month` | `string` | `YYYY-MM` format, e.g. `2025-04`. Defaults to current month. |

**Response `200`**
```json
{
  "success": true,
  "data": {
    "total_spent": 12450,
    "total_received": 35000,
    "transaction_count": 34,
    "avg_per_day": 415,
    "top_category": "food",
    "top_merchant": "Swiggy"
  },
  "message": "OK"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `total_spent` | `integer` | Total outflow in rupees for the month |
| `total_received` | `integer` | Total inflow in rupees for the month |
| `transaction_count` | `integer` | Total number of transactions |
| `avg_per_day` | `integer` | Average daily spend (total_spent ÷ days elapsed) |
| `top_category` | `string` | Category with highest spend |
| `top_merchant` | `string` | Merchant with highest spend |

---

#### `GET /analytics/by-category`

Spend breakdown per category for the month. Suitable for a donut/pie chart. Only categories with spend > ₹0 are included.

**Auth required.**

**Query parameters**

| Parameter | Type | Description |
|-----------|------|-------------|
| `month` | `string` | `YYYY-MM` format. Defaults to current month. |

**Response `200`**
```json
{
  "success": true,
  "data": [
    { "category": "food",     "amount": 4200 },
    { "category": "shopping", "amount": 3100 },
    { "category": "travel",   "amount": 1800 },
    { "category": "bills",    "amount": 1500 },
    { "category": "recharge", "amount": 599  },
    { "category": "transfer", "amount": 500  },
    { "category": "others",   "amount": 751  }
  ],
  "message": "OK"
}
```

> Ordered by `amount` descending. Empty categories are omitted.

---

#### `GET /analytics/monthly-trend`

Spend for the last 6 months for a line chart. Always returns exactly **6 entries**, oldest to newest. Missing months have `value: 0`.

**Auth required.**

**No query parameters.**

**Response `200`**
```json
{
  "success": true,
  "data": [
    { "month": "Dec", "value": 9800  },
    { "month": "Jan", "value": 11200 },
    { "month": "Feb", "value": 8750  },
    { "month": "Mar", "value": 13400 },
    { "month": "Apr", "value": 10900 },
    { "month": "May", "value": 12450 }
  ],
  "message": "OK"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `month` | `string` | 3-letter abbreviation: `Jan` \| `Feb` \| ... \| `Dec` |
| `value` | `integer` | Total spend in rupees for that month |

> Array is always length 6. Order: oldest index 0, current month at index 5.

---

#### `GET /analytics/top-merchants`

Top 5 merchants by spend for the month, with brand colors for UI rendering.

**Auth required.**

**Query parameters**

| Parameter | Type | Description |
|-----------|------|-------------|
| `month` | `string` | `YYYY-MM` format. Defaults to current month. |

**Response `200`**
```json
{
  "success": true,
  "data": [
    {
      "name":   "Swiggy",
      "logo":   "S",
      "color":  "#FC8019",
      "amount": 4200,
      "txns":   12
    },
    {
      "name":   "Amazon",
      "logo":   "A",
      "color":  "#FF9900",
      "amount": 3100,
      "txns":   5
    },
    {
      "name":   "Uber",
      "logo":   "U",
      "color":  "#1A1A1A",
      "amount": 1800,
      "txns":   8
    },
    {
      "name":   "BESCOM",
      "logo":   "B",
      "color":  "#7C3AED",
      "amount": 1500,
      "txns":   1
    },
    {
      "name":   "Zomato",
      "logo":   "Z",
      "color":  "#E23744",
      "amount": 1100,
      "txns":   4
    }
  ],
  "message": "OK"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `name` | `string` | Merchant name |
| `logo` | `string` | First letter of merchant name (uppercase) — use as avatar fallback |
| `color` | `string` | Hex color for the merchant's brand. Falls back to `#7C3AED` for unknown merchants. |
| `amount` | `integer` | Total spend in rupees |
| `txns` | `integer` | Number of transactions |

**Built-in merchant colors**

| Merchant | Color |
|----------|-------|
| Swiggy | `#FC8019` |
| Zomato | `#E23744` |
| Blinkit | `#F8CB46` |
| Myntra | `#FF3F6C` |
| Uber | `#1A1A1A` |
| Amazon | `#FF9900` |
| Flipkart | `#2874F0` |
| Airtel | `#E40000` |
| Ola | `#FDD836` |
| _(others)_ | `#7C3AED` |

---

#### `GET /analytics/spending-heatmap`

Daily spend intensity for the last 12 weeks (84 days). Suitable for a GitHub-style activity heatmap.

**Auth required.**

**No query parameters.**

**Response `200`**
```json
{
  "success": true,
  "data": {
    "heatmap": [0, 0, 2, 1, 3, 0, 0, 1, 0, 0, 2, 4, 1, 0, ...]
  },
  "message": "OK"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `heatmap` | `integer[84]` | Always exactly 84 values. Index 0 = Monday 12 weeks ago, index 83 = Sunday of the current week. Days after today are `0`. |

**Intensity scale**

| Value | Meaning |
|-------|---------|
| `0` | No spend |
| `1` | ₹1 – ₹200 |
| `2` | ₹201 – ₹500 |
| `3` | ₹501 – ₹1,500 |
| `4` | ₹1,500+ |

**Grid layout** — 12 columns (weeks) × 7 rows (days, Mon–Sun):
```
week:   0    1    2    3    4    5    6    7    8    9   10   11
       [0]  [7] [14] [21] [28] [35] [42] [49] [56] [63] [70] [77]
       [1]  [8] [15] [22] [29] [36] [43] [50] [57] [64] [71] [78]
       [2]  [9] [16] [23] [30] [37] [44] [51] [58] [65] [72] [79]
       [3] [10] [17] [24] [31] [38] [45] [52] [59] [66] [73] [80]
       [4] [11] [18] [25] [32] [39] [46] [53] [60] [67] [74] [81]
       [5] [12] [19] [26] [33] [40] [47] [54] [61] [68] [75] [82]
       [6] [13] [20] [27] [34] [41] [48] [55] [62] [69] [76] [83]
```

---

### AI ASSISTANT

---

#### `POST /ai/chat`

Send a message to the PayLens AI assistant. The assistant uses intent detection to fetch relevant DB data and returns both a text response and a structured payload for rich UI cards.

**Auth required.**

**Request body**
```json
{
  "message": "Where am I spending the most this month?",
  "conversation_history": [
    { "role": "user",      "content": "Hello" },
    { "role": "assistant", "content": "Hi! How can I help you with your finances today?" }
  ]
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `message` | `string` | Yes | The user's message |
| `conversation_history` | `array` | No | Previous turns for context. Each item has `role` (`"user"` or `"assistant"`) and `content`. Pass `[]` for a fresh conversation. |

**Response `200`**
```json
{
  "success": true,
  "data": {
    "kind": "topspend",
    "text": "Your biggest spending category this month is Food at ₹4,200, which is 34% of your total spend across 12 transactions. Try cooking at home a few days a week to cut this down!",
    "payload": {
      "category": "food",
      "amount": 4200,
      "percentage": 34,
      "txn_count": 12
    }
  },
  "message": "OK"
}
```

---

**Intent detection** is LLM-based: a fast classification call maps the message to one of `topspend` · `savings` · `transfers` · `compare` · `text` and extracts the month the user is asking about (e.g. *"how much did I spend in April?"* → April of that year; *"last month"* → the previous month). The structured payload and the text reply are both built from that month's data, so they always agree. If no month is mentioned, the current month (IST) is used.

---

**Response shapes per `kind`**

##### `kind: "text"`
Generic AI response, no structured payload.
```json
{
  "kind": "text",
  "text": "You've spent ₹12,450 so far this month across 34 transactions.",
  "payload": {}
}
```

---

##### `kind: "topspend"`
Top spending category this month.
```json
{
  "kind": "topspend",
  "text": "Your highest spending category is Food...",
  "payload": {
    "category": "food",
    "amount": 4200,
    "percentage": 34,
    "txn_count": 12
  }
}
```

| Payload field | Type | Description |
|---------------|------|-------------|
| `category` | `string` | Top category enum value |
| `amount` | `integer` | Total spend in that category (₹) |
| `percentage` | `integer` | Percentage of total monthly spend |
| `txn_count` | `integer` | Number of transactions in that category |

---

##### `kind: "savings"`
AI-generated savings tips based on top spending categories.
```json
{
  "kind": "savings",
  "text": "Here are some ways to save this month...",
  "payload": {
    "tips": [
      { "tip": "Cook at home 2-3 days a week",          "save": 800 },
      { "tip": "Use cashback cards and wait for sales",  "save": 500 },
      { "tip": "Try public transport or carpooling",     "save": 600 }
    ],
    "total_savings": 1900
  }
}
```

| Payload field | Type | Description |
|---------------|------|-------------|
| `tips` | `array` | Up to 3 saving tips |
| `tips[].tip` | `string` | Actionable saving suggestion |
| `tips[].save` | `integer` | Estimated monthly savings in ₹ |
| `total_savings` | `integer` | Sum of all estimated savings in ₹ |

---

##### `kind: "transfers"`
Recent UPI transfer transactions (max 3).
```json
{
  "kind": "transfers",
  "text": "Here are your recent UPI transfers...",
  "payload": {
    "transactions": [
      {
        "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
        "merchant": "Rahul Sharma",
        "sub": "",
        "amount": 500,
        "is_sent": true,
        "category": "transfer",
        "date_display": "Yesterday, 08:30 PM",
        "upi_ref": "987654321098",
        "created_at": "2025-05-05T20:30:00.000000"
      }
    ]
  }
}
```

> `transactions` is an array of up to 3 transaction objects (same shape as `GET /transactions` items).

---

##### `kind: "compare"`
Month-over-month spend comparison.
```json
{
  "kind": "compare",
  "text": "You've spent ₹1,550 more this month compared to April...",
  "payload": {
    "current_month":  { "month": "May", "amount": 12450 },
    "previous_month": { "month": "Apr", "amount": 10900 },
    "delta": 1550,
    "breakdown": "mostly Bills (+₹2,100) and Food (+₹1,800)"
  }
}
```

| Payload field | Type | Description |
|---------------|------|-------------|
| `current_month.month` | `string` | 3-letter month abbreviation |
| `current_month.amount` | `integer` | Total spend this month (₹) |
| `previous_month.month` | `string` | 3-letter month abbreviation |
| `previous_month.amount` | `integer` | Total spend last month (₹) |
| `delta` | `integer` | Difference: positive = spent more, negative = spent less |
| `breakdown` | `string` | Human-readable category breakdown of the difference |

---

### SPLITS

Splitwise-style group expense sharing. All amounts are **integers in rupees**.

**Balance convention:** positive = that person owes you · negative = you owe them.

---

#### `POST /splits/members`

Add a friend to the current user's contact list. Must be created before adding them to a group.

**Auth required.**

**Request body**
```json
{
  "name": "Aman",
  "avatar_char": "A",
  "color_hex": "#F59E0B",
  "phone": "+91 98801 23456"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | `string` | Yes | Friend's display name |
| `avatar_char` | `string` | Yes | 1–2 character avatar (letter or emoji) |
| `color_hex` | `string` | Yes | Hex colour, e.g. `#F59E0B` |
| `phone` | `string` | No | Phone number |

**Response `201`**
```json
{
  "id": "uuid",
  "name": "Aman",
  "avatar_char": "A",
  "color_hex": "#F59E0B",
  "phone": "+91 98801 23456"
}
```

---

#### `GET /splits/friends`

List all friends with their net balance across **all groups**.

**Auth required.**

**Response `200`**
```json
[
  {
    "id": "uuid",
    "name": "Aman",
    "avatar_char": "A",
    "color_hex": "#F59E0B",
    "phone": "+91 98801 23456",
    "balance_with_me": -240
  }
]
```

| Field | Type | Description |
|-------|------|-------------|
| `balance_with_me` | `integer` | Positive = Aman owes you · Negative = you owe Aman |

---

#### `GET /splits/summary`

Net balance totals for the home screen card.

**Auth required.**

**Response `200`**
```json
{
  "net_balance": 1890,
  "total_owed_to_me": 2340,
  "total_i_owe": 450
}
```

---

#### `GET /splits/groups`

List all groups with member roster, total spend, and the current user's net balance per group.

**Auth required.**

**Response `200`**
```json
[
  {
    "id": "uuid",
    "name": "Goa Trip",
    "emoji": "🏖️",
    "color_hex": "#06B6D4",
    "members": [
      { "id": "uuid", "name": "Aman", "avatar_char": "A", "color_hex": "#F59E0B" }
    ],
    "my_balance": -450,
    "total_spent": 23050
  }
]
```

---

#### `POST /splits/groups`

Create a new group. The current user is always auto-added as a member.

**Auth required.**

**Request body**
```json
{
  "name": "Goa Trip",
  "emoji": "🏖️",
  "color_hex": "#06B6D4",
  "member_ids": ["uuid-aman", "uuid-priya"]
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | `string` | Yes | Group name |
| `emoji` | `string` | No | Emoji icon. Default: `👥` |
| `color_hex` | `string` | No | Hex colour. Default: `#6366F1` |
| `member_ids` | `string[]` | No | Existing `SplitMember` UUIDs to add |

**Response `201`**
```json
{ "id": "uuid", "name": "Goa Trip" }
```

**Errors**
| Code | Reason |
|------|--------|
| `400` | Invalid UUID or member does not belong to current user |

---

#### `GET /splits/groups/{group_id}`

Full group detail: member list, per-group balance, debt-simplification hint, and expense history.

**Auth required.**

**Response `200`**
```json
{
  "id": "uuid",
  "name": "Goa Trip",
  "emoji": "🏖️",
  "color_hex": "#06B6D4",
  "members": [
    { "id": "uuid", "name": "Aman", "avatar_char": "A", "color_hex": "#F59E0B" }
  ],
  "my_balance": -450,
  "total_spent": 23050,
  "simplify_hint": "Pay Aman ₹240 to clear most debts",
  "expenses": [
    {
      "id": "uuid",
      "description": "Beach shack dinner",
      "amount": 3200,
      "paid_by_id": "uuid-aman",
      "paid_by_name": "Aman",
      "date": "6 May",
      "category": "food",
      "split_among": ["Aman", "Priya", "you"]
    }
  ]
}
```

| Field | Type | Description |
|-------|------|-------------|
| `simplify_hint` | `string \| null` | Single suggested transfer to simplify debts; `null` if fully settled |
| `split_among` | `string[]` | Display names; current user shown as `"you"` |

**Errors**
| Code | Reason |
|------|--------|
| `400` | Malformed group UUID |
| `404` | Group not found |

---

#### `POST /splits/expenses`

Add an expense to a group. Cost is split **equally** among all members in `split_among`.

> Include the payer in `split_among` if they share the cost too. Share = `amount ÷ len(split_among)` (integer division).

**Auth required.**

**Request body**
```json
{
  "description": "Beach shack dinner",
  "amount": 3200,
  "paid_by_id": "uuid-aman",
  "group_id": "uuid-goa",
  "split_among": ["uuid-aman", "uuid-priya", "uuid-you"],
  "category": "food",
  "date": "2026-05-08"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `description` | `string` | Yes | Expense label |
| `amount` | `integer` | Yes | Rupees, must be > 0 |
| `paid_by_id` | `string` | Yes | `SplitMember` UUID — must be in the group |
| `group_id` | `string` | Yes | `SplitGroup` UUID |
| `split_among` | `string[]` | Yes | `SplitMember` UUIDs — all must be in the group |
| `category` | `string` | No | `food` · `travel` · `bills` · `shopping` · `recharge` · `transfer`. Default: `food` |
| `date` | `string` | Yes | `YYYY-MM-DD` |

**Response `201`**
```json
{ "id": "uuid" }
```

**Errors**
| Code | Reason |
|------|--------|
| `400` | Invalid UUID, invalid category, or member not in group |
| `404` | Group not found |

---

#### `POST /splits/settle`

Record a settlement between the current user and a friend within a group.

**Auth required.**

**Request body**
```json
{
  "friend_id": "uuid-aman",
  "amount": 1450,
  "group_id": "uuid-goa",
  "direction": "paying"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `friend_id` | `string` | Yes | `SplitMember` UUID of the friend being settled with. Must be a member of `group_id`. |
| `amount` | `integer` | Yes | Rupees, must be > 0 |
| `group_id` | `string` | Yes | Group the settlement belongs to (settlements are always group-scoped so balances reconcile) |
| `direction` | `string` | No | `paying` (default) = you pay the friend · `receiving` = the friend pays you |

**Response `201`**
```json
{ "id": "uuid" }
```

**Errors**
| Code | Reason |
|------|--------|
| `400` | Invalid UUID or friend not a member of the group |
| `404` | Friend or group not found |

> Friend↔friend debts are out of scope: this is a single-user ledger, so only balances between **you** and each friend are tracked.

---

#### `GET /splits/activity`

Paginated activity feed — expenses and settlements merged, sorted newest first.

**Auth required.**

**Query parameters**

| Parameter | Default | Max | Description |
|-----------|---------|-----|-------------|
| `page` | `1` | — | Page number |
| `limit` | `20` | `100` | Items per page |

**Response `200`**
```json
{
  "items": [
    {
      "actor_id": "uuid",
      "actor_name": "Priya",
      "actor_avatar": "P",
      "actor_color": "#EC4899",
      "action": "added",
      "amount": 3200,
      "group_id": "uuid",
      "group_name": "Goa Trip",
      "timestamp": "2h ago",
      "is_settle": false
    }
  ]
}
```

| Field | Type | Description |
|-------|------|-------------|
| `action` | `string` | `"added"` for expenses · `"settled"` for settlements |
| `timestamp` | `string` | Relative time: `"just now"` · `"5m ago"` · `"2h ago"` · `"3d ago"` |
| `is_settle` | `bool` | `true` for settlement items |

---

#### `POST /splits/invite`

Generate a shareable invite link valid for 7 days.

**Auth required.**

**Request body:** `{}` (empty)

**Response `200`**
```json
{
  "invite_url": "paylens.app/invite/abc123XY",
  "expires_at": "2026-05-15T10:00:00+00:00"
}
```

---

## Error Responses

All errors follow the same envelope. Common HTTP status codes:

| Status | Meaning |
|--------|---------|
| `400` | Bad request — invalid input, missing field, wrong format |
| `401` | Unauthorized — missing, invalid, or expired JWT |
| `404` | Not found — resource doesn't exist or belongs to another user |
| `409` | Conflict — this exact statement was already imported |
| `413` | Payload too large — PDF exceeds 20 MB |
| `422` | Validation error — field value fails schema validation |
| `429` | Too many requests — rate limit exceeded |
| `500` | Internal server error |

**Example `401`**
```json
{
  "success": false,
  "data": null,
  "message": "Invalid or expired token"
}
```

**Example `422`**
```json
{
  "success": false,
  "data": null,
  "message": "Invalid category: xyz"
}
```

---

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `SECRET_KEY` | Yes | Random hex string for JWT signing. Generate: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `DATABASE_URL` | Yes | asyncpg connection string: `postgresql+asyncpg://user:pass@host:5432/db` |
| `GOOGLE_CLIENT_ID` | Yes | OAuth 2.0 client ID from Google Cloud Console |
| `GOOGLE_CLIENT_SECRET` | Yes | OAuth 2.0 client secret |
| `GROQ_API_KEY` | Yes | API key from [console.groq.com](https://console.groq.com/keys) |
| `GROQ_MODEL` | No | Groq model ID. Default: `llama-3.3-70b-versatile` |
| `ALGORITHM` | No | JWT algorithm. Default: `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | Access-token TTL in minutes. Default: `30` |
| `REFRESH_TOKEN_EXPIRE_DAYS` | No | Refresh-token TTL in days. Default: `30` |
| `APP_TIMEZONE` | No | IANA timezone for all date bucketing ("today", month bounds, statement times). Default: `Asia/Kolkata` |
| `ENABLE_DOCS` | No | Serve `/docs` and `/redoc`. Set `false` in production. Default: `true` |
| `CORS_ORIGINS` | No | JSON array of allowed origins. Default: `["*"]`. Credentials are only enabled when this is not the wildcard. |
| `DEBUG` | No | Enable SQLAlchemy query logging. Default: `false` |

> **SECRET_KEY is required and validated at startup** — the app refuses to boot if it's the placeholder or shorter than 32 characters.

---

## Quick Reference

```
POST   /auth/google                   No auth  — exchange Google ID token for token pair
POST   /auth/refresh                  No auth  — rotate refresh token for a new pair
POST   /auth/logout                   Auth     — revoke a refresh token
GET    /auth/me                       Auth     — current user profile

POST   /import/upload                 Auth     — upload PDF (multipart)
POST   /import/drive                  Auth     — import PDF from Google Drive
GET    /import/history                Auth     — list past imports
DELETE /import/{id}                   Auth     — delete import and its transactions

GET    /transactions                  Auth     — list transactions (filterable, paginated)
PATCH  /transactions/{id}/category    Auth     — update transaction category

GET    /analytics/summary             Auth     — monthly totals & averages
GET    /analytics/by-category         Auth     — spend per category (donut chart)
GET    /analytics/monthly-trend       Auth     — last 6 months spend (line chart)
GET    /analytics/top-merchants       Auth     — top 5 merchants with brand colors
GET    /analytics/spending-heatmap    Auth     — 84-value daily intensity grid

POST   /ai/chat                       Auth     — AI assistant with intent detection

GET    /splits/summary               Auth     — net balance totals (home card)
GET    /splits/friends               Auth     — friends list with per-friend balance
POST   /splits/members               Auth     — add a new friend contact
GET    /splits/groups                Auth     — all groups with balances
POST   /splits/groups                Auth     — create a group
GET    /splits/groups/{id}           Auth     — group detail + expenses + simplify hint
POST   /splits/expenses              Auth     — add expense with equal split
POST   /splits/settle                Auth     — record a payment to a friend
GET    /splits/activity              Auth     — paginated activity feed
POST   /splits/invite                Auth     — generate 7-day invite link
```
