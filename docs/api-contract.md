# API contract — MVP-0.5 (storefront v3)

This contract is shared by `backend/` and `frontend/`. A change here must update both sides in the same PR.

## Conventions

- **Base path:** `/api/v1`. All three surfaces are served from **one origin** behind Caddy:
  - buyer SPA at `/`
  - admin SPA at `/admin/`
  - API at `/api/`
  - dev-only mock gateway at `/mockpay/`
- **Auth:** server-side session.
  - Cookie `sid`: random 256-bit token, `HttpOnly`, `SameSite=Lax`, `Secure` when `APP_COOKIE_SECURE=true`. Session data lives in Redis.
  - Buyer TTL is 7 days. Staff TTL is 12 h.
- **CSRF:** every non-GET request must send the header `X-Requested-With: fetch`; otherwise the API returns `403 csrf`. The frontend client always sends it.
- **Language:** `?lang=en|zh-CN`, otherwise `Accept-Language`, otherwise `en`.
  - Localized fields come back already resolved.
  - Admin endpoints return the full i18n dict: `{ "en": "...", "zh-CN": "..." }`.
- **Money:** JSON **strings** with 2 decimals, always paired with `currency` (MVP is `"CNY"`), e.g. `"amount": "19.90"`. The backend stores integer minor units.
- **Time:** ISO-8601 UTC strings.
- **IDs:** UUID strings, except `messages.id`, which is a monotonically increasing integer used for cursors.
- **Errors:** HTTP 4xx/5xx with body `{ "error": { "code": "snake_case", "message": "human readable (en)" } }`.
  - The frontend translates by `code`.
  - Codes: `unauthorized`, `forbidden`, `csrf`, `not_found`, `validation`, `rate_limited`, `conflict`, `out_of_stock`, `invalid_state`, `quote_expired`, `upload_rejected`, plus the v3 codes below.
  - v3 codes:

    | Code | HTTP | Meaning |
    |---|---|---|
    | `pow_required` | 428 | A proof of work is required and was not sent (see *Proof of work*). |
    | `pow_invalid` | 422 | Wrong nonce, wrong scope, tampered, expired or already used challenge. |
    | `after_sales_closed` | 409 | The order's after-sales deadline has passed (or the product has no after-sales). |
    | `after_sales_open` | 409 | The order already has an open / processing after-sales ticket. |
    | `has_open_orders` | 409 | `POST /me/delete` refused: a pending, paid or manual-review order, or an open after-sales ticket exists. |
    | `invalid_password` | 403 | Wrong `current_password` / `password` on `/me/credentials` and `/me/delete`. |
    | `conflict` | 409 | Also: email can't be used (generic message "This email can't be used" on register and `/me/credentials`; it does not reveal whether the address exists), slug taken, duplicate card, more than the allowed number of pending orders (2 for instant accounts, 5 otherwise). |
- **Pagination:** `?page=1&page_size=20` returns `{ "items": [...], "total": n, "page": 1, "page_size": 20 }`.

## Proof of work (self-hosted captcha replacement)

Required on `POST /auth/instant`, `POST /auth/register`, `POST /lookup`, and on `POST /auth/login` once the same (login, IP) pair has failed 3 times in the last hour (`428 pow_required`; the retry must carry `pow`). It is **not** required on `/lookup/reveal`.

1. `GET /pow/challenge?scope=instant|register|lookup|login|halfcheck` returns `{challenge, bits, expires_at}` (`expires_at` is a Unix timestamp, TTL 120 s; default `bits` = 18, `APP_POW_BITS`). For `scope=instant` the difficulty ramps with the caller's network (/24 or /48): more than 30 instant accounts created today on the net → `bits + 4`, more than 100 → `bits + 6`. The extra bits are part of the signed challenge; verification accepts any signed `bits` ≥ the base.
2. The challenge is an opaque ASCII string `v1.<scope>.<bits>.<expires_unix>.<rand_hex16>.<mac_hex32>` signed with HMAC-SHA256 under `APP_POW_KEY`.
3. The client finds a **decimal integer** `nonce` (no sign, no leading `+`, at most 16 digits) such that
   `sha256(UTF-8("<challenge>:<nonce>"))`, read as a big-endian bit string, starts with at least `bits` zero bits. `<challenge>` is the full string from step 1.
4. The request body carries `"pow": {"challenge": "<challenge>", "nonce": "<nonce>"}`.
5. A challenge is bound to its scope and single use: it is burned in Redis (`SET NX`) when a *valid* solution is accepted. A wrong nonce does not burn it.

```js
// browser reference solver
async function solve(challenge, bits) {
  const enc = new TextEncoder();
  for (let n = 0; ; n++) {
    const d = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(`${challenge}:${n}`)));
    let z = 0; for (const b of d) { if (b === 0) { z += 8; continue; } z += Math.clz32(b) - 24; break; }
    if (z >= bits) return String(n);
  }
}
```

## Types

```ts
type Role = "buyer" | "agent" | "admin";
type User = { id: string; email: string; display_name: string; role: Role; locale: "en" | "zh-CN";
  is_instant: boolean;          // one-tap account (email may be the placeholder `<handle>@instant.invalid`)
  handle: string | null };      // `u-xxxxxxx` (instant accounts), usable as the login id

type ProductSummary = {
  id: string; title: string; cover: string | null; price: string; currency: string;
  delivery_mode: "auto_card" | "manual"; stock: number | null; // auto_card: available non-expired cards; manual: `manual_stock` (null = unlimited / n.a.)
  category: string; sold: number;
  after_sales_hours: number;    // resolved: product override, else the site default (672); 0 = none
};
type Product = ProductSummary & {
  description: string; images: string[]; status: "active" | "draft";
  delivery_format: string | null;      // labels joined by the separator, e.g. "Account----Password----2FA----Notes"; in the buyer's language (ADR-061): delivery_format_i18n[lang], else the fallback text
  delivery_separator: string;          // "----" | "|" | "," | "\t" | ":"
  redeem_url: string | null;           // https URL or site-relative path, <= 500 chars
  usage_html: string;                  // sanitized HTML, resolved to the request language
};
type AdminProduct = Omit<Product, "title" | "description" | "usage_html"> & {
  title_i18n: Record<"en" | "zh-CN", string>; description_i18n: Record<"en" | "zh-CN", string>;
  usage_i18n: Record<"en" | "zh-CN", string>;   // markdown source
  after_sales_hours: number | null;             // null = site default
  group_sort: number;                           // ascending within the list (default 0)
  floor_price: string; created_at: string;
};
type DeliveryInfo = { format_labels: string[]; separator: string; redeem_url: string | null; usage_html: string };

type Attachment = { id: string; url: string; mime: string; bytes: number;
  kind: "image" | "voice" | "file"; width?: number; height?: number; duration_ms?: number;
  name?: string };   // name: sanitized display name of kind=file (always ends in .txt)

type MessageType = "text" | "image" | "voice" | "file" | "product_card" | "quote_card" | "order_card" | "system";
type Message = {
  id: number; conversation_id: string; client_msg_id: string | null;
  sender: { id: string | null; role: "buyer" | "agent" | "system"; display_name: string };
  type: MessageType; text: string | null; attachment: Attachment | null;
  payload: ProductCardPayload | QuoteCardPayload | OrderCardPayload | FilePayload | SystemPayload | null;
  created_at: string;
};
type ProductCardPayload = { product_id: string; title: string; cover: string | null; price: string; currency: string };
type QuoteCardPayload = { quote_id: string; title: string; amount: string; currency: string; qty: number;
  note: string | null; status: QuoteStatus; expires_at: string; order_id: string | null };
type OrderCardPayload = { order_id: string; title: string; amount: string; currency: string; status: OrderStatus };
type FilePayload = { name: string; bytes: number; preview: string };   // preview = first 160 chars
type SystemPayload = { event: string; [k: string]: unknown };   // e.g. price_changed, delivered, agent_joined

type QuoteStatus = "offered" | "accepted" | "withdrawn" | "expired";
type Conversation = {
  id: string; buyer: { id: string; display_name: string };
  product: ProductCardPayload | null; status: "open" | "closed";
  assigned_agent: { id: string; display_name: string } | null;
  last_message: Message | null; unread: number; updated_at: string;
};

type OrderStatus = "pending_payment" | "paid" | "delivered" | "completed" | "cancelled" | "expired"
  | "refunded" | "manual_review";
type Order = {
  id: string; order_no: string; title: string; product_id: string | null; quote_id: string | null;
  qty: number; amount: string; currency: string; status: OrderStatus; delivery_mode: "auto_card" | "manual";
  channel: string | null; created_at: string; paid_at: string | null; delivered_at: string | null;
  expires_at: string | null; version: number;
  after_sales_until: string | null;   // set at delivery; null = no after-sales / not delivered yet
  auto_confirm_at: string | null;     // set at delivery; paused while an after-sales ticket is open
  after_sales: AfterSales | null;     // the most recent ticket of the order (any status)
  delivery_info: DeliveryInfo | null; // null when the order has no product
  manual_delivery: { text: string | null; attachment: Attachment | null } | null;
  can_reveal: boolean;   // auto_card && delivered/completed && owner
  // POST /orders and POST /quotes/{id}/accept only: shown ONCE, never returned again
  access_code?: string;
};
type LookupOrder = Order;   // same view; can_reveal means POST /lookup/reveal will work
type AfterSalesReason = "not_received" | "invalid_code" | "wrong_item" | "account_issue" | "other";
type AfterSalesStatus = "open" | "processing" | "replaced" | "refunded" | "rejected" | "resolved";
type AfterSales = {
  id: string; order_id: string; reason: AfterSalesReason; description: string;
  attachments: Attachment[]; status: AfterSalesStatus; resolution_note: string | null;
  created_at: string; updated_at: string; resolved_at: string | null;
  order_no?: string;   // staff views and SSE
};
type Site = {
  brand: string;
  announcement: { version: number; title: string; body_html: string; enabled: true } | null;
  after_sales_default_hours: number; support_hours: string;
  pages: { slug: string; title: string }[];
};
type ArticleItem = { slug: string; title: string; category: string; published_at: string | null;
  updated_at: string; views: number; pinned: boolean };
type Article = { slug: string; title: string; category: string; kind: "article" | "page"; body_html: string;
  published_at: string | null; updated_at: string; views: number };
type AgentStatus = { status: "online" | "away" | "on_hold" | "offline"; message: string | null; updated_at: string };
```

## Buyer / public endpoints

| Method & path | Body / query | Returns | Notes |
|---|---|---|---|
| POST `/auth/register` | `{email, password, display_name, locale, pow}` | `User` + sets cookie | **PoW (`register`).** Password ≥10 chars; Argon2id; rate-limited 5/min/IP; emails ending in `.invalid` are rejected |
| POST `/auth/instant` | `{pow}` | `{user: User, credentials: {login, password}}` + cookie | **PoW (`instant`).** One-tap buyer: handle `u-` + 7 base32 chars (lowercase `a-z2-7`), random 14-char password, `is_instant=true`. The password is returned **once** (`Cache-Control: no-store`). There is **no `email` field** (an unverified address on a throw-away account would allow email squatting); the stored email is the internal placeholder `<handle>@instant.invalid`, and the account can set a real email later via `/me/credentials`. Limits: 3/h and 10/day per IP; hard cap 200/day per /24 (IPv4) or /48 (IPv6), plus the PoW ramp above |
| POST `/auth/login` | `{email, password, pow?}` | `User` + cookie | `email` accepts an email **or a handle** (`u-xxxxxxx`, case-insensitive). Rate-limited 5/min/IP and 10/h per (login, IP); after 3 failures per (login, IP) the next attempt needs `pow` (`login` scope, `428 pow_required`); generic error `unauthorized` |
| POST `/auth/login` (two-factor account) | same | `{two_factor_required: true, pending_token, expires_in}`, **no cookie** | The password alone opens no session. The token lives 300 s, is single use and is worthless without a code. |
| POST `/auth/login/2fa` | `{pending_token, code}` | `User` + cookie | `code` = six digits from the authenticator app or a recovery code (`xxxxx-xxxxx`, single use). 401 `two_factor_invalid` (wrong code; counts against the login limiter), 401 `two_factor_expired` (token unknown, used, or 5 wrong codes: sign in again). Google sign-in of a two-factor account redirects to `/login#2fa=<pending_token>&next=<path>`. |
| GET `/me/2fa` | – | `{enabled, enabled_at, recovery_codes_left}` | |
| POST `/me/2fa/setup` | `{password?}` | `{secret, otpauth_uri, qr_svg}` (`no-store`) | Password required unless the account is one-tap or Google-linked. Shown once; 409 `two_factor_enabled` when already on. |
| POST `/me/2fa/enable` | `{code}` | `{enabled: true, recovery_codes: string[10]}` (`no-store`) | Ends the account's other sessions. Recovery codes are shown once. |
| POST `/me/2fa/disable` | `{code}` | 204 | Authenticator code or recovery code. 409 `two_factor_not_enabled`. |
| POST `/me/2fa/recovery-codes` | `{code}` | `{recovery_codes: string[10]}` | Authenticator code only; replaces all old codes. |
| POST `/admin/users/{id}/2fa/reset` | – | `{id, two_factor: false, removed}` | Admin only; not for oneself and not for another admin (403); ends the user's sessions and API tokens; audit severity `critical`. |
| PATCH `/me` | `{display_name?, locale?}` | `User` | Audited |
| POST `/me/credentials` | `{current_password?, email?, new_password?}` | `User` | At least one of `email` / `new_password`. `current_password` is required unless the account `is_instant`; wrong → `403 invalid_password`. Setting a real email turns an instant account into a regular one. Changing the password revokes every other session (the current one survives). 10/h/user |
| POST `/me/delete` | `{password?, confirm: "DELETE"}` | `204` | Buyers only. `password` required unless `is_instant`. `409 has_open_orders` if a `pending_payment` / `paid` / `manual_review` order or an open after-sales ticket exists. Anonymises the row (email `deleted+<id>@invalid`, name "Deleted user", unusable password hash, handle cleared, status `deleted`, closed tickets' descriptions redacted), **redacts the user's chat messages** (`text` → null, `payload = {"redacted": true}`, the attachment is dropped from the view; clients show "Message deleted"), **deletes their uploaded files** from storage (attachment rows are kept with `deleted_at`; `GET /files/{id}` → 404), revokes all sessions, audited. Audit-log rows (which include IP addresses) are retained and the privacy page says so |
| GET `/site` | `lang` | `Site` | Public. `announcement` is null unless enabled; `pages` lists published fixed pages |
| GET `/pow/challenge` | `scope=instant\|register\|lookup\|login\|halfcheck` | `{challenge, bits, expires_at}` | See *Proof of work*. 60/min/IP |
| GET `/articles` | `category, page, page_size` | Paginated `ArticleItem` | Published `kind=article` only; pinned first, then newest |
| GET `/articles/{slug}` | — | `Article` | Published articles **and pages**; counts one view per viewer per 10 min |
| POST `/lookup` | `{order_no, access_code, pow}` | `LookupOrder` | **PoW (`lookup`).** `Cache-Control: no-store`; never creates a session. 10/h/IP (every attempt counts); the check order is per-IP limit → verify code → on failure count it per `order_no:ip` (5/h) and per order across all IPs (50/h, sized against the 50-bit code); a request with the **correct** code is never blocked by those per-order counters, only wrong codes get `429` once a counter is full; unknown order and wrong code give the same `404 not_found`. `access_code` is case-insensitive and tolerates spaces/hyphens and I/L/O confusion |
| POST `/lookup/reveal` | `{order_no, access_code}` | `{cards: [{id, code}]}` | Same authentication and per-order failure rules (30/h/IP). Goes through the delivery service with the same per-order, per-buyer (the order's buyer) and global budgets as `/orders/{id}/reveal`. `no-store`; audited |
| POST `/orders/{ref}/access-code` | — | `{access_code}` | Owner only; replaces the code (the old one stops working), returned once, audited. 10/h/user |
| POST `/orders/{ref}/after-sales` | `{reason, description, attachment_ids[]}` | `AfterSales` | Owner only; order must be `delivered`/`completed` (else `invalid_state`) and `now < after_sales_until` (else `after_sales_closed`); one open ticket per order (`after_sales_open`); ≤4 own image attachments; description 1–2000 chars. Posts an `after_sales_opened` system card into the order's conversation and an SSE `after_sales` event to staff. 10/h/user |
| POST `/auth/logout` | — | `204` | |
| GET `/auth/me` | — | `User` or `401` | |
| GET `/categories` | — | `[{key, name}]` | localized |
| GET `/products` | `q, category, page, page_size` | Paginated `ProductSummary` | `q` uses PG full-text + trigram on title/description. Ordered by `group_sort`, then sold |
| GET `/products?ids=a,b,c` | ≤20 UUIDs | `{items: ProductSummary[]}` | Keeps the requested order; unknown, draft and cross-tenant ids are skipped; invalid UUID / more than 20 → `422` |
| GET `/products/recommended` | `for?, recent?, limit=8 (1–20)` | `{items: ProductSummary[]}` | score = 3·[same category as `for`/`recent`] + 2·co-purchase(90 d) + ln(1+sold_30d) + 0.5·[created < 14 d]. Excludes drafts, out-of-stock and the `for` item. Cached 5 min in Redis per input |
| GET `/products/{id}` | — | `Product` | |
| GET `/support/status` | — | `AgentStatus` | Best status across agents |
| POST `/conversations` | `{product_id?: string}` | `Conversation` | Find-or-create the buyer's open conversation. If `product_id` is given and differs from the last product card, append a `product_card` message |
| GET `/conversations` | — | `Conversation[]` | Only the buyer's own |
| GET `/conversations/{id}/messages` | `after_id?, before_id?, limit≤100` | `Message[]` ascending | Participants only |
| POST `/conversations/{id}/messages` | `{client_msg_id, type: "text"\|"image"\|"voice"\|"file", text?, attachment_id?}` | `Message` | Idempotent on `(sender, client_msg_id)`; text ≤2000 chars; 30/min/user. `type=file` needs a `kind=file` attachment of the sender; the message `payload` is `{name, bytes, preview}` and `text` is null |
| POST `/conversations/{id}/read` | `{message_id}` | `204` | |
| POST `/uploads` | multipart `file`, `kind=image\|voice\|file` | `Attachment` | Image ≤8 MB (jpeg/png/webp/gif first frame), re-encoded, EXIF stripped. Voice ≤1 MB (webm/ogg/mp4/mpeg magic bytes) plus `duration_ms` form field ≤60000. **`kind=file`**: plain text only — valid UTF-8, no NUL, ≤256 KB; stored as `text/plain`; `name` = sanitized basename forced to `.txt` (≤100 chars) |
| GET `/files/{id}` | — | bytes | Auth: owner, conversation participant or staff. `nosniff`, `CSP: sandbox`. Images are `inline`; voice and text files are `attachment` (text: `text/plain; charset=utf-8`, `filename*=UTF-8''<name>`). Product images are public |
| GET `/stream` | — | `text/event-stream` | Events: `message` (Message), `conversation` (Conversation), `order` (Order), `agent_status` (AgentStatus), `after_sales` (AfterSales, own tickets). Heartbeat comment every 15 s. Clients fall back to polling `messages?after_id` every 4 s. `order` events are also emitted when an order auto-completes |
| POST `/quotes/{id}/accept` | — | `Order` + `access_code` | Buyer of that conversation only; status `offered` and not expired; creates a `pending_payment` order with `amount = quote.amount`; posts an `order_card`; quote becomes `accepted` |
| POST `/orders` | `{product_id, qty, src?}` | `Order` + `access_code` | Buy-now at list price; `qty` 1–10; for `auto_card`, checks available (non-expired) stock. For `manual` products with a finite `manual_stock` the quantity is reserved (decremented under a product row lock) and `409 out_of_stock` is returned when insufficient; cancel/expiry give it back once, paid orders keep it (also applies to `/checkout` and quote accept). `src` is a traffic tag stored as `orders.source`; it is lowercased and **silently dropped** unless it matches `[a-z0-9_-]{1,32}`. `access_code` (10 Crockford base32 chars) is returned **only here** (and on quote accept / rotation) |
| GET `/orders` | `page, page_size` | Paginated `Order` | Own orders only |
| GET `/orders/{id}` | — | `Order` | Owner only |
| POST `/orders/{id}/pay` | `{channel: "zpay_alipay"\|"usdt_arbitrum"\|"usdt_xlayer"\|"usdt_trc20"}` | `{pay_url}` | Only `pending_payment`; `zpay_alipay` builds a signed `submit.php` URL; a `usdt_*` channel opens a BEpusdt transaction and returns our own page `/pay/usdt/{order_no}` (same-origin). Disabled channel (USDT is off by default) or BEpusdt not configured -> 503 `unavailable` |
| POST `/orders/{id}/reveal` | — | `{secrets: string[], cards: [{id, code}]}` | Proxied to the delivery service; owner + `can_reveal`; 10/h/order; audited. Voided (replaced/defective) cards are never returned |
| POST `/orders/{id}/confirm` | — | `Order` | `delivered` → `completed` |
| GET `/pay/notify/zpay` | ZPay query params | `text/plain` `success` \| `fail` | Full pipeline (architecture §7). POST also accepted. A notify for an already `refunded` order with the same `trade_no` as its payment is a benign duplicate (`success`, no state change, no critical audit); a different `trade_no` stays a critical `payment.unexpected_state` audit |
| POST `/pay/notify/bepusdt` | BEpusdt JSON body (`trade_id, order_id, amount, actual_amount, token, block_transaction_id, status, signature, ...`) | `text/plain` `ok` \| `fail` | USDT notify (internal network). Pipeline: pinned-MD5 signature (constant time) -> `order_id` is this tenant's order/checkout -> `status` (1/3: `ok`, no change) -> `amount` (CNY) exact Decimal == order amount (else manual review) -> server-to-server `POST {BEPUSDT_URL}/api/v1/pay/info` must confirm status 2, same `order_id`, `money`, `fiat=CNY`, network == order channel -> row lock + state machine + `UNIQUE(channel, trade_id)` + outbox. `ok` only for processed or idempotent duplicates; `fail` makes BEpusdt retry. Exempt from CSRF and the global rate limit |
| GET `/pay/usdt/{no}` | — | `UsdtPayView` | Owner of that order (`G...`) or checkout (`C...`) only, else 404. `{channel, label, network, address, usdt_amount, fiat_amount_minor, currency, expires_at, seconds_left, expired, status, qr_svg, sim_url?}`; `usdt_amount` is the exact amount to send, `status` is the order/checkout status (the page polls it), `qr_svg` is a server-generated QR of the address (render through an `<img>` data URI), `sim_url` only in dev/demo. 404 when no live attempt exists (press pay again) |
| GET `/pay/return/zpay` | ZPay query params | `302` → `/orders/{out_trade_no}` | **Display only**, never fulfils |

## Markdown fields

All `*_html` fields (articles, announcement, product usage) are rendered server-side from markdown with raw HTML disabled and an `nh3` allowlist. `<img src>` is limited to same-origin `/api/v1/files/<uuid>`; external image URLs are dropped (no IP leak or tracking beacon). Links are `http(s)`/`mailto` with `rel="noopener noreferrer nofollow"`.

**Redacted messages.** After the author deletes their account, `Message.payload` is `{"redacted": true}`, `text` is null and `attachment` is null; `type` is unchanged.

## Admin endpoints (`/api/v1/admin/*`, role `agent` or `admin`)

| Method & path | Body / query | Returns | Role |
|---|---|---|---|
| GET `/admin/stats` | — | `{orders_today, revenue_today, pending_payment, awaiting_manual, open_conversations, low_stock: ProductSummary[]}` | agent |
| GET `/admin/products` | `q, status, page` | Paginated `AdminProduct` | agent |
| POST `/admin/products` | `AdminProduct` fields (no id); optional `delivery_format`, `delivery_format_i18n` (`{en?, zh-CN?}`, each like `delivery_format`; PATCH `{}` clears it; 422 `delivery_format_mismatch` when the fallback text and the languages name different numbers of labels, ADR-061), `delivery_separator`, `redeem_url`, `usage_i18n`, `after_sales_hours`, `group_sort` | `AdminProduct` | admin. `redeem_url` must be `https://` (no userinfo) or a `/relative` path, ≤500 chars. `usage_i18n` markdown is sanitized to `usage_html` |
| PATCH `/admin/products/{id}` | partial | `AdminProduct` | admin |
| DELETE `/admin/products/{id}` | — | `204` (soft delete → draft) | admin |
| POST `/admin/products/{id}/images` | multipart `file` | `{url}` | admin |
| POST `/admin/products/{id}/cards/import` | `{lines: string, note?, expires_at?}` (one code per line) | `{imported, duplicates, rejected, batch_id}` | **admin only**; ≤5000 lines/request; sealed immediately; audited. Creates a batch (`batch_id` is null when nothing new was imported). `expires_at` = ISO datetime or a bare `YYYY-MM-DD` ("valid through that day", UTC), must be in the future. A line may end in `\|exp=YYYY-MM-DD` (overrides the batch expiry); the suffix is stripped **before** sealing and fingerprinting, an invalid date rejects the line |
| GET `/admin/products/{id}/cards` | `status, batch_id, expiring_days, order_no, page` | Paginated `CardRow` | admin; plaintext never returned. `expiring_days=N` = available cards expiring within N days |
| GET `/admin/products/{id}/batches` | — | `{items: BatchRow[]}` | admin. `BatchRow = {id, note, count, expires_at, created_by, created_at, available, reserved, sold, void, expiring_7d}` |
| POST `/admin/cards/find` | `{lines: string[] (1–100), by: "content"\|"first_field"}` | `{items: FoundCard[], missing}` | admin. Matches by keyed fingerprint (content, `\|exp=` suffix ignored) or by `lookup_fp` = HMAC(fp_key, tenant ‖ 0x1e ‖ casefold(first field)) — the line **is** the first field. `FoundCard = CardRow & {line, product_id, product_title_i18n}`; `missing` = lines without a match. Never decrypts. 120/h. Rate limit 30/h per staff member. Audited as `cards.find` with counts only (`lines`, `found`, `missing`, `mode`), never the pasted values |
| POST `/admin/cards/void` | `{ids[] \| batch_id, reason}` | `{voided}` | admin. Exactly one of `ids` (≤1000) / `batch_id`; only `available`/`reserved` cards are voided (`void_reason`=`reason` ≤64 chars). Audited |
| POST `/admin/cards/{id}/replace` | `{code}` | `CardRow` (the new card) | admin. Seals a new card (same product, batch and expiry unless `\|exp=` given) and voids the old with `void_reason=replaced`, `replaced_by`. Only `available`/`reserved` (`409 conflict` otherwise; duplicate → `409`) |
| GET/PUT `/admin/site` | PUT: `{announcement?: {enabled?, title_i18n?, body_i18n?}, after_sales_default_hours?, auto_confirm_hours?: {manual, auto_card}, support_hours?: {en, zh-CN}}` | `{announcement: {version, enabled, title_i18n, body_i18n, body_html_i18n}, after_sales_default_hours, auto_confirm_hours, support_hours, defaults}` | **admin only**; partial update. `announcement.version` increases when the title or body changes or when it is re-enabled; body markdown is sanitized to `body_html_i18n`. Audited |
| GET `/admin/articles` | `status, kind, category, q, page` | Paginated `AdminArticle` | **admin only** |
| POST `/admin/articles` | `{slug, kind?, category?, title_i18n, body_i18n?, status?, pinned?}` | `AdminArticle` | slug `[a-z0-9][a-z0-9-]{0,62}`, unique per tenant (`409`); body is markdown, rendered + sanitized server-side. `AdminArticle = {id, slug, kind, category, title_i18n, body_i18n, body_html_i18n, status, pinned, views, published_at, created_at, updated_at}` |
| GET / PATCH / DELETE `/admin/articles/{id}` | PATCH: any create field | `AdminArticle` / `204` | Fixed pages (`kind=page`) cannot be deleted (`422`). Audited |
| GET `/admin/after-sales` | `status, page` | Paginated `StaffAfterSales` | staff. `StaffAfterSales = AfterSales & {order: {id, order_no, title, status, delivery_mode, qty, amount, currency, delivered_at, after_sales_until}, buyer: {id, display_name, email}, resolved_by}` |
| GET `/admin/after-sales/{id}` | — | `StaffAfterSales` | staff |
| POST `/admin/after-sales/{id}/action` | `{action: "processing"\|"replace"\|"refund"\|"reject"\|"resolve", note?, delivery_text?, card_ids?}` | `StaffAfterSales` | staff; **`refund` is admin only** (`403` for agents; also enforced inside the service). From the 3rd `replaced` ticket of an order on, `replace` is admin only too (`403 forbidden`). Open or processing tickets only (`invalid_state`). `reject` needs `note`. `replace` on a manual order needs `delivery_text` (replaces the order's delivery text; ticket → `replaced`). `replace` on an auto_card order enqueues outbox `delivery.replace` and the ticket becomes `processing`; the delivery worker voids the reported cards (`card_ids`, default all of the order's current, non-void cards; ids that are not one of those → `422 validation`, as is an order with no replaceable cards) with `void_reason=defective`, claims new ones for the same order, writes new delivery rows and sets the ticket `replaced` (no stock → ticket stays `processing`, audit `delivery.replace_out_of_stock`; nothing replaceable when the worker runs → audit `delivery.replace_no_cards` plus an `after_sales_replace_failed` system message). The outbox payload carries the staff `actor_id`/`actor_role`: the worker writes them to the `aftersales.replaced` audit row and sets `resolved_by`/`resolved_at`. `refund` marks the order `refunded` and posts a balanced reversal ledger transaction (money goes back through the Alipay console in MVP). Closing a ticket sets `order.auto_confirm_at = max(old, now + 24 h)`. Every action is audited and posts a system message into the order conversation |
| GET `/admin/orders` | `status, q, page` | Paginated `Order & {buyer: {id, email, display_name}, source}` | agent |
| GET `/admin/orders/{id}` | — | same + `events: [{from, to, actor, reason, at}]` | agent |
| PATCH `/admin/orders/{id}/price` | `{amount, reason}` | `Order` | agent; only `pending_payment`; `amount ≥ floor_price × qty` if a product is linked; `version++`; audited; posts a `system` message `price_changed` |
| POST `/admin/orders/{id}/deliver` | `{text, attachment_id?}` | `Order` | agent; manual orders in `paid` → `delivered` |
| POST `/admin/orders/{id}/cancel` | `{reason}` | `Order` | agent; only `pending_payment` |
| GET `/admin/conversations` | `filter=all\|mine\|unassigned, status=open\|closed, page` | Paginated `Conversation` | agent |
| GET `/admin/conversations/{id}/messages` | same as buyer | `Message[]` | agent |
| POST `/admin/conversations/{id}/messages` | same as buyer | `Message` (sender role `agent`) | agent |
| POST `/admin/conversations/{id}/assign` | `{agent_id: string\|null}` | `Conversation` | agent |
| POST `/admin/conversations/{id}/close` | — | `Conversation` | agent |
| POST `/admin/conversations/{id}/quotes` | `{title, amount, qty, note?, product_id?, expires_in_minutes (5–1440)}` | `QuoteCardPayload` + posts a `quote_card` | agent |
| POST `/admin/quotes/{id}/withdraw` | — | `QuoteCardPayload` | agent |
| GET `/admin/agent/status` / PUT `/admin/agent/status` | `{status, message?}` | `AgentStatus`; with no row yet the default is `on_hold` for an agent and `offline` for an admin — never `online` | agent (own status) |
| GET `/admin/agents` | — | `[{id, display_name, status}]` | agent |
| GET `/admin/reply-templates` | — | `[{id, title, body, sort, shared}]` — shared ones plus the caller's own | agent |
| POST `/admin/reply-templates` | `{title (≤60), body (≤2000), shared?}` | `ReplyTemplate` (201) | agent; `shared` admin only |
| PUT `/admin/reply-templates/{id}` | `{title, body}` | `ReplyTemplate` | owner; shared ones admin only |
| DELETE `/admin/reply-templates/{id}` | — | 204 | owner; shared ones admin only |
| GET `/admin/stream` | — | SSE: all conversation, message, order and `after_sales` (StaffAfterSales) events for the tenant | agent |
| GET `/admin/ledger` | `page` | Paginated `{txn_id, at, account, amount, currency, memo, order_id}` | admin |
| GET `/admin/audit` | `page` | Paginated `{at, actor, action, target, ip, detail}` | admin |

## Commerce v4 additions (cart, channel fee, cancel, order information, rate limit)

Spec: [review-v4.md](review-v4.md). These rows extend or override the tables above.

**Error envelope.** Machine-readable extras are echoed flat inside `error` and mirrored in `error.data`: `{"error": {"code": "pay_via_checkout", "message": "...", "checkout_no": "C...", "data": {"checkout_no": "C..."}}}`. New codes: `fee_channel_mismatch` 409, `pay_via_checkout` 409 `{checkout_no}`, `already_paid` 409, `buyer_input_required` 422, `out_of_stock` 409 `{product_id}`.

**Money.** `amount = subtotal + fee`, `fee = ceil(subtotal * permille / 1000)` (integer maths), computed by the server at order creation with the channel rate in `tenants.settings.payments.channels` (default `zpay_alipay` enabled at 30 permille; 0-200). `orders.fee_permille` records the applied rate.

**OrderView additions:** `subtotal, fee, fee_rate ("3%"), checkout_no|null, buyer_input|null (owner and staff only), cancel_reason|null`.
**Product additions:** `description_html` (markdown rendered at write time), `buyer_input` (public config resolved to the request locale, or `null` when the popup is off): `{enabled, required, multiline, max_len, title, prompt, placeholder}`; an empty title falls back to "Order information" / 「下单信息」.
**AdminProduct addition:** `buyer_input` in the i18n form `{enabled, required, multiline, max_len (1-4000), title_i18n, prompt_i18n, placeholder_i18n}` (each text <= 1000 chars) or `null`; PATCH with `null` clears it.

| Method & path | Body / query | Returns | Notes |
|---|---|---|---|
| GET `/site/payment-channels` | `lang` | `[{id, label, fee_rate, permille}]` | Enabled channels only. Shown, never trusted |
| GET `/site` | | + `support: {welcome, quick_questions[]}` | Resolved to the locale (quick questions fall back to `en` when empty) |
| POST `/cart/quote` | `{items: [{product_id, qty (1-10), buyer_input?}]}` (1-20) | `{lines: [{product_id, title, cover, unit_price, currency, stock, available, max_qty, needs_input, input_missing, qty, line_subtotal}], subtotal, fee, fee_rate, total, currency}` | No login. Unavailable lines (unknown/draft product, `qty > max_qty`) are flagged `available:false` and left out of the totals. `needs_input` = popup enabled and required; `input_missing` (extra) = required but the request line carried no value. `fee` is the sum of per-line ceilings, i.e. exactly what checkout charges |
| POST `/checkout` | `{items: [{product_id, qty, buyer_input?}], source?}` | `{checkout: CheckoutView, orders: OrderView[], access_codes: {order_no: code}}` | One order per line + one `checkouts` row, one transaction. 409 `out_of_stock` `{product_id}` (stock summed per product), 422 mixed currency / `buyer_input_required`, 404 unknown/draft product, 409 when the open-payables cap (pending single orders + pending checkouts) is reached. Access codes are returned once |
| GET `/checkouts/{no}` | | `CheckoutView` | Owner only (404 otherwise) |
| POST `/checkouts/{no}/pay` | `{channel}` | `{pay_url}` | `out_trade_no = checkout_no`, `money = checkout.amount`; checkout and every order must be `pending_payment` and unexpired (else 409 `invalid_state`) |
| POST `/checkouts/{no}/cancel` | `{reason?}` | `CheckoutView` | See *Cancel* |
| POST `/orders/{ref}/pay` | | | An order with a `checkout_id` gets 409 `pay_via_checkout` `{checkout_no}`; a channel whose rate differs from `order.fee_permille` re-applies that channel's fee server-side while the order is `pending_payment` and unpaid (audited `order.fee_recomputed`, `version`++, buyer system message `price_changed` if the amount changed; a previous USDT attempt is dropped, an old pay URL's notify lands in manual review via the amount-mismatch path); 409 `invalid_state` once a payment was recorded or the order is not pending (`fee_channel_mismatch` is no longer raised); a disabled channel 503. Same for `POST /checkouts/{no}/pay` |
| POST `/orders` | + `buyer_input?` | | Validated against the product config; ignored when the product has no popup |
| POST `/orders/{ref}/cancel` | `{reason?}` (<= 200) | `OrderView` | See *Cancel* |
| PATCH `/orders/{ref}/input` | `{buyer_input}` | `OrderView` | Owner; `pending_payment` or `paid`; if `paid` a new buyer chat message "(updated)" is posted |

`CheckoutView = {checkout_no, status (pending_payment|paid|cancelled|expired|manual_review), amount, currency, expires_at, order_nos[], subtotal, fee, fee_rate, channel, paid_at, created_at}`.

**Cancel.** Only `pending_payment`. An order inside a checkout cancels the WHOLE checkout. If a pay URL was ever issued (`channel` set) the gateway is re-queried FIRST (no row locks held): paid -> settled through the normal settlement path and the call answers 409 `already_paid`; query failure -> 503 (retry). Effects: orders `cancelled` + `cancel_reason`, order events, audit, system message `order_cancelled` (`payload.by = "buyer"|"staff"`, text "Order cancelled by buyer" / "Order closed by support: <reason>"). A later notify still records the money and moves the order to `manual_review`.

**Buyer input.** Trimmed, control characters other than `\n\t` stripped, `max_len` enforced (422), required empty -> 422 `buyer_input_required`. Stored in `orders.buyer_input` (plaintext behind RLS, MVP; a follow-up issue tracks encryption at rest). Never logged, never in audit rows (they record `{"buyer_input": true}`). After a successful (non-late) payment a `text` message from the BUYER (`📝 Order G... · <title>\n<value>`, truncated to 2000 chars) is posted into the buyer's open conversation (created if needed), idempotent per order.

**Notify.** `out_trade_no` starting with `C` takes the checkout path with the same pipeline (signature, pid, exact amount vs `checkout.amount_minor`, status, re-query, replay guard), then one `Payment(checkout_id)` and the same per-order transition for each member. If the checkout itself is expired/cancelled every member is late (`manual_review`, money recorded, nothing fulfilled).

**Ledger per payment:** `gateway_clearing:zpay +amount` (`gateway_clearing:bepusdt` for `usdt_*` channels, memo `bepusdt payment ...`, no gateway-cost entry), `sales_revenue -subtotal`, `surcharge_revenue -fee` (fee > 0) plus the unchanged gateway-cost entry. Refund reversal: `sales_revenue +subtotal`, `surcharge_revenue +fee`, `gateway_clearing:zpay -amount`.

| Admin method & path | Body | Returns | Notes |
|---|---|---|---|
| GET/PUT `/admin/site` | + `payments: {channels: {zpay_alipay: {enabled, surcharge_permille (0-200)}}}`, `support: {welcome_i18n: {en, zh-CN}, quick_questions_i18n: {en: string[], zh-CN: string[]}}` (<= 6 each, <= 60 chars), `rate_limit: {enabled, limit (10-10000), window_s (1-3600)}` | same keys | Partial update. `rate_limit` is also mirrored to Redis `cfg:ratelimit:<tenant_id>` |
| GET `/admin/orders` | `q` also matches `checkout_no` | rows + `subtotal, fee, fee_rate, checkout_no, buyer_input, cancel_reason` | |
| GET `/admin/orders/{id}` | | + `checkout_orders: [{id, order_no, title, amount, status}]` (when in a checkout), `payment: {channel, trade_no, amount, currency, scope: "order"|"checkout", at}|null` | |
| PATCH `/admin/orders/{id}/price` | `{amount, reason, remove_markup?: false, confirm_open_payment?: false}` | `Order` | `amount` is the new SUBTOTAL; the fee is recomputed at the order's rate. v5.1: allowed on promo / reseller-markup orders: the promo is released (discount 0) and the markup becomes `min(old, subtotal - floor*qty)` (>=0), or 0 with `remove_markup`. Errors: 409 `reprice_checkout_member`, 409 `reprice_not_goods`, 409 `invalid_state` (not pending), 422 `reprice_below_floor`, 409 `reprice_open_payment` (ADR-058: an unexpired pay attempt is open; resend with `confirm_open_payment: true`); audit detail carries old/new discount and markup, the old subtotal / fee and `open_payment` |
| POST `/admin/orders/{id}/cancel` | `{reason}` (required, 1-500) | `Order` | Same rules as the buyer cancel (whole checkout, gateway re-query first) |
| POST `/admin/conversations/{id}/messages` | `{client_msg_id, type: "product_card", product_id}` | `Message` | Staff only (buyers get 422). Payload built by the server from the active product of the same tenant (404 otherwise) |
| POST `/admin/content/images` | multipart `file` | `{id, url: "/api/v1/files/<id>"}` | Staff. Same pipeline as every image (magic bytes, re-encode, EXIF strip, 8 MB); stored as a public attachment |

**Global access-frequency limit** (default OFF): per-IP fixed window on `/api/*`, except the notify path, `/api/v1/realtime/*`, `/api/v1/admin/*` and non-`/api` paths (`/healthz`). Over the limit: HTTP 429, `Retry-After`, body exactly `{"code":429,"msg":"Access is too frequent. Please try again later."}` (not the error envelope). Fails open on Redis errors; config cached in-process 5 s.

## Product import (v5, admin only, 30 req/min per admin)

- `POST /admin/products/import/fetch` `{url}` -> `ImportDraft`. Server-side SSRF-safe fetch
  (`app/core/safefetch.py`: http/https, ports 80/443/8080/8443, every resolved IP must be public,
  connection pinned to the vetted IP, redirects <= 3 re-vetted, 10 s, 3 MB). Audited as
  `product.import_fetch` with `target = host:<hostname>` only. Refusals: 422 `unsafe_url` /
  `fetch_failed`; 429 when rate limited.
- `POST /admin/products/import/parse` `{text?, html?, base_url?}` -> `ImportDraft` (422 when both empty).
- `POST /admin/content/images/fetch` `{url}` -> `{id, url}` (same as `POST /admin/content/images`;
  8 MB cap, then the normal magic-byte / re-encode / EXIF-strip pipeline).
- `ImportDraft = {title, description_md, images:[{url, alt}], price_minor|null, currency, source_url|null,
  site|null, suggested_price_minor|null, warnings:[code]}`. `suggested_price_minor` =
  round-up(cost + markup, `import.round_to_minor`) from settings section `import`.
  Warning codes: `no_title`, `no_price`, `no_description`, `no_images`, `paste_page` (client-rendered
  site: ask the admin to paste the page instead). Image URLs in the draft are remote; the UI
  uploads the chosen ones via `images/fetch` and rewrites the description.
- Adapters: gmailbuy.com, maitg.com (server-rendered), go.ka8.ai (public JSON API
  `/api/v1/public/products/<slug>`; falls back to `paste_page` if the site blocks the server).

## Internal (never routed by Caddy)

| Service | Endpoint | Purpose |
|---|---|---|
| api `:8081` (loopback/internal listener) | GET `/internal/tls/ask?domain=` | Caddy on-demand TLS permission: `200` only for verified active `custom_domains` |
| delivery `:8001` | POST `/internal/reveal` `{order_id, buyer_id}` + header `X-Internal-Token` | Decrypt delivered codes for the owner |
| mockpay `:8002` | `/submit.php`, `/api.php?act=order` | ZPay simulator (dev/demo only) |

## SSE event format

```
event: message
data: {"conversation_id":"…","message":{…Message}}

event: order
data: {…Order}
```

## System message events (v3 additions)

`payload.event` values that the client translates (English fallback text is always present): `after_sales_opened`, `after_sales_replaced`, `after_sales_refunded`, `after_sales_rejected`, `after_sales_resolved`, `after_sales_replace_failed` (each with `order_id`, `after_sales_id`; `note` where given). `delivered` always carries `order_id`; for manual delivery it also carries `delivered_at` (ISO). `completed` carries `auto: true` when the order was auto-confirmed.

## Background jobs (API expiry loop, every `APP_EXPIRY_INTERVAL_S` = 60 s)

- Every minute: expire unpaid orders; auto-complete `delivered` orders past `auto_confirm_at` unless a ticket is `open`/`processing`.
- Hourly: void expired `available` cards (`void_reason=expired`); anonymise instant accounts older than 7 days without a paid order.
- Delivery worker: `order.paid` (claims only non-expired stock; sets `after_sales_until` and `auto_confirm_at`) and `delivery.replace`.

## Configuration added in v3

| Variable | Default | Purpose |
|---|---|---|
| `APP_POW_KEY` | dev: derived | base64 ≥32 bytes, signs PoW challenges. **Required in prod** (generated by `deploy/bootstrap.sh`) |
| `APP_LOOKUP_KEY` | dev: derived from the PoW key | base64 ≥32 bytes, HMAC key of order access codes. **Required in prod** (the API fails fast at startup) |
| `APP_POW_BITS` / `APP_POW_TTL_S` | 18 / 120 | difficulty / challenge lifetime |
| `APP_BRAND_NAME` | `Kesiv` | `Site.brand`, seed tenant name |
| `APP_INSTANT_PER_IP_HOUR` / `_DAY` / `APP_INSTANT_PER_NET_DAY` | 3 / 10 / 200 | instant-account limits (net = hard cap per /24 or /48) |
| `APP_INSTANT_RAMP_1` / `_2` | 30 / 100 | instant accounts today on the net above which PoW gets +4 / +6 bits |
| `APP_LOOKUP_FAILURES_PER_ORDER_HOUR` / `APP_LOOKUP_FAILURES_GLOBAL_ORDER_HOUR` | 5 / 50 | wrong codes per (order, IP) / per order per hour |
| `APP_MAX_PENDING_ORDERS_INSTANT` | 2 | unpaid orders per instant account (registered: `APP_MAX_PENDING_ORDERS`=5) |
| `APP_INSTANT_PURGE_DAYS` | 7 | purge window for unpaid instant accounts |
| `APP_LOOKUP_PER_IP_HOUR` | 10 | `/lookup` attempts per IP |

## v5 core additions (settings center, categories, archive, security)

Errors as always `{error:{code,message}}`. New codes: `feature_disabled` (403), `turnstile_failed` (400), `invalid_code` (400), `terms_required` (422), `category_in_use` (409), `product_in_use` (409), `oauth_failed` (400).

**Public**
- `GET /site` adds `features{registration,guest_checkout,cart,promo_codes,resellers,voice_messages,lookup,google_login}`, `general{site_name,subtitle,site_name_i18n,logo_url,contact,footer}`, `legal{enabled,mode,updated_at,pages[{slug,title}]}`, `turnstile{enabled,site_key,actions}` (enabled only when a secret is configured), `google_login:bool`, `delivery{manual_eta_hours,manual_note}` (`{hours}` substituted client-side). `storefront` is added by the reseller work.
- `GET /catalog/categories` (alias `/categories`) -> `[{slug,key,name,icon}]`, enabled only. Products of a disabled category are hidden from list/search/recommended; their page still loads.
- Product payloads: `delivery_eta_hours` (manual only; product value else site default). Never `cost_minor`/`source_url`.
- Order payloads: `delivery_eta_hours`, `delivery_deadline` (manual; `paid_at + eta`, null until paid).
- `POST /cart/quote` lines add `unavailable_reason: archived|unpublished|out_of_stock|null`.
- `POST /auth/login|register|instant` accept `turnstile_token`; `POST /lookup` takes header `X-Turnstile-Token` (each token is single use; request a fresh one per call).
- `POST /auth/register` also `email_code` (required when `security.email_verify_on_register`) and `agree_terms` (required when `legal.enabled`); 403 `feature_disabled` when registration is off.
- `POST /auth/email-code` `{email, purpose: register|reset, turnstile_token?}` -> 204 always (403 `feature_disabled` when email is not enabled). Turnstile action: `register` / `password_reset`.
- `POST /auth/password-reset` `{email, code, new_password}` -> 204; revokes all sessions. Buyers only. No Turnstile on this step (the code is the proof).
- `GET /auth/oauth/google/start?next=/path` -> 302 Google; `GET /auth/oauth/google/callback` -> 302 `next` (relative only) with session cookie. Staff accounts: 403.

**Admin** (admin role unless noted)
- `GET/POST /admin/categories`, `PATCH/DELETE /admin/categories/{id}`; body `{slug, name_i18n{en,zh-CN}, icon?, sort?, enabled?}`; slug immutable; list is staff-readable and includes `products` count.
- `DELETE /admin/products/{id}` archives (204); `?hard=true` deletes if unreferenced else 409 `product_in_use`; `POST /admin/products/{id}/restore` -> draft view; `POST /admin/products/bulk` `{ids<=200, action: publish|unpublish|archive|restore|set_category, category?}` -> `{updated}`. List `status=archived`; default list excludes archived. Product create/patch/views add `delivery_eta_hours` (1-720, null = site default), `cost_minor`, `source_url` (http/https), view also `archived_at`.
- `GET /admin/site` returns every section: `general, legal, features, security, defaults, email, delivery, import, resellers, audit, email_templates`, plus `secrets{turnstile_secret|google_client_secret|smtp_password: {configured, last4}}` and `zpay{configured, pid_last4}`. `defaults` = v5 user defaults (`locale, max_pending_orders, order_timeout_minutes`) plus the legacy factory-default keys. `PUT /admin/site` takes any subset of the sections (each field optional; `import` is the JSON key of the import section).
- `security.staff_ip_allowlist: string[]` (v5.2): IPs or CIDRs, max 50, invalid entry -> 422. A request whose trusted-proxy client IP matches skips Turnstile and the global rate limit (mirrored to Redis `cfg:ratelimit:<tenant>` as `staff_ips` on save). Over the global limit, a request with a valid staff (agent/admin) session cookie is also let through. The admin login sends `turnstile_token` when `/site` reports `login` protected.
- `PUT /admin/site/secrets` `{name, value|null}` -> `{secrets}`; write-only.
- `POST /admin/site/email/test` `{to, template?: verify_code|password_reset|order_paid|order_delivered, locale?}` -> `{ok, error?}` (`error` in connect_failed|auth_failed|rejected|send_failed).
- Secret name `telegram_bot_token` is accepted by `PUT /admin/site/secrets` (write-only, `last4` only).
- Settings section `notifications` (GET/PUT `/admin/site`, admin only; not in the public site): `telegram_enabled` (bool), `telegram_chat_ids` (<=10 integer strings, 422 otherwise), `event_order_paid|event_chat_message|event_after_sales|event_payment_review|event_reseller_application|event_low_stock` (bool, default true).
- `POST /admin/site/telegram/test` (admin only, 5 per 10 min, audited) -> `{ok, error?}` (`error` in no_token|no_chat|send_failed). Ignores the enable/event toggles.
- Telegram messages are sent off the request path, never raise, and carry order no, title, amount, admin link only (buyer email masked, no card secrets). Throttles: chat 5 min per conversation, low stock (<3) 1 h per product, order/payment/after-sales/reseller events once per entity.
- Email templates: `email_templates.<kind> = {subject_i18n:{en,zh-CN}, body_i18n:{en,zh-CN}}`; `PUT` partial; an empty string resets that locale to the built-in default. Placeholders `{site_name} {code} {minutes} {order_no} {order_url} {title} {amount}`; unknown ones stay literal. Bodies are plain text/markdown (HTML part sanitized).
- `GET /admin/audit` + `action` (prefix), `actor` (email substring), `target`, `severity`, `since`, `until`; items add `id, severity, before, after`. `GET /admin/audit.csv` (same filters, <= 10 000 rows).
- `GET /admin/orders?overdue_manual=true`.

**Jobs:** order emails (`email.order` outbox rows, paid + delivered, verified non-instant buyers, never card secrets) and the daily audit retention purge run in the API jobs loop.


## Commerce v5 additions (promo codes, resellers) — backend `feat/v5-be-com`

Authoritative spec: [review-v5.md](review-v5.md) §6, §7, §12. Errors use the usual envelope.

**Promo codes.** `POST /promo/validate` `{code, items:[{product_id, qty}], turnstile_token?}` ->
`{code, discount_minor, eligible_subtotal_minor, description}`; 20/min per user/IP. 422 codes:
`promo_invalid | promo_not_started | promo_expired | promo_exhausted | promo_user_limit |
promo_min_subtotal | promo_not_applicable`. `promo_code?` is accepted by `POST /orders`,
`POST /cart/quote` (never errors: result in `promo: null | {code, discount_minor} | {error}`) and
`POST /checkout`. Quote adds `discount`, `discount_minor`, per-line `discount_minor`, `promo`;
`total = subtotal - discount + fee` (fee per line on the discounted line). Order and checkout
views add `kind`, `discount`, `discount_minor`, `promo_code`, `reseller` (`null | {store_name}`;
staff also `slug`); checkout view adds `discount`, `discount_minor`. Promo is `promo_not_applicable`
on reseller storefronts and quote orders. Toggles: `features.promo_codes`, `features.cart`
(403 `feature_disabled`).

Admin (admin role): `GET/POST /admin/promo-codes`, `GET /admin/promo-codes/generate` -> `{code}`,
`PATCH /admin/promo-codes/{id}` (code immutable), `GET /admin/promo-codes/{id}/redemptions`.
Create body: `{code?, kind: percent|fixed, value (percent = permille), min_subtotal_minor,
max_discount_minor?, starts_at?, ends_at?, usage_limit?, per_user_limit, product_ids,
category_slugs, enabled, note?}`.

**Storefront.** Resolved from Host `{slug}.{resellers.base_domain}` else `X-Storefront: {slug}`
(only when `features.resellers`; non-active slug = main store). Catalog list/detail/ids/
recommended, cart quote, `POST /orders`, `POST /checkout` use storefront prices (base + markup;
hidden products 404). `GET /site` adds `storefront: null | {slug, store_name, logo_url, welcome,
white_label: true}`, overrides `brand` with the store name, and `resellers: {base_domain, link_mode}` when the
feature is on. New conversations record `reseller_id`.

**Reseller center** (`features.resellers`, else 403): `GET /reseller/me` (`null` if none),
`POST /reseller/apply` `{slug, store_name, contact?, turnstile_token?}` -> me view +
`signup_order` (order view; pay with `POST /orders/{no}/pay`) + `order_no`; errors `slug_taken`,
`slug_reserved`, `reseller_exists`. `PATCH /reseller/me`; `GET /reseller/products?q&page` (items
`{id, product_id, title, cover, base_price(_minor), markup_kind, markup_value, markup_minor,
price(_minor), hidden, custom}`); `PUT /reseller/products/{id}` `{markup_kind?, markup_value?,
hidden?}` and `DELETE` (204; 422 `markup_too_high`); `GET /reseller/orders?page`
(`{order_no, title, qty, amount, amount_minor, markup_minor, status, created_at, buyer(masked)}`);
`GET /reseller/stats` (`today/last_7_days/total {orders, earnings_minor}`, `balances`, plus flat
`today_orders, today_earnings_minor, week_orders, week_earnings_minor`); `GET/POST
/reseller/payouts` (`{amount_minor}`; errors `payout_account_required`, `payout_below_minimum`,
`payout_open`, `insufficient_balance`).

Admin: `GET /admin/resellers?status&q&page`, `GET/PATCH /admin/resellers/{id}` `{status?:
active|suspended, markup_kind?, markup_value?}`, `GET /admin/payouts?status`, `POST
/admin/payouts/{id}/decide` `{action: paid|rejected, note}`; `GET /admin/orders?reseller_id=` and
admin order views gain `reseller_markup_minor`, `kind`, `discount_minor`, `promo_code`, `reseller`.

**Custom domains (v5.2, Cloudflare for SaaS).** `GET /reseller/domains` ->
`{enabled, fallback_origin, max_domains, items[{id, hostname, status: pending|active|failed,
ssl_status, verification{ownership, ssl_records[]}, created_at, verified_at}]}`; `POST
/reseller/domains {hostname}` (201; active reseller only; 422 `bad_hostname|hostname_reserved`, 409
`custom_domains_unavailable|domain_limit|domain_taken`, 502 `domain_provider_error`); `POST
/reseller/domains/{id}/refresh` (re-queries Cloudflare; 30/h); `DELETE /reseller/domains/{id}`
(204; deletes at Cloudflare). Other resellers' ids answer 404. Admin: `GET /admin/reseller-domains`,
`DELETE /admin/reseller-domains/{id}` (force). Secret `cloudflare_saas_token` via `PUT
/admin/site/secrets`; settings `resellers.{custom_domains_enabled, cf_zone_id, fallback_origin,
max_domains}`. Only `active` domains resolve the storefront by Host. Reserved store slugs: fixed
set + `resellers.reserved_slugs` (422 `slug_reserved`).

**Ledger accounts.** payment: `gateway_clearing:zpay +amount`, `sales_revenue -(subtotal - markup)`,
`reseller_payable:{id} -markup`, `promo_discount +discount`, `surcharge_revenue -fee`; sign-up:
`reseller_signup_revenue -subtotal`; refund = exact mirror; payout paid: `reseller_payable:{id}
+amount`, `cash:payouts -amount`.

**Store link (v5.1).** `settings.resellers.link_mode` = `query` (default) | `subdomain`.
`store_url` (reseller `/me` and admin reseller views) is `{PUBLIC_BASE_URL}/?store=<slug>` in query
mode, `https://<slug>.<base_domain>/` in subdomain mode. The web app remembers the storefront in
localStorage for 30 days (`?store=off` clears it).

## Blocking v5.2 (user suspension, blocked IPs) — review-v5.1 §5

New error codes (both `403`):

| code | When |
| --- | --- |
| `account_suspended` | Login (password, Google) and every authenticated request of a suspended user. Envelope carries extra string fields `until` (ISO-8601 `Z`, when the suspension is timed) and `reason`. A timed suspension auto-lifts on the first check after `until`. Wrong passwords stay a generic `401` (no probing of suspended accounts). |
| `ip_blocked` | Any `/api/*` request from a blocked client IP: `{"error":{"code":"ip_blocked","message":"Access denied"}}`. Exempt: `/api/v1/pay/notify/*`, `/healthz`, non-API paths, and IPs in `security.staff_ip_allowlist` (allowlist wins). The client IP is the trusted-proxy resolved one (an untrusted peer's `X-Forwarded-For` is ignored). Fails open on Redis/DB errors. |

Admin endpoints:

| Endpoint | Body / query | Returns | Notes |
| --- | --- | --- | --- |
| GET `/admin/users` | `?q=&role=&status=active\|suspended&page&page_size` | `Paginated<AdminUser>` | staff; `q` matches email/handle/name. Agents only see buyers (`role` ignored). `AdminUser = {id, email, handle, display_name, role, status: "active"\|"suspended", suspended_until, suspend_reason, created_at, last_login_at}` |
| POST `/admin/users/{id}/suspend` | `{reason (1..200), until?: ISO-8601 with offset, future}` | `AdminUser` | staff. Admins can suspend buyers and agents; agents buyers only (`403`). Never self, never an admin (`403`). Other tenant → `404`. Revokes all the user's sessions; audit `user.suspend` (before/after/reason/ip) |
| POST `/admin/users/{id}/unsuspend` | none | `AdminUser` | same permissions; audit `user.unsuspend` |
| GET `/admin/blocked-ips` | `?page&page_size` | `Paginated<BlockedIp>` | admin only. `BlockedIp = {id, cidr, note, expires_at, created_at, created_by}` |
| POST `/admin/blocked-ips` | `{cidr, note?, expires_at?}` | `BlockedIp` (201) | admin only. `cidr` is an IP or CIDR (normalised); IPv4 down to `/8`, IPv6 down to `/32`; `0.0.0.0/0` and `::/0` refused (`422 validation`), as is a range containing the caller's own IP. Duplicate → `409`. Audit `blocked_ip.add` |
| DELETE `/admin/blocked-ips/{id}` | none | `204` | admin only; audit `blocked_ip.remove`. Takes effect within a few seconds (in-process cache) |

Config is mirrored to Redis `cfg:blockedips:<tenant_id>` (TTL 600 s, rebuilt from the DB on a miss or after a
Security settings save).

**v5.2 manual stock.** `products.manual_stock` int, NULL = unlimited (existing rows migrate to NULL). Admin `POST /admin/products` for `delivery_mode=manual`: omitted `manual_stock` = 1, explicit `null` = unlimited; `PATCH /admin/products/{id}` accepts `manual_stock` (>= 0 or null), audited in `product.updated` before/after. Admin product views expose `manual_stock`.
Manual-stock caveats: lock order for order creation is buyer row -> product rows (sorted by id) -> promo row; releases are aggregated per product and applied in product-id order. Setting a number while earlier orders reserved against NULL (unlimited) is outstanding lets later releases inflate the count (releases just add back). Switching a product to `manual` via PATCH without `manual_stock` sets it to 1 (it is NULL otherwise = unlimited). An order that expired (stock released) and is paid late is refund-only.

## Staff API tokens v5.2 (agent / admin API) — review-v5.2 §5

Guide with curl recipes: [`docs/agent-api.md`](agent-api.md).

`Authorization: Bearer kst_<43 urlsafe chars>` is accepted **only** on `/api/v1/admin/*` and
`POST /api/v1/uploads`, and only when no session cookie is sent (a cookie request keeps the CSRF
header rule; a cookie-less token request needs no `X-Requested-With`). Anywhere else, or if the token
is unknown/expired/revoked/owner no longer an active, non-suspended staff user of the request's
tenant: `401 unauthorized`. The request acts as the owner (role never exceeds the owner's). A route
without a declared scope, or a scope the token lacks, returns `403` code **`token_scope`**.
Rate limit 600/min per token (`429`).

Scopes: `products:read`, `products:write`, `cards:import`, `orders:read`, `chat`, `uploads`, `stats` (route mapping in
agent-api.md). Tokens cannot reach settings, secrets, tokens, users, blocked IPs, payouts, refunds,
ledger, audit, resellers, order mutations or card listing/reveal.

| Endpoint | Body | Returns | Notes |
| --- | --- | --- | --- |
| GET `/admin/api-tokens` | none | `{items: ApiToken[], scopes: string[]}` | admin session only (never a token). `ApiToken = {id, name, prefix, scopes, user_id, expires_at, last_used_at, last_used_ip, revoked_at, created_at, status: "active"\|"revoked"\|"expired"}`; never the secret or hash |
| POST `/admin/api-tokens` | `{name (1..60), scopes (>=1 of the list), expires_in_days (1..365, default 90)}` | `ApiToken` + `token` (201) | the **only** response containing the plaintext token. 20 creates/hour/admin. Audit `api_token.create` (name, prefix, scopes; no secret) |
| POST `/admin/api-tokens/{id}/revoke` | none | `ApiToken` | admin session only; other tenant → `404`; idempotent. Audit `api_token.revoke` |

Storage: table `api_tokens` (migration 0009): SHA-256 hex unique, RLS forced, `app_api` may only
update `last_used_at`, `last_used_ip`, `revoked_at` (last-used written at most once a minute).

## SEO routes v5.2 (root level, not under `/api`) — review-v5.2 §6, ADR-024

Public, no auth, tenant from the Host header, GET/HEAD. Caddy proxies exactly these paths to the API;
the global per-IP limiter covers them like `/api`. `?lang=en|zh-CN` picks the language (default: the
tenant's `defaults.locale`; `Accept-Language` is ignored). A page the SPA does not know a route for is
not served here.

| Path | Response |
| --- | --- |
| `/`, `/help`, `/search` | the SPA `index.html` with `<title>`, description, canonical, `hreflang` en / zh-CN / x-default, Open Graph, Twitter, JSON-LD (`WebSite`+`SearchAction`, `Organization`, `BreadcrumbList`) and a pre-rendered content block. `/search` is always `noindex,follow` |
| `/p/{id}` | same, with `Product`+`Offer` (price, currency, `InStock`/`OutOfStock`: manual stock NULL = unlimited, auto = available cards) and `BreadcrumbList`. Not a UUID / unknown / archived / other tenant / disabled category / hidden by the reseller: **404** + `noindex,nofollow` + SPA shell |
| `/a/{slug}` | `Article` + `BreadcrumbList`; unknown or unpublished: 404 as above |
| `/sitemap.xml` | `urlset` with `xhtml:link` alternates: home, help, active products, published articles, `lastmod`; empty when indexing is off; cached 10 min |
| `/robots.txt` | `Allow: /`, `Disallow:` `/admin /api /cart /orders /pay /me /messages /reseller /chat /lookup`, `Sitemap: <base>/sitemap.xml`; indexing off: `Disallow: /` |

Headers: HTML `Cache-Control: public, max-age=0, s-maxage=300, must-revalidate` (404: `max-age=60`),
sitemap/robots `public, max-age=300`; `X-Robots-Tag: noindex, nofollow` on 404s and when indexing is off.
`503` (no cache) when the SPA shell cannot be loaded; Caddy then serves the static shell.

Settings: `PUT /admin/site` accepts `seo: {indexing_enabled, index_storefronts,
default_description_i18n, og_image}` (`og_image`: empty, `/path` or `https://` URL); returned by
`GET /admin/site` as `seo`. Audited with the other v5 sections. Env: `APP_WEB_INDEX_URL`
(default `http://web/index.html`), `APP_WEB_INDEX_PATH` (file, overrides the URL).



## Issue 23 additions (channel totals, switching, specific codes)

- `POST /cart/quote` and `POST /checkout` accept optional `channel` (one of the channel ids): the fee uses that channel when enabled, else the first enabled one. `/cart/quote` also returns `channel` and `channel_totals: {channel_id: {fee, fee_rate, amount}}` for every enabled channel (fee ceiled per line, same as checkout).
- Pending-payment order views (`GET /orders/{ref}`, lists, SSE) and checkout views carry `channel_totals` (same shape; `null` otherwise). The client renders these for the selected channel and never computes money itself.
- ADR-063 (per-product channels): `channel_totals` lists only the channels the item(s) allow (`products.pay_channels`, `null` = every enabled channel; a cart / checkout = the intersection over its lines). Product payloads and cart-quote lines carry `pay_channels`; the cart quote carries `channel_conflict` (bool: the available lines of the request share no channel; the web app quotes the whole cart and intersects the selected lines' `pay_channels` itself). A refused channel at `POST /checkout`, `POST /orders/{ref}/pay`, `POST /checkouts/{no}/pay` or `POST /security/challenges` is 422 `channel_not_allowed` (`allowed`: comma-separated ids); lines with no channel in common are 422 `channel_conflict_in_cart`. Staff set the list with `pay_channels` on `POST /admin/products` / `PATCH /admin/products/{id}` (known ids; `[]` or `null` clears).
- New 409 `too_many_unpaid` (unpaid-order cap; was generic `conflict`) and 422 `buyer_input_too_long` (was generic `validation`; also for the pydantic 4000-char cap). Pasted order info drops zero-width/BOM characters.


## V6 additions (PR #31, merged 2026-11-08)

- `GET/POST /admin/payment-gateways`: administrator sessions only; immutable encrypted write-only
  merchant keys. Create requires `label,gateway,merchant_id,secret,current_password,mode` (`qr` or
  `redirect`). HTTPS base or complete EPay endpoint is normalized, DNS/public-network validated.
  `POST /admin/payment-gateways/{id}/activate` requires fresh `current_password` and
  `ownership_confirmed=true`. Lists expose configuration metadata, never the merchant secret.
- Existing order/checkout `/pay` routes return `/pay/epay/{local_ref}` for a database provider.
  `GET /pay/epay/{local_ref}` is owner/tenant-only, no-store and never fulfils. It returns typed
  presentation, exact fiat amount, expiry and state; no QR is exposed after payment/expiry.
  Existing stored channel names are retained; arbitrary provider protocols are not inferred.
- `POST /chat/messages/{id}/recall` is sender-only for text/image/voice/file within 180 server
  seconds; returns a tombstone with `payload.recalled=true`. Private unreferenced media is revoked
  transactionally before physical deletion; retries run in the bounded deletion job.
  `POST /chat/messages/{id}/pin {pinned:boolean}` is conversation-authorized, audited and capped at
  three shared pins. Copy and quoted draft are local UI actions, not trusted payment instructions.
- `GET /files/{id}?variant=small`: the same private ACL as the original; bounded cached 480px WebP
  generated from stored re-encoded images. Private originals/thumbnails are no-store. Browser
  network hints choose previews only; manual quality/original viewing remains available.
- `GET /admin/operations` and `/admin/operations/events?family=&outcome=&page=` are platform-admin
  session-only. Metrics have explicit scope/unknown fields; event strings are bounded escaped text.
- `GET/POST /admin/services`, `GET/PATCH /admin/services/{id}`, `POST .../{id}/activate` and
  `POST .../{id}/renewals` are tenant staff session endpoints. Creation links a buyer, verified paid
  original order, staff owner, label, IANA timezone, period policy/days/grace and opt-in reminders.
  PATCH requires `reason` and supports `expected_version`; activation time must have a timezone.
  Renewal links a separate verified paid `order_id` plus staff `reason`/completion confirmation.
  No automatic charge or customer bulk notification is introduced.

- `POST /security/challenges {action,target?,ref?,channel?}` issues a 180-second bound challenge;
  actions are `payment_initiation` / `site_visit`, targets `order` / `checkout`. Responses include
  `id`, self-hosted `pow`, optional Turnstile policy and expiry. Payment refs accept owned order UUID
  or number / checkout number. All pay paths take `challenge_id,pow,turnstile_token,idempotency_key`
  when enabled. Clearances bind tenant/session/host/action/version/method/policy; unknown initiation
  results do not authorize retry. Callback/status/reconciliation/reveal remain challenge-free.
- `GET /security/site-clearance` returns `{required,cleared}`; POST consumes proof and sets a
  tenant/host/browser-bound HttpOnly clearance cookie for 30 minutes. Gated catalog/SEO responses
  are private/no-store and vary by Cookie. Enabling requires purging/draining any pre-existing public
  CDN caches as an operator step. PoW presets are bounded, and Turnstile difficulty is provider-owned.

## v7–v11 additions (subscriptions, integrity, CS, payments UX, gateways, issue #72)

All `/api/v1`. Admin routes are tenant-pinned, audited and rate limited like the rest of `/admin`.
Details live in the ADRs named in brackets.

**Buyer**
- `POST /orders/{ref}/expedite` — ask CS to hurry a paid manual order once (ADR-032).
- `PATCH /orders/{ref}/input` — edit buyer input while the order is still editable.
- `POST /orders/{ref}/after-sales` — open a ticket; `kind=not_received` after the delivery ETA (ADR-031).
- `PUT|DELETE /me/avatar`, `GET /avatars/{user_id}` — profile picture (re-encoded, ADR-032).
- `GET|POST /me/announcement-ack` — announcement acknowledgement.
- `POST /me/email-change` `{email, current_password?}` → `{"sent": true}` for any address (no
  enumeration); `POST /me/email-change/confirm` `{email, code}` switches the login email and marks it
  verified. `POST /me/credentials` no longer changes the email (#72 S6, ADR-036).

**Staff / admin**
- `POST /admin/orders/{id}/requeue-delivery` (admin) — held auto-card order back to the queue (ADR-031).
- `POST /admin/orders/{id}/refund` (admin) `{reference, note?}` — paid, undelivered order (ADR-031).
- `POST /admin/orders/{id}/release-hold` (admin) `{outcome: "accept"|"close"|"deliver", reason,
  text?, accept_paid_amount?: false}` — exit from
  `manual_review`: accept a verified recorded payment, or close when no payment is recorded and a
  fresh re-query says unpaid (409 `already_paid` if the gateway now reports paid, 503 if any attempt
  is unresolved). `GET /admin/orders/{id}` adds `hold {reason, by, has_payment, job_id, actions,
  paid_differs}` (#72 B2, ADR-035). ADR-058 (issue #131): `accept` with `accept_paid_amount` on an
  `amount_changed` / `amount_mismatch` hold restores the price before the last staff change when the
  payment equals it exactly, then books the payment ledger (409 `revert_amount_mismatch`,
  `revert_promo`, `revert_parts_unknown`); a plain accept of an underpayment answers 409
  `payment_below_amount`. `deliver` hands a failed SMS session's order over by hand: `text` (4-256
  printable chars, 422 `bad_code`) is sealed into `card_stock` and delivered by the worker (409
  `sms_session_open`, `deliver_not_sms`, `already_fulfilled`); an SMS hold answers `accept` with 409
  `sms_hold_deliver_or_refund`, a supplier job hold with 409 `use_procurement_actions`.
- `POST /admin/payment-attempts/{id}/resolve` (admin) — staff confirm an `unknown` attempt created
  no charge (ADR-033).
- `GET /admin/payment-gateways-health`, `POST /admin/payment-gateways/{ref}/test`,
  `POST /admin/payment-gateways/bepusdt/test` — gateway self-tests (ADR-033).
- `PATCH /admin/payment-gateways/{ref}` `{enabled, priority}`, `PUT /admin/payment-gateways/order`,
  `PUT /admin/payment-gateways/routing` `{mode}`, `DELETE /admin/payment-gateways/{ref}`;
  `POST /admin/payment-gateways/{ref}/test-payment`, `GET /admin/payment-gateways/test-payments[/{id}]`
  (ADR-034).
- `GET /admin/operations` adds `payment_review.open_payment_attempts` and
  `paid_undelivered_auto_card` (#72 B3/A4); `GET /admin/operations/events`.
- `GET|POST /admin/services`, `GET|PATCH /admin/services/{id}`, `POST /admin/services/{id}/activate`,
  `GET /admin/services/{id}/renewal-candidates`, `POST /admin/services/{id}/renewals` — subscription
  services (ADR-030).
- `GET /admin/after-sales[/{id}]`, `POST /admin/after-sales/{id}/action`.

## v11 additions (ADR-037)

- Variants: `GET|POST /admin/products/{id}/variants`, `PATCH|DELETE /admin/products/{id}/variants/{vid}` (delete archives when referenced); `POST /admin/products/{id}/cards/assign-variant` `{variant_id, count?}`; `variant_id` on `POST /orders`, cart quote, checkout items, `/promo/validate`, card import and the card list filter. Product payloads: `has_variants`, `variants[]`, `price_from`, `stock`; orders: `variant_id`, `variant_name`.
- Chat: `reply_to` on message send; `PATCH /chat/messages/{id}` `{text}`; `GET /conversations/{id}/pins`, `GET /admin/conversations/{id}/pins`; `POST /conversations/{id}/typing`, `POST /admin/conversations/{id}/typing` (204; SSE `typing {conversation_id, role, name, until}`); `QuoteIn.variant_id`.
- `/site`: `notify_defaults.buyer {sound, desktop}`, `announcements {prompt_new, show_badge, ...}`, `catalog.default_sort`.
- Announcements: `GET /announcements`, `GET /announcements/{id}`, `POST /announcements/{id}/read`, `POST /announcements/read-all`; admin CRUD under `/admin/announcements` (+ `/settings`).
- Services: `POST /admin/services` accepts standalone records (`customer_label`, `contact`, `notes`, `starts_at`, `ends_at`, `reminder_lead_days`, optional `buyer_email` / `order_no`); renewals without `order_id`.
- Catalog: `PUT /admin/{products|categories}/{id}/pin`, `POST /admin/{products|categories}/reorder`, `GET|PUT /admin/catalog/settings`, `GET /products?sort=manual|sales|price_asc|price_desc|newest`.
- Avatars: `PUT /me/avatar/preset` `{preset}`; `avatar_preset` in user, sender and inbox views.


## Plan × region and half-price check (issue #27, review-v12 §20)

Buyer:
- Product payload: `variant_options` (bool), `half_price` (bool); each variant `options {plan, region}`, `region_currency`, `half_price`.
- `GET /half-checks/required?product_id&variant_id` -> `{required, method, plan}` (`required` when ANY enabled source of the target is half-price; rate limited, 429).
- `POST /half-checks {product_id, variant_id?, session?, pow?}` -> `{id, status, reason, method, plan, account, quote, expires_at, usable}`; `status` is `passed | ineligible | unavailable | session_invalid | manual_pending`; `reason` is coarse (`not_eligible | check_unavailable | session_expired | session_rejected | rate_limited | no_source`) and `account` / `quote` are set only for a usable check. An instant (guest) buyer sends `pow` (a solved `GET /pow/challenge?scope=halfcheck`, single use; ADR-059) and has extra budgets (3 checks / 10 min and 10 / day per address, 30 / day per /24 or /48 network); a registered buyer sends none. Errors: 428 `pow_required` / 422 `pow_invalid` (instant buyer), 403 `half_check_account_new` (`chatgpt_direct` needs an account older than 24 h or with a paid order), 422 `half_check_unsupported` (Claude / Grok sessions cannot be bound to an account; only the `manual` method), 409 `half_check_not_required` / `half_check_manual_limit`, 422 `session_required` / `session_*`, 429, 503 `half_check_unavailable`. The session is never stored in plaintext, logged or echoed.
- `POST /orders` takes `half_check_id` (+ `half_check_confirm: true` for a `manual` check) for half-price plans, one unit only: 422 `half_check_required` (none), `half_check_qty`, `half_check_account_mismatch` (early hint on the masked account; the real, keyed binding is enforced by procurement before any spend and fails the job instead), `half_check_confirm_required`, 422 `half_check_invalid` (not this buyer's / product's, used, expired, unusable). `POST /orders/{ref}/pay`: 409 `half_check_required` / `half_check_refused`.

Console (platform admin):
- Account pre-check before payment (review-v12 §24): every `POST /orders` for an `upstream_direct` product (and every `POST /orders/{ref}/direct-session`) asks the supplier's preflight whether the pasted account can take the plan now, BEFORE any order exists. Refusals (no order, nothing stored, audited as `order.direct_preflight_refused` with the reason only): 422 `preflight_session_invalid` (signed out / refused session), `preflight_plan_active` (the account holds this plan or another subscription; `error.current_plan` = the vendor's plan name of that account), `preflight_purchase_not_yet`, `preflight_account_blocked`; 503 `preflight_unavailable` (procurement or the vendor did not answer: fail closed, try again); 429 after 12 checks per buyer per 10 minutes. `create_order` refuses a direct order without a passed check (422 `preflight_required`, defence in depth). Half-price eligibility stays with `/half-checks`.
- Session sharing with support (review-v12 §26): `POST /orders` and `POST /orders/{ref}/direct-session` take `share_session: bool` (default false; the buyer UI ticks it by default). Staff (agent or admin): `GET /admin/orders/{id}/support-session` -> `{available, consented, account, reason, kept_since, revealed_count, last_revealed_at}` (no secret); `POST /admin/orders/{id}/support-session/reveal {reason (8-200)}` -> `{session, account, reason, kept_since}` with `Cache-Control: no-store`, 20 per staff member per hour, audited `order.support_session_revealed` (critical, reason, never the session). 404 `support_session_none` when the buyer did not agree, the order never went to staff / failed, or the 72 h window passed; 503 `support_session_unavailable`.
- `GET|PUT /admin/procurement/options {region_allowlist?, half_price_check?}` (`vendor_preflight | chatgpt_direct | manual`).
- `GET /admin/procurement/regions?product=gpt|claude|grok|gemini` -> `{available, regions: [{country, currency, allowed}]}`.
- `POST /admin/procurement/generate-variants {product_id, supplier_id, vendor_product, plans[], regions[], card_id?, cost_estimate?}` -> `{created[], kept[], skipped[]}`; 503 `regions_unavailable`, 422 `card_required` / `bad_mode` / `too_many`.
- `GET /admin/procurement/half-checks?status=` and `POST /admin/procurement/half-checks/{id}/decision {approve}` (manual method; 409 `check_not_pending`).
- `POST /admin/procurement/half-checks/diagnose {session, product_id?, variant_id?}` -> `{plan, country, product_id, variant_id, session: {account, product, plan_type, access_expires_at, session_expires_at, expired}, verdict: {status, reason}, providers: [{supplier, status, reason, quote, current_plan, promotions, plan_type, campaigns}], error}` (ADR-068, platform admin, 10/h): asks EVERY eligibility source about one pasted session and reports all answers; no check row is created and the session is never stored (sealed for the one call, opened only by procurement). Errors: 422 `session_*` / `half_check_not_required`, 404 (no half-price source), 503 `half_check_unavailable` / `procurement_off`.
- Variant create / patch accept `options {plan, region}` (409 `variant_options_taken` / `variant_has_open_orders`, 422 `source_options_mismatch`); `AdminVariant.options`. An ACTIVE variant (create or patch) needs price and floor >= the cost estimates of its sources (422 `price_below_cost` / `cost_unknown` / `fx_rate_missing`; promotions and channel fees are not part of the guard). Generated variants get `floor_price` = the converted cost estimate.
- Sources: create / patch / enable refuse a target whose enabled sources would mix half-price and full-price plans, or plan / country (422 `source_plan_mixed`), and enabling or raising the cost of a source under an active variant applies the same price guard.
- Direct sources (issue #29, review-v12 §21): `params.card_mode` = `fixed` (default; `card_id` required) | `auto_existing` (`card_id` ignored and dropped); `auto_issue` is reserved: 422 `card_mode_unavailable` (any other value: 422 `bad_params`). `params.vendor_switch` (bool, default false) lets the vendor switch card after a refused payment (warning audit `procurement.vendor_switch_changed`); refused with 422 `vendor_switch_unavailable` on create, patch and enable for a supplier with env `production` (sandbox / demo mock only). A vendor-reported card that differs from the one sent holds the job (`needs_manual`: `card_mismatch` or `switched_to_buyer_card`, warning audit `procurement.card_discrepancy`). Cost rows (`cost_usd`) carry `switch_cost` (upper-bound estimate `rate x max_auto_switches x failed_fee`, "0.000000" without the switch); the cost-model settings gain `max_auto_switches` (int 0-10, default 2).
- Card pool console (issue #29 part 2, review-v12 §21.8), `/admin/procurement/cards`, platform tenant, session only. Staff read: `GET suppliers` -> `{items: [{id, code, label, env}]}`; `GET pool?product=gpt|claude|grok|gemini&supplier_id?` -> `{supplier, product, cards: [{id, last4, product_code, status, balance, usage: {readable, light, pro20: {used, remaining, cap, failed, unlimited}, cooling, busy, locked, failure_streak}, ours_30d: {sent, declined, in_flight, rate, level, tier1, tier2}}], truncated, excluded_buyer_cards, ours_30d}` (never a card number: id and last four only; buyer cards hidden); `GET schedule?product&plan&supplier_id?` -> `{pick, candidates: [{card_id, skip_reason}]}`; `GET risk` -> `{thresholds: {tier1, tier2, warn_at, min_sample, tier1_min_tx}, level, windows: {"7"|"30": {overall, cards[]}}, chargebacks: {available: false, reason}}`. Admin: `GET rules` -> `{supplier, rules: {gpt|claude|grok|gemini: {count_failures, light_max_uses, pro20_max_uses, select_mode, auto_switch_on_fail, max_auto_switches, strict_select, is_default, matches_cost_model}}, cost_model_max_auto_switches}`; `PUT rules/{product}` partial `{light_max_uses 0-1000, pro20_max_uses 0-1000, select_mode, count_failures, auto_switch_on_fail, max_auto_switches 0-10, strict_select, supplier_id?}` -> `{product, before, after}` (audit `procurement.card_rules_updated`); `POST reset-failed {card_ids: 1-50, confirm: true, supplier_id?}` -> `{scope: "failed", card_ids, reset}` (audit `procurement.card_usage_reset`; never `scope=all`). Errors: 403 (not staff / admin / platform), 404 no supplier, 409 `production_writes_disabled` (also a `sandbox` supplier on a public non-sandbox https host) or `supplier_disabled` (writes only), 422 validation or a card that is not a funding card (a buyer card by id or mask is never one), 429, 503 `supplier_unavailable` / `procurement_off`. Response shapes of the vendor reads are partly inferred (review §21.8).
- `GET /orders/{ref}/direct` (buyer) -> `{order_id, account, plan, state, waiting_for_supplier, progress}`; `waiting_for_supplier` is true while the supplier has no card for the order (no card id or reason is ever returned). A job that waits too long (30 min) goes to manual review as before.
  `progress` (issue #30) = `{step, percent, outcome: active|completed|failed|attention, terminal, reason, steps: [{key, state: done|current|todo|failed|attention, at}], completed_at}`. Step keys: `paid`, `half_check`, `waiting_supplier`, `sent`, `queued`, `funding`, `processing`, `payment_submitted`, `completed`, and for the end `failed` / `refunded` / `attention`; `reason` is one of `declined`, `cancelled`, `expired`, `not_completed`, `refunded`, `review`, `account` (or null). Keys and times only: never a vendor code or message, an internal error code or card data. Another buyer's order, or another tenant's, is 404.
  Realtime: the buyer stream sends `event: order_progress` `{order_id, step, percent, outcome, reason}` when the step changes; the page refetches this endpoint. The staff stream (`/admin/stream`) gets the same event (2026-11-18) and the console refetches the job it shows. While live updates are paused the clients refetch on their polling tick too. A stream beyond the per-account cap (4) closes that account's OLDEST stream instead of answering 429.
- `GET /recent-purchases` (public, 2026-11-18) -> `{items: [{product_id, title, variant, at, buyer}]}`: up to 10 goods orders delivered in the last hour on active products of the platform shop, newest first; `at` is UTC to the second, `buyer` is the first character of the display name + `***`. No order number, amount, account or contact. A reseller storefront gets `[]`. Cached 30 s.
- Staff `GET /admin/procurement/jobs/{id}` (direct jobs) adds `supplier_timeline` (`[{at, src: poll|webhook, status?, stage?, payment_state?, funding_state?, kind?, tid?, cat?, step?, code?, msg?, to?, fact?}]`, one row per change, sanitised, newest last, at most 200), `vendor_state` and `buyer_progress {step, percent, outcome, reason}`.
- The redemption proxy's `POST /redeem/result` and `/redeem/redeem` answers add the same `progress` document (without the `paid` step).

Internal (procurement only, token): `POST /internal/cards/{pool,schedule,rules,rules-set,reset-failed}` (card pool, issue #29 part 2), `POST /internal/regions`, `POST /internal/half-check {tenant_id, check_id}`, `POST /internal/half-diagnose {tenant_id, user_id, product_id, variant_id?, vendor_product, plan, country?, nonce, blob}` (ADR-068; `blob` = the session sealed with AAD `halfdiag:<nonce>`).

- Redemption admin (issue #31, review-v12 §23), `/admin/procurement/redeem`, platform tenant, rate limited. Staff (agent or admin) read: `GET attempts?q&order_ref&outcome&step&date_from&date_to&page&page_size` -> `{items: [{id, at, step: preview|preflight|redeem|result, outcome: ok|completed|failed|error|rate_limited|invalid|maintenance, reason, code (masked "UUUP…6789"), plan, order_no, ip_class}], total, page, page_size, retention_days}`; `GET stats?days=30` (1-90) -> `{days: [{day, attempts, completed, failed, success_rate}], totals, top_reasons: [{reason, count}]}` (`success_rate` is a 4-decimal string or null); `POST lookup {code} | {order_ref}` -> `{code (masked), sold_by_us, ours: {order_no, status, paid_at, delivered_at, buyer (masked)} | null, attempts[], vendor: {available, found, status, plan, env} | {available: false, reason} | null}` (the code is never echoed or stored; `order_ref` gives no vendor part). Administrators (session only): `POST cdk/{disable|enable} {code, confirm: true, force_unsold?: bool}` (the code must match a `card_stock` fingerprint of the platform tenant, else 409 `code_not_ours`; `force_unsold: true` bypasses that and is audited with `detail.force_unsold`) -> `{action, before: {status}, after: {status}}` (audit `procurement.redeem_cdk_disabled|enabled`); `GET|PUT settings` -> `{maintenance, maintenance_en, maintenance_zh, announcement_en, announcement_zh, ip_limits: {preview|preflight|redeem|result: int}, defaults, bounds, caps}`; PUT takes any subset (`ip_limits` values may be null = default; texts capped 300 / 200 chars, plain text only: invisible/bidi/tag characters are stripped and `://` or `www.` is refused with 422 `announcement_no_links`, limits within preview 1-30, preflight 1-20, redeem 1-20, result 1-60) (audit `procurement.redeem_settings_updated`). Errors: 401 / 403, 404 (`cdk_not_found` / no order), 409 `code_not_ours`, `production_writes_disabled`, `supplier_disabled`, `cdk_rejected`, 422 (`bad_code`, `code_or_order`, validation), 429, 503 `supplier_unavailable`.
- Redemption proxy (public listener `:8006`, Caddy-forwarded): new `GET /redeem/config` -> `{data: {maintenance, maintenance_message: {en, zh}, announcement: {en, zh}}}`; while maintenance is on `GET /redeem/config` is sent with `Cache-Control: public, max-age=30` (every other answer is `no-store`), so a maintenance switch shows within 30 s; every `POST /redeem/{preview,preflight,redeem}` answers 503 `{"error": {"code": "maintenance"}}` without calling the vendor; `result` still works for a token the proxy issued before maintenance began (a read, no new vendor spend on a new code), any other token gets 503.

Internal (procurement only, token): `POST /internal/redeem/cdk-status {tenant_id, code}` -> `{found, id?, status?, plan?, supplier, env}`; `POST /internal/redeem/cdk-set {tenant_id, code, action: disable|enable}` -> `{id, before, after, supplier, env}` (409 `production_writes_disabled` / `supplier_disabled` / `cdk_rejected`, 404 `cdk_not_found`).


## Pre-orders (U10, 2026-11-19)

- Product views (`GET /products`, `/products/{id}`, cart quote lines): `preorder: {min_days, max_days, ends_at, note} | null`.
- `POST /orders` and `POST /checkout`: `preorder_ack: bool` (default false). An active pre-order without it →
  `422 preorder_ack_required`.
- Order views: `preorder: {min_days, max_days, expected_from, expected_to} | null` (dates once paid);
  `delivery_eta_hours` / `delivery_deadline` follow `max_days`.
- Admin product create/patch: `preorder: {min_days 0-60, max_days 1-60, ends_at?, note?: {en, zh-CN}} | null`
  (manual products only: `preorder_manual_only`; bad window: `preorder_invalid`).

## Card funding and the charge check (ADR-048, 2026-11-19)

All amounts are USD decimal strings. No card number is ever returned: a card is its vendor id.

`GET /api/v1/admin/procurement/funding?limit=50` (platform staff)
→ `{settings: {auto_recharge, daily_cap_usd, per_topup_max_usd, bin_priority[]}, today: {spent_usd, left_usd},
topups: [{id, created_at, state: planned|sent|done|failed|void, card_id, amount, currency, order_id, job_id, error}]}`.
Defaults: `auto_recharge=false`, caps 300 / 200, the owner's six recommended BINs.

`PUT /api/v1/admin/procurement/funding` (platform admin, session only)
body: any of `auto_recharge` (bool), `daily_cap_usd` (0–10000), `per_topup_max_usd` (0–5000), `bin_priority`
(≤ 20 strings of 6–9 digits), plus **`totp_code`** (required: a fresh authenticator code; recovery codes are refused;
each code works once). Values are validated before the code is spent. Errors: `422 validation | bad_funding_settings |
nothing_to_change`, `401 two_factor_invalid`, `409 two_factor_not_enabled`, `403` for staff / other tenants. Audited
(`procurement.funding_settings_updated`, before / after). Returns the same view as `GET`.

`GET /api/v1/admin/procurement/jobs/{id}/charge-check` (staff, read only)
→ `{payment: {order_status, paid, paid_at, amount_minor, currency}, supplier: null | {state: not_sent|completed|pending|
failed|not_found|unknown, upstream_ref, card_id, charges: null | [{time, amount, currency, status, type, merchant, ai}],
topups: [{state, card_id, amount, error}], job_created_at, first_sent_at}}`. `supplier` is `null` for non-direct jobs;
`charges: null` = the card could not be read (treat as unknown, never as "not charged"). Supplier `time` is as the
vendor writes it (zone not documented).

`POST /api/v1/admin/procurement/jobs/{id}/fulfil` for a **direct** job now also needs `charge_checked: true` (staff
confirm they ran the charge check), else `422 charge_check_required`.

Buyer-visible effect: a direct plan is in stock while one of our cards, or an allowed automatic top-up, can pay it; a
paid order that no card / money / price / cap can serve goes to `needs_manual` at once (the buyer sees the usual
"being handled" state).

### ADR-049 additions (2026-11-21)

`settings` also carries `auto_open_cards` (bool, default true), `sweep_leftover` (bool, default true) and
`wallet_alert_usd` (0–100000, default "60"); `PUT` accepts them like the other fields. The two switches act only while
`auto_recharge` is true. Each `topups[]` row has `kind: recharge|open|sweep` (`open` = opening fee + first load of a
card opened for a paid order, counted in `today.spent_usd`; `sweep` = money moved from a used-up card back to the
wallet, not counted).

`GET /api/v1/admin/orders/{id}`: `hold` gains `job_id` (the newest procurement job of a held supplier order, else
`null`). The console then links to that job instead of offering "Accept payment" (which answers `409
use_procurement_actions` for such an order).


### ADR-051 additions (2026-11-21)

- `GET /api/v1/site/payment-channels`: each channel has `fee_whole` (bool): the fee is rounded up to whole currency units.
- Admin site settings: `payments.fee_round_whole` (bool, read and write).
- `PUT /api/v1/admin/procurement/pricing/target` accepts `markup` (fraction 0–<1 or null to clear) instead of `margin`;
  `GET …/units` rows carry `target_markup_pct`; settings carry `price_ending` (0–9) and `markups`.


### ADR-052 additions (2026-11-22)

- `POST /api/v1/orders` (direct): an account check may pass as an UPGRADE; the order is then priced from the vendor's
  upgrade quote. Order views carry `upgrade: {from_plan, credit, list_price} | null`.
- Refusal `422 preflight_purchase_not_yet` / `preflight_plan_active` details: `current_plan`, `can_purchase_at` (ISO),
  `account` (masked); new code `preflight_upgrade_unavailable`.
- Conversations: `awaiting_reply` (bool), `peer_read_id` (int). Realtime event `read {conversation_id, role, upto}`.
  `POST /api/v1/admin/conversations/{id}/read {message_id}` is now used by the console.

## ADR-065 buyer-risk panel

- `GET /api/v1/admin/users/{id}/risk` (staff): `{user: {id, display_name, is_instant, email_verified, created_at, last_login_at, status, suspended_until}, orders: {paid, pending, unpaid_closed, manual_review, refunded, paid_minor: {currency: minor}}, window_days: 30, addresses: [{ip, masked, last_seen, events, other_accounts, blocked}] (max 5, newest first), user_agent}`. `ip` is the full address for admins only (`null` otherwise); `masked` is IPv4 /24 or IPv6 /48. Staff accounts, unknown ids and other shops' users are 404.

## Conversation pins (owner 2026-12-11)

Order notifications bump `conversations.updated_at`, which pushed live customer-service,
after-sales and follow-up threads down a list ordered by activity. A pin fixes that **per viewer**:

- `PUT /api/v1/conversations/{id}/pin`, `DELETE /api/v1/conversations/{id}/pin` → `Conversation`
  (the buyer's own threads; 404 for anyone else's).
- `PUT /api/v1/admin/conversations/{id}/pin`, `DELETE …` → `Conversation` (staff; the pin belongs
  to the signed-in agent, not to the shop). Both verbs are idempotent. At most 20 pins per viewer
  (`422 pin_limit`); session auth only (no API-token scope).
- `Conversation.pinned`: `true` / `false` for the viewer who asked, and **`null` in the realtime
  `conversation` event** — that payload is published to every agent at once, so it cannot know
  whose list it lands in; a client keeps the flag it already holds.
- `GET /conversations` and `GET /admin/conversations` now order by *pinned first, then
  `updated_at` desc, then id* — paging is unchanged. (Unrelated to `…/pins`, which lists pinned
  **messages** inside one thread.)

## Fallback contact channels (owner 2026-12-11)

Settings section `contacts` (admin `GET|PUT /api/v1/admin/site`, admin role only):
`presales_enabled`, `on_failure_enabled`, `note_i18n`, `items[] {kind, label, value, url}`.
`kind` ∈ telegram | whatsapp | wechat | qq | line | email | discord | phone | other; at most 8
items; each needs a handle or an `https://` link (`http://`, `javascript:` and friends are
refused by the schema and stripped by the normalizer); label ≤40, value ≤120, url ≤300, note ≤200.

`GET /api/v1/site` → `contacts {presales, on_failure, note, items[] {kind, label, value, url,
name}}`. `name` is the label or the localized name of the kind. **`note` and `items` are empty
while both uses are off**, so turning the feature off removes the data from the public payload.

When an order's placement fails (out of stock after payment, or a failed upstream purchase →
`manual_review`) and `on_failure_enabled` is set with at least one channel, the delivery worker
posts one extra system message into the buyer's conversation: `payload {event:
"contact_channels", order_id}` with the channel list as **text in the buyer's language** — once
per order. The client must NOT define a `chat.system.contact_channels` key: that text is the
message.

## File library / downloads (owner 2026-12-11)

The owner's reason, verbatim: *"the plugin may be updated, so it would be best if the backend
could manage updates to the ZIP file and version numbers … This way, we wouldn't have to modify
the product URL every time."* So a file has a permanent **slug** and many versions, one of which
is current; a product description links to the slug, and uploading a new version changes the
bytes behind that link with no edit to any product.

Buyer side (session optional):

- `GET /api/v1/downloads/{slug}` → `{slug, title, note, version, filename, bytes, mime, sha256,
  url, updated_at}` — the current version's metadata, localized by `Accept-Language`.
- `GET /api/v1/downloads/{slug}/file` → the bytes. `Content-Disposition: attachment`,
  `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox`, `Cache-Control: private,
  max-age=0, must-revalidate`, and `X-Download-Version: <version>`. 30 req / 10 min per user (per
  IP when anonymous).
- `visibility` is `public` (anyone with the link) or `buyer` (`401` for an anonymous visitor).
  `status: disabled`, an unknown slug and a file with no version are all **404**, so the library
  is not enumerable. The bytes are never reachable through `GET /files/{id}`.
- The stable URL is relative (`/api/v1/downloads/<slug>/file`), which is what makes it safe to
  paste into a Markdown description: it survives the sanitizer and works on every shop domain,
  including reseller white-label hosts.

Admin side (role `admin` only, every mutation audited as `download.*`):

- `GET /api/v1/admin/downloads` → `{items[]}`; an item is `{id, slug, title_i18n, note_i18n,
  visibility, status, url, versions[], created_at, updated_at}` and a version is `{id, version,
  notes, sha256, bytes, mime, filename, current, created_at}` (newest first).
- `POST /api/v1/admin/downloads` `{slug, title_i18n, note_i18n, visibility, status}` → item.
  `slug` is 2–48 of `a-z0-9-` (lower-cased on write, unique per tenant → `409 slug_taken`) and
  **write-once**: `PATCH /api/v1/admin/downloads/{id}` takes everything *but* the slug.
- `POST /api/v1/admin/downloads/{id}/versions` — multipart `file`, `version`, `notes`,
  `make_current` (default true) → item. `version` matches `^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$`,
  unique per file (`409 version_taken`); at most 30 versions per file, 100 files per shop;
  30 uploads / hour per admin. The type comes from the magic bytes, never the name: ZIP, CRX, PDF
  or UTF-8 text, ≤ 20 MB, and the stored filename gets the sniffed extension (a PDF named
  `guide.zip` is stored as `guide.pdf`).
- `POST …/versions/{vid}/current` → item (roll forward or back; same URL throughout).
- `DELETE …/versions/{vid}` → item; `422 current` for the version the link is serving.
- `DELETE /api/v1/admin/downloads/{id}` → `204`: every version and the bytes go, and the
  published link breaks. `status: disabled` is the reversible option.
