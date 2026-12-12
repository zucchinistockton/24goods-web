# Progress

Update this file in every PR. Phases are defined in [review-v2.md §8](review-v2.md#8-revised-plan-and-timeline-solo-developer--agents-honest-estimate).

## Current state — hand-off (read this first in a new session)

**Hand-off 2026-11-18 (after PR #49; the owner's order #29 → #30 → #31 is done on the demo). START HERE.**

- **2026-12-12 `371199a` (#167) + `df51768` (#168) deployed to production, the five Gemini
  listings are live, demo on the same build.**
  Backup first: `/root/kesiv-backups/predeploy-20261212T060041Z-2641c358`, encrypted, manifest
  verified on c4 and again after the copy off-box. No job or order was in flight. `scripts/prod.sh
  sync` then `deploy 371199a…`: `run --rm migrate` was a no-op (no new migration in #167 or #168 —
  the DB stays at `0049_downloads`), rolling update, digests pinned in `.env`
  (api `sha256:79998ea5…`, web `sha256:b8aec431…`), all four services reporting revision
  `371199a`, **`prod.sh smoke` 15/15 green**, `record-images` block written to
  `/opt/kesiv/image-history.log`.
  **Proof the new engine is the one running** (procurement container, GET requests only, nothing
  ordered and no card touched — 18/18): `DIRECT_PRODUCTS == ('gpt','claude','grok','gemini')`,
  `REGIONAL_PRODUCTS == ('gpt','gemini')`, the vendor's live `payment_regions` for Gemini are
  `[('US','USD'),('JP','JPY')]`, all four plans purchasable, all eight `plan × region` offers
  resolve to a valid `direct_spec` in USD, and the three shapes that must fail do fail — `PH` is
  refused, a `JPY` order is refused, and a source with no `payment_country` cannot serve the JP
  variant (the §Found-(2) guard, live).
  **The catalogue was built through the real admin HTTP API from inside the api container** with a
  server-minted owner session (no password handled, one audit row per write), in the only order the
  guards allow: category → draft product → archived variant → costed source → vendor check →
  enable source → activate variant → publish. A variant with `plan × region` options and no costed
  source is refused as `cost_unknown`, and `_price_guard` re-runs on activation, so anything
  mispriced would have been rejected there rather than sold.
  * FX set to **1 USD = 6.68 CNY** (owner, xe.com). The stored rate was 6.680778 from 2026-11-19 —
    23 days old against a `fx_max_age_days` of 7, so every pricing recommendation had been running
    on a stale rate.
  * `google-cookie-extension` moved `buyer` → **`public`**: the owner now wants the helper's
    download link in the product description itself, which is public, so the 2026-12-12 note below
    ("deliberately not in any product description") is superseded by their instruction.
  * New category **`gemini`** (sort 5, between `chatgpt` 0 and `ai_tools` 10) — the same treatment
    the owner gave ChatGPT, instead of five listings in the `ai_tools` catch-all. `/p/<uuid>` does
    not contain the category, so no existing link changed. Reversible in one console edit.
  * Five listings: **Plus `d4ba1e39` 65**, **Pro `45761287` 140** (the owner's own live URL,
    converted from manual to `upstream_direct`), **Ultra 20TB `f44a7160` 688**, **Ultra 30TB
    `93ea03f2` 1399**, each with JP+US variants at the per-region prices in the table below, plus
    **`2d8dca1c`** which keeps the manual card-top-up route alive at the old 158 with the old
    listing's buyer-input popup, ETA, after-sales, cost and stock copied across. The four direct
    listings have the popup **off** (the direct checkout collects the Google session in its own
    sheet).
  * Eight ZovoCard sources (`card_mode: auto_existing`, `payment_country` pinned, `payment_currency:
    USD`), all eight enabled, all eight variants active. The vendor's own availability check:
    **six available, both Ultra 30TB offers `funds_insufficient`** — the supplier wallet holds
    USD 182.45 and that plan needs ~200. That is a stock signal, not a wiring fault:
    `_direct_availability` → `_auto_card_availability` already gates on funding, so Ultra 30TB
    shows as out of stock and starts selling by itself once the wallet is topped up.
  **Found while deploying: `main` CI failed on `test_auth.py::test_register_rate_limit`** (run
  48952430490) with `[200]*6` instead of `[200]*5 + [429]`, which skipped the GHCR push and left
  `df51768` without images. Not a regression — `app/core/ratelimit.py` is a **fixed** window
  (`rl:<name>:<ident>:<now // window_s>`) and registration is 5 per 60 s, so six registrations
  that each solve a proof of work and write a user can straddle a minute boundary on a loaded
  runner; the sixth is then only the fourth of its own window and is correctly allowed. The test
  now pins the clock **inside the limiter module only** (`SimpleNamespace(time=...)` over
  `ratelimit.time`), so all six share one window while sessions, audit rows and Redis expiry keep
  real time and the limiter itself is still the real one over real Redis. Redis is flushed per
  test, so the pinned window always starts empty. Other `429` tests in the suite share the shape
  but not the exposure: their limits are 30–120 per window over fast requests, where a boundary
  crossing cannot consume the whole budget. The same one-line remedy applies if one ever flakes.
  **Second deploy, `df51768` (#168), once the re-run pushed images:** its own backup
  (`20261212T091445Z-73924fe7`, encrypted, manifest verified on c4 and after the copy off-box —
  this one also captures the new catalogue rows), then `prod.sh deploy
  df51768c7748d57044b670a966ba291d480a926e`, all four services on `df51768`, api
  `sha256:24af993b…`, web `sha256:b98a028b…`, **smoke 15/15**, digests recorded. Note for next
  time: **GHCR tags are full 40-char shas**, so `prod.sh deploy df51768` fails with
  `reference not found` before touching anything — pass the whole sha.
  **Then published, and verified as an anonymous visitor** through the real public API with the
  shop's Host header (32/33): all five listings public; the helper downloads for a guest (200,
  19 050 B, `attachment; filename*=UTF-8''google-cookie-exporter.zip`, `application/zip`); every
  description links it; **`direct_product == "gemini"`** on the three in-stock listings, which is
  the #168 fix doing its job; each listing sells JP and US with the region priced in its own money
  (`region_currency` JPY / USD); the order-information popup is off; and none of
  `cost_estimate`, `zovocard`, `payment_country`, `card_mode` or `__Secure` appears anywhere in a
  public payload.
  The one non-PASS is **Ultra 30TB's `direct_product` is `null`**, and it is correct behaviour, not
  a defect: `direct_product_for_page` reads only *usable* sources (`enabled` **and**
  `last_check_ok`), and both 30TB sources carry `last_check_ok=false` from the
  `funds_insufficient` check. So the page falls back to the neutral step — which since #168 is a
  generic instruction and no longer ChatGPT's. `None` can only happen when **no** source is usable,
  which is exactly when stock is 0 (confirmed: `stock=0` on both 30TB variants, `stock=5` on every
  other), so no *buyable* page can ever show the wrong instructions. Topping up the wallet flips
  `last_check_ok`, the stock and the page's answer together.
  **Demo** moved to `df51768` too (`demo-update.sh`, every container healthy). `e2e/smoke.py`
  against it passes SPAs + edge headers, CSRF + buyer-blocked-from-admin, the 23-product catalogue,
  buyer chat with an attached product card, quote 78.80 → order with double-accept rejected, the
  agent price change with the 70.00 floor enforced, and pay → deliver → reveal 2 codes — then stops
  at registration on the demo's own `email_verify_on_register` (`invalid_code`), the documented
  demo-config stop recorded twice already above. CI's E2E on these same images passed in full.
  **Open after this:** (1) **c4 is at 92 % / 1.8 GB free** — ~2.5 GB is reclaimable from superseded
  `rollback-*` images, and `docker rmi` is outside what this session may run, so an owner (or an
  explicit approval) is needed; `prod.sh deploy` only prunes dangling layers. (2) The supplier
  wallet at **USD 182.45** is the only thing keeping Ultra 30TB off sale. (3) Ultra 30TB's 1.0 % net
  at 1399 still stands as the owner's call. (4) The vendor also sells **`ai_pro_yearly`** at
  $199.99 US / $184.71 JP — a year of Pro for roughly what one month of Ultra 30TB costs, not
  built, worth a listing. (5) ADR-068's `plan` parameter on preflight is still its own change.

- **2026-12-12 Gemini / Google One AI runs on the direct engine (`feat/gemini-direct`, ADR-071).**
  The owner asked for the Gemini listing to work like the GPT ones — direct purchase, automatic
  delivery, Japan or the United States as the billing region. Adding `gemini` meant touching the
  vendor product enum, which turned out to exist in **five** hand-maintained copies
  (`direct_credential`, the ZovoCard adapter, the card pool, the admin request models, the
  procurement internal API) plus the cost model — exactly the bug the ENUM LOCK exists to prevent,
  since a product missing from one copy is a silently charged `gpt` order. It is now ONE `Literal`
  in `direct_credential` with the tuple derived from it, used as the request type everywhere and
  re-exported; the cost model keeps its own copy (it must not import from `app.suppliers`) and a
  test checks it against the source. What is new against the GPT path, from vendor §6.18.0.2 (read
  on the dev box, `/root/unzip/zovocard-api-docs-zhcn/zovocard-direct.md`):
  * **Credential** = a Google cookie export (`{"cookies": [...]}` or a bare array, carrying one of
    `SID` / `SAPISID` / `APISID` / `__Secure-1PSID` / `__Secure-3PSID` / `__Secure-1PAPISID`), a raw
    `Cookie:` string with `__Secure-1PSID=` or `SAPISID=`, an account login
    `email----password[----TOTP]` (or `{"email", "password"}`), or the legacy `1//` refresh token.
    Only the login forms name the account, so only they produce a mask. The vendor allows 256 KB;
    we stay at the existing 64 KB, which is where the checkout schema and the sealed blob already
    sat (a google.com-only export is a few KB).
  * **Region** is `US` or `JP` only and the order is always booked in **USD** — the vendor ignores a
    `payment_currency` on a Gemini order and charges the card in the region's own money. The region
    is pinned even when it is the vendor's default, so `region_offered` checks it against the live
    `payment_regions` instead of assuming it.
  * **Preflight** is read-only and issues no token; it prices the account under `gemini_prices[]`
    (local money in micros) instead of filling `quotes{}`. Parsed into the same
    `(minor, currency, exponent)` shape with exponent 6, so the existing cost-bound check and its FX
    conversion work unchanged. An `intro_amount_micros` wins over the list price (the vendor cancels
    the renewal itself, so the first period is the whole purchase); an unreadable price is dropped,
    which refuses the order as `quote_missing` before any charge rather than bounding it on a guess.
  * `GEMINI_CREDENTIAL_INVALID` joins the rejected-session codes (the buyer re-pastes);
    `GEMINI_PREFLIGHT_UNAVAILABLE` is `UNAVAILABLE`, so the job waits rather than ordering unchecked.
  * Buyer side: the checkout sheet and the paste summary branch on the product, and the summary
    checks the same six cookie names the server does, so a useless export is caught before payment.
  **Found while doing it (4), the one that would have been visible to buyers:** the product page
  asked `direct_target_product(product_id, None)` for the kind of account to collect, and
  `variant_id=None` matches **product-level** sources only. Every region-priced listing keeps its
  sources on its variants, so the answer was always "not known" — and the checkout sheet treated an
  unknown kind as ChatGPT, down to the `chatgpt.com/api/auth/session` link. A Gemini buyer would
  have been told to copy a ChatGPT session. Fixed with a page-only
  `direct_product_for_page(product_id)` (the one vendor product every usable direct source of the
  product buys, product-level or variant, else `None`); `direct_target_product` keeps its exact
  per-target match, because the order path depends on it. The sheet now shows the ChatGPT page for
  `gpt` and nothing else, so an unknown kind gets the neutral step instead of another vendor's
  instructions.
  **Found while doing it (3):** CI failed once on
  `test_procurement_vcc_audit.py::test_card_secret_never_leaves_the_vault_strict_sweep`, which
  sweeps every HTTP body, table and pub/sub message for the card secret. Its CVV check used digit
  boundaries, but all ten digits are hex, so a random UUID in the jobs list (`...a7391b-...`)
  counted as a leaked CVV — roughly a one-in-a-thousand false failure on a security invariant,
  which is the worst kind: the next person re-runs it instead of reading it. The boundary is hex
  now, and a new unit test asserts the sweep still fires on the five shapes a real leak takes.
  **Found while doing it (2):** `source_matches_options` exempted every non-GPT product from the
  region check, because Grok and Claude cost the same USD everywhere. Gemini's regions have
  different prices, so the exemption would have allowed a source with no `payment_country` — the
  vendor then charges the US price — on the JP variant: Ultra 20TB JP at 688 CNY against the US
  cost of $99.99 is below cost. The exemption now keys on `REGIONAL_PRODUCTS` (`gpt`, `gemini`), so
  the admin route refuses such a source at creation and the engine refuses it again before an order.
  **Found while doing it:** `preflight_body` never sent `product`, and §6.18.3 defaults it to `gpt`.
  Every non-GPT preflight was therefore asking the vendor to validate the credential as a ChatGPT
  session. Read-only, so nothing was ever charged by it, but the answer was meaningless — fixed by
  sending `product` explicitly on every preflight. **Follow-up, deliberately not in this change:**
  §6.18.3 also takes a `plan`, which the vendor says is needed to judge `plus_half` eligibility, and
  that is a plausible explanation of ADR-068's missing half-price quote. It is a live GPT money path,
  so it deserves its own change.
  **Margins at the published prices and 1 USD = 6.68 CNY.** Run through the live cost model with
  production's own settings (supplier price + 2 % top-up fee + 0.05 × $0.30 expected-failure share,
  no card-open share on a direct order, minus the configured 1.6 % `zpay_alipay` channel fee):
  | plan | shop CNY | route | supplier USD | gross USD | gross % | net USD | net % | net CNY |
  | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
  | AI Plus monthly | 65 | JP | 4.62 | 5.11 | 52.5 % | 4.85 | 49.8 % | 32.38 |
  | AI Plus monthly | 65 | US | 4.99 | 4.74 | 48.7 % | 4.47 | 45.9 % | 29.86 |
  | AI Pro monthly | 140 | JP | 18.47 | 2.49 | 11.9 % | 1.77 | 8.4 % | 11.81 |
  | AI Pro monthly | 158 | US | 19.99 | 3.66 | 15.5 % | 2.87 | 12.1 % | 19.17 |
  | AI Ultra 20TB | 688 | JP | 92.36 | 10.63 | 10.3 % | 7.12 | 6.9 % | 47.59 |
  | AI Ultra 20TB | 768 | US | 99.99 | 14.98 | 13.0 % | 11.13 | 9.7 % | 74.32 |
  | AI Ultra 30TB | 1399 | US | 199.99 | 9.44 | 4.5 % | 2.08 | **1.0 %** | 13.86 |
  | AI Ultra 30TB | 1558 | JP | 203.82 | 29.41 | 12.6 % | 21.59 | 9.3 % | 144.22 |
  JP is the cheaper route for Plus / Pro / Ultra 20TB and **US** for Ultra 30TB (¥725 / ¥2,900 /
  ¥14,500 beat $4.99 / $19.99 / $99.99, but ¥32,000 ≈ $203.82 is dearer than $199.99), so the
  owner's number goes on the cheaper route of each plan and the dearer region gets its own variant
  price — exactly how the ChatGPT listings are already priced. One shop price per plan would have
  sold the dearer region at or below cost (Ultra 20TB US would have been **−1.59 USD** a sale).
  **Still for the owner to decide: AI Ultra 30TB at 1399 nets 1.0 %, about ¥14 a sale.** Every other
  row sits at or above the catalogue's own `target_markup` of 12 % on the supplier price, which for
  this plan recommends **~1496 CNY** (US) / ~1525 (JP). At ¥14 of margin a single chargeback (tier-1
  rate 15 %) wipes out dozens of sales, so the plan is published at the owner's price but flagged
  here: one price edit in the console fixes it.


- **2026-12-12 production backups are encrypted now (#164), after fixing two things in
  `deploy/backup.sh`.** The owner installed `age` 1.0.0 on c4 and supplied one age recipient, used
  — by their decision — for all three parts: `backup-recipients.txt`, `backup-vault-recipients.txt`
  and `backup-cred-recipients.txt` (0600 on c4; `cred_private_keys.json` exists there, so without
  the third file the script would have sealed the credential key to the vault recipients with a
  warning). The private key is on the owner's Windows machine and exists on **neither** host, so
  nothing in the infrastructure can read its own backups — which is the point, and the reason the
  restore drill is theirs to run.
  First run failed: `archive_volume` runs `tar` with `--cap-drop ALL`, and the uploads volume
  belongs to the app's uid with mode 750, so even root could not traverse it
  (`tar: can't change directory to '/data'`). The trap restarted the fenced writers correctly, so
  the only cost was a ~38 s API pause. Fixed with the weakest capability that works,
  `--cap-add DAC_READ_SEARCH` (read/traverse only, mount still `:ro`, no network, read-only rootfs,
  no-new-privileges). **This mattered beyond the manual run:** `prod.sh backup` installs the script
  before running it, so `/opt/kesiv/backup.sh` was already v2 and the 03:30 cron would have failed
  every night; the installed copy now carries the fix.
  Also added retention, because "keep every generation" is not survivable on a root filesystem at
  90 %: prune only a generation that is COMPLETE **and** carries the `OFFSITE_VERIFIED` receipt
  `prod.sh backup` writes after copying and checksumming the set to another host **and** is older
  than `BACKUP_KEEP_DAYS` (14), never dropping below `BACKUP_KEEP_MIN` (3). Stale `.partial-*` /
  `.cleanup-*` staging dirs older than a day are swept too.
  First encrypted generation: `20261212T044032Z-d1bbd370` — `database.dump.age` 2.8 MB,
  `uploads.tgz.age` 4.2 MB, `bepusdt.tgz.age` 865 KB, plus `config`, `vault-keys` and `cred-keys`;
  every part a valid age v1 file with exactly one recipient stanza; `MANIFEST.sha256` verified on
  c4 **and** again after the copy to `/root/kesiv-backups/`; `metadata.txt` records
  `consistency=writers-fenced` and `schema=0049_downloads`. Whole run, fence included: 44 s.
  **Still open on #164:** (1) the owner must do one restore drill with their private key —
  `age -d -i <key> database.dump.age | head -c 5` must print `PGDMP` — because a backup nobody has
  tested is a guess; (2) the 15 plaintext v1 generations stay on c4 and the dev box until that
  drill passes, since they are currently the only sets anyone can actually read, and the v1
  script's own 14-generation pruning is gone now that v2 replaced it; (3) one key for data, vault
  and credentials is the owner's explicit trade-off — it is simple to hold, but whoever holds it
  can open the database *and* the card-vault keys, so the two-recipient separation the script was
  designed around is not in force; (4) c4 is at 90 % / 2.3 GB free with ~1.8 GB still reclaimable
  from the `rollback-*` images.

- **2026-12-12 `30085d2` deployed to production, demo on the same build, plugin live, Gemini published.**
  Production had been running the `abacb380` build, so this deploy moved four merges at once:
  ADR-069's buyer-safe captcha note, **#160** conversation pins, **#161** fallback contact channels
  and **#162** the file library, with migrations `0048` and `0049` (DB now at `0049_downloads`).
  Deploy: pre-deploy backup first (`/root/kesiv-backups/predeploy-20261212T012013Z`, dump 2.8 MB +
  uploads 4.3 MB + config, sha256-verified on the dev box), then `scripts/prod.sh deploy
  30085d287d76…`: migrate as a one-off while the old release served, rolling update, **digests
  pinned** in `.env` (api `sha256:5bba7442…`, web `sha256:2bacb164…`, replacing the moving `:main`
  tag), every service reporting revision `30085d2`, `prod.sh smoke` all-pass, and the `deployed
  api=30085d2` block written to `/opt/kesiv/image-history.log`. c4 disk was 88 % before and after.
  Verified in the production DB: `download_files` / `download_versions` / `conversation_pins`
  exist, RLS is **enabled and forced** on both new tables, and the widened `attachments` checks
  read `kind IN (image, voice, file, download)` / `purpose IN (chat, product, delivery, download)`.
  Demo moved to the same build once the dev box's `gh` token regained `read:packages` (owner ran
  `gh auth refresh`); `demo-update.sh` then worked with the hardening from #163.

- **2026-12-12 test results for the file library (deployed stacks, not CI).** Demo, 23/23 over real
  HTTP with server-minted sessions (no password handled): a version-less link 404s; a buyer
  downloads v1; the response is `attachment` + `nosniff` + `CSP: sandbox` + `X-Download-Version`;
  **the same URL serves the new bytes after an upload and the old bytes again after a rollback**;
  anonymous is 401 on a `buyer` file and 200 on a `public` one; an ELF renamed `.zip` is 422; a
  disabled file 404s even for the admin's own link; an agent and a buyer both get 403 on
  `/admin/downloads`; the test rows were deleted at the end. Production, 14/14 against the real
  archive: the served bytes hash to the recorded `sha256` (`7f1288e1…`, identical to the source
  ZIP on the dev box), `Cache-Control: private`, the bytes are **not** reachable through
  `/files/<id>` (404 for the buyer, 401 anonymous), and the library is 403 for a buyer.

- **2026-12-12 the Google-cookie helper is in the production library; the Gemini listing is live.**
  Entry `ce8b4336-fb1e-48b4-a381-e4fce790de1e`, slug `google-cookie-extension`, version **1.0.0**
  (19 050 B, `sha256 7f1288e1…`, name normalised to `google-cookie-exporter.zip`),
  `visibility=buyer`, stable link `/api/v1/downloads/google-cookie-extension/file`. **The link is
  deliberately not in any product description:** the owner's rule is that a buyer messages customer
  service before ordering, and `visibility=buyer` would otherwise let any signed-in account fetch
  it. CS pastes the link in the chat; it never changes when the plugin is replaced, which was the
  point of the slug. The demo holds a 229-byte placeholder under the same slug on purpose — the
  real helper is not published on a host where anyone can register.
  Gemini product `45761287-ddde-473c-bfab-11f67ad39b1c` is now **active** (158.00 CNY, cost 129.50,
  stock 3, manual, 24 h ETA / after-sales; `product.updated` audited), taking the catalogue from 10
  to 11 active products. The cost still rests on the FX assumption (JPY 2 900 ÷ 161.23 JPY/USD ×
  7.20 CNY/USD) because the production cost-model FX table is empty.

- **Open after this deploy (2026-12-12):**
  1. **#164 — production backups are unencrypted.** c4 cannot run the v2 age backup (no `age`, no
     recipient files), so `/opt/kesiv/backup.sh` (v1) still writes a plaintext dump, uploads and a
     `config-*.tgz` that **contains `secrets/`, i.e. the vault keys**, on c4 and on the dev box.
     Needs `age` + two recipient files on c4 and the private keys kept off both hosts. The stale
     `#28` pointer in `scripts/prod.sh` (a closed pricing issue) now points at #164.
  2. The two library rows on production were created by an ops script through the service layer
     (the admin routes need a signed-in admin, and admin sign-in needs the owner's 2FA code), so
     there are **no `download.created` / `download.version_added` audit rows** for them — only
     `created_by` + `created_at` on the rows themselves and this entry. Writing audit rows by hand
     was refused on purpose. To have the audit trail, re-create the entry from the admin console.
  3. Unchanged risks: c4 root filesystem at 88 % (~1.8 GB reclaimable in the `rollback-*` images),
     Polygon off in BEpusdt, no real-money USDT test yet, and the dev/prod SSH passwords still
     unrotated.

- **2026-12-12 the demo has been serving stale images since ~2026-12-11 noon — it needs one
  credential from the owner.** `deploy/demo-update.sh` pulls `ghcr.io/…:main`, the package is
  **private**, and the dev box's `gh` token now carries only `gist, read:org, repo, workflow` — no
  `read:packages` — so `docker login` is refused and the pull is denied. The script hid that
  failure (`>/dev/null 2>&1` with no check) and left the old containers running, so it reported
  nothing while the demo sat on the #155-era image: **#156, #159, #160 (pins), #161 (contacts) and
  #162 (file library) are not visible on https://demo.kesiv.com.** An anonymous pull does not work.
  **Owner action:** mint a PAT with only `read:packages` and expose it as `GHCR_TOKEN` (the script
  already prefers it over the `gh` token), or run `gh auth refresh -h github.com -s read:packages`
  on the dev box. Keeping the narrow token is the right end state — the broad `gh` token in
  `docker login` was already a flagged risk. Fixed in this PR: the login failure now exits 1, and
  the script reads only `API_IMAGE` / `WEB_IMAGE` / `PUBLISH_HTTP` instead of sourcing
  `deploy/.env` — sourcing died with exit 127 on `REDEEM_HOST=redeemdemo.kesiv.com, http://…`
  (an unquoted Caddy *site address list*: legal for compose's `--env-file`, not for `source`), and
  it also kept every demo secret out of the deploy shell. The value was quoted on the demo host
  (backup `.env.bak-20261212-redeemquote`); compose resolves it byte-identically. `scripts/prod.sh`
  never sources `.env`, so production deploys were never exposed to this.

- **2026-12-11 Admin file library with versions (`feat/download-library`, owner requests 9+10).**
  The owner wants to hand buyers the Google-cookie plugin ZIP and PDF guides from the product
  details, and said the backend should own the updates: *"the plugin may be updated … we wouldn't
  have to modify the product URL every time."* So the stable thing is a **slug**, not an upload:
  `download_files` (slug, bilingual title/note, `visibility` public|buyer, `status`,
  `current_version_id`) + `download_versions` (version label, attachment, sha256, notes),
  migration `0049`, **ADR-070**. A buyer link is the relative `/api/v1/downloads/<slug>/file` — it survives the
  Markdown sanitizer, so it can be pasted into a description once and works on every shop domain
  including reseller hosts; uploading a new version swaps the bytes behind it, and a rollback is
  promoting the older row. Uploads are admin-only and follow invariant 6: magic-byte allow-list
  (ZIP / CRX / PDF / UTF-8 text), ≤20 MB, random storage key, the sniffed extension forced onto
  the stored name (a PDF named `guide.zip` becomes `guide.pdf`), served only as
  `Content-Disposition: attachment` with `nosniff` + `CSP: sandbox` and never through
  `/files/{id}`. `status: disabled`, an unknown slug and a version-less file all answer 404, so
  the library is not enumerable. Deleting a version or a file **tombstones** its attachment
  (`deleted_at`) rather than deleting the row, because `app_api` has no DELETE grant on
  `attachments`; the bytes go immediately and `purge_deleted_media` retries whatever the store
  could not drop. Admin UI: a "Files & downloads" page (versions table, upload, make-current,
  copy link / copy Markdown, disable, delete). Limits: 100 files per shop, 30 versions per file,
  30 uploads/hour per admin, 30 downloads / 10 min per reader. **Next:** upload the real
  `google-cookie-extension.zip` into it and point the Gemini listing at the slug.

- **2026-12-11 Gemini AI Pro top-up listed on production as a DRAFT, awaiting the owner's publish.**
  Prod product `45761287-ddde-473c-bfab-11f67ad39b1c` (rehearsed first on the demo as
  `7241f8d2-79c3-4a99-a240-c79d24076a17`): price **158.00 CNY** (the owner's number; floor the
  same), `cost_minor` 129.50 CNY, stock 3, ETA 24 h, after-sales 24 h, buyer input on, manual
  delivery, regions US + JP, no backup supplier. **The cost is an assumption to confirm:** the
  vendor price is ¥2,900 JPY and the prod cost-model FX table is empty, so it was converted at the
  vendor's own snapshot (161.23 JPY/USD × 7.20 CNY/USD ≈ 129.50 CNY) — if the owner keeps a
  different internal rate, fix `cost_minor` before publishing. The description carries the two
  mandatory warnings the owner dictated: the buyer must message customer service for the plugin
  link **before** ordering, and must **remove the payment methods / billing information from the
  Google account first** or the card can be locked and the order fail. Caveat of the manual flow:
  the buyer's Google session arrives as a chat message (plaintext until recalled) — the reason to
  add Gemini to the direct engine (sealed credentials) rather than leave this permanent.

- **2026-12-11 Rich text product details: already implemented, no work needed (owner request 11).**
  `description_i18n` is Markdown rendered server-side at write time into `description_html_i18n`
  by `app/core/markdown.py` (markdown-it-py with raw HTML off, then an nh3 allowlist): headings,
  lists, tables, bold/italic/code, blockquotes, **images** (`img src` restricted to our own
  `/api/v1/files/<uuid>` uploads, so no external beacon) and **hyperlinks** (http/https/mailto,
  forced `rel="noopener noreferrer nofollow"` + `target=_blank`); relative links such as a file
  library URL pass through. The admin has `MarkdownEditor.vue` (bold / heading / list / link,
  paste-and-drag image upload, live preview), and because the stored field is plain Markdown over
  the admin API, bulk listing and AI-generated descriptions need no new surface. Recorded here so
  a future session does not re-investigate.

- **2026-12-11 ZovoCard docs refreshed, §6.21 declined, and the captcha wait is named (ADR-069).**
  The owner's new bundle replaced the single `zovocard-openapi.md` with `zovocard-direct.md`
  (top-up + CDK, §6.18–§6.21) and `zovocard-cards.md` (account and card operations, §6.1–§6.17),
  and added `zovocard-fx.md` (price / FX snapshots, card-BIN effective rates) and
  `zovocard-proxy.md`. That directory is git-ignored (the repo is public), so the refresh lives on
  the dev box with a `README.local.md` recording each bundle and an `_archive/` of the previous
  one; only the references in tracked files moved. Nothing documented before was lost: every
  section heading of the old file exists somewhere in the new bundle.
  New vendor features read: **6.18.0.2 Gemini / Google One AI** (credential = Google cookie JSON
  or `email----password[----TOTP]`, plans `ai_plus_monthly` … `ai_ultra_monthly`, payment region
  **US or JP only**, read-only preflight, no preflight token), 6.18.0.3 Hermes, 6.18.0.4
  per-product access switches, 6.18.8c CDK captcha, 6.18b session refresh, 6.19a subscription and
  billing query, **6.21 customer self-service captcha → declined, ADR-069** (it needs `js.stripe.com`
  in the buyer's browser against invariant 8, inside a 180 s window, and a challenge finished
  after the deadline still charges the card with the order already failed and no vendor
  reimbursement; a captcha the vendor cannot solve ends `failed_precharge` with nothing charged,
  which already fails over to zzshu). What the decision did add: `map_progress` returns a
  buyer-safe `note` (`verifying`) while the vendor's stage is a captcha, so the order page explains
  a wait of up to three minutes instead of showing a stalled "processing" — the staff side
  (Telegram `event_direct_verify` + staff SSE `attention`) already existed.
  Live read of our own account (`GET /gpt-direct/plans?product=gemini`): all five Gemini plans
  `purchasable`, service fee 0, regions US (USD) and JP (JPY); `ai_pro_monthly` is $19.99 in the US
  and ¥2,900 in Japan, and with JPY at 161.23/USD (vendor `/fx/rates`) **JP is the cheaper route**
  at ≈$18.0 against $19.99. **Next:** Gemini support in the direct engine and the product listing
  at 158 CNY routed to JP (owner 2026-12-11); every GPT plan we sell needs a zzshu standby, which
  ADR-069 makes an operational requirement rather than a nice-to-have.

- **2026-12-11 Fallback contact channels (`feat/contact-channels`, owner request).** The Kesiv
  thread was the buyer's only channel, which is thin when an order's placement fails. New settings
  section `contacts` (admin only): up to 8 channels (`kind` = telegram / whatsapp / wechat / qq /
  line / email / discord / phone / other, optional label, a handle and/or an `https://` link) plus
  two independent switches — `presales_enabled` (shown in the chat with the welcome bubble) and
  `on_failure_enabled` (the delivery worker posts the list into the thread, and the order page
  shows it, when an order goes to `manual_review` because delivery or the upstream purchase
  failed — once per order). `GET /site` withholds `note` and `items` entirely while both switches
  are off, so turning the feature off removes the data from the public payload. The URL is
  https-only in both the schema and the normalizer (it becomes a link in a buyer's browser) and the
  chat message is composed server-side in the buyer's language, because a system message carries
  plain text; there is deliberately **no** `chat.system.contact_channels` i18n key — a key would
  replace the list with a generic line. Admin: a new "Contact channels" settings tab.

- **2026-12-11 "Pin to top" in the chat lists (`feat/conversation-pins`, owner request).** An
  automatic order notification bumps `conversations.updated_at`, so the thread that mattered (a
  CS case, an after-sales thread, a buyer being followed up) slid down a list ordered by activity.
  New table `conversation_pins(tenant_id, conversation_id, user_id, created_at)`, migration `0048`,
  PK `(conversation_id, user_id)`: a pin belongs to **the viewer**, not to the thread — two agents
  disagree about what is urgent and a buyer's pin is their own, and nobody can see anyone else's.
  `PUT|DELETE /conversations/{id}/pin` (buyer) and `…/admin/conversations/{id}/pin` (staff, the
  signed-in agent), both idempotent, ≤20 per viewer. Both list queries now order *pinned first,
  then `updated_at` desc, then id*, so paging is unchanged. `Conversation.pinned` is `null` in the
  realtime `conversation` event — that payload goes to every agent at once, so it cannot know whose
  list it lands in and the client keeps the flag it holds (`mergeConversation`). Buyer UI: swipe a
  row (Vant `swipe-cell`) → Pin / Unpin, with a tag and a left accent on a pinned row. Staff UI: a
  pin button in the row's corner (hover, or always when set) plus a "Pinned" tag. Not to be
  confused with the existing pinned **messages** inside a thread (`messages.payload.pinned`).

- **2026-12-11 One build per deploy (`fix/deploy-one-build`, owner request after the procurement
  drift).** `scripts/prod.sh deploy [tag]` no longer deploys "whatever `:main` means right now":
  it pulls the tag by name, resolves it to a content **digest**, reads the build revision from the
  image label, and pins both digests in `c4:.env` (previous file kept as `.env.prev`) before the
  migration — so the migrate one-off, every service and any later `up -d` on the box act on one
  build. It refuses to deploy when api and web are different builds (a half-published CI run),
  when the image carries no revision, when the build is an **ancestor** of what runs (a downgrade:
  exactly 2026-12-11, where a failed Trivy job left `:main` three commits behind `main`), or when
  the files c4 runs the stack from do not match the build. After `up` it checks that every running
  container built from our images reports that one revision, and fails if not. Escape hatches:
  `PROD_ALLOW_DOWNGRADE=1`, `PROD_ALLOW_FILE_DRIFT=1`, `PROD_IMAGE_TAG`. A migration failure
  restores `.env.prev`; an `up` failure keeps the new pins (a re-run is the idempotent fix) and
  prints the rollback path. New read-only `scripts/prod.sh verify [tag]` reports the same checks
  and changes nothing. The file check follows the compose files' own bind mounts
  (`Caddyfile.prod`, `postgres-init/`), so the list cannot go stale — and note `deploy/Caddyfile`
  is NOT among them: production mounts `Caddyfile.prod` over it. Validated against production:
  `verify` green, digest resolution for both `:main` and `:<sha>` equals the running image id,
  the downgrade guard fires for `aecb980` → `abacb38`, the `.env` rewrite keeps every other value
  (including ones with `#`, `=`, `$`) and the file mode. **Next:** the write path (pin → migrate →
  up) has not been exercised as a whole; the next real deploy is its first run.

- **2026-12-11 `aecb980` deployed to production (ADR-066 card freeze/hold + migration 0047, ADR-068
  half-price source chain + the staff diagnostic).** Pre-deploy: fresh backup on c4
  (`20261211T163038Z`, dump `pg_restore --list`-clean) copied to the dev box
  (`/root/kesiv-backups/predeploy-20261211T163038Z/`, SHA256 equal on both sides); no order,
  payment or procurement job in flight; no `deploy/` change since the running `71b699e`; demo
  rehearsal of the same images first. Deploy: `run --rm migrate` took the DB 0046 → 0047
  (`procurement_jobs.card_hold_until` + `ix_procurement_jobs_card_hold` present), rolling
  `up -d --wait` to healthy, `smoke` all 15 checks green, `pre-deploy` / `deployed` /
  `post-procurement` blocks in `/opt/kesiv/image-history.log`
  (api `sha256:eecf55e6…`, web `sha256:7487110b…`).
  **Found during the deploy:** `scripts/prod.sh deploy` never updated `procurement`. It is behind
  compose profile `procurement` (like `bepusdt` behind `usdt`), and the script set no
  `COMPOSE_PROFILES`, so the half-price chain went live in `api` while the process that actually
  runs it kept serving `71b699e`. Recreated it by hand, and the script now sets
  `COMPOSE_PROFILES=procurement,usdt` on every compose call (`docs/production.md` →
  "Profile-gated services", with the per-container revision check to run after a deploy).
- **2026-12-11 The half-price check verified in production with the owner's own session (ADR-068).**
  One run of Procurement → Regions → "Half-price check (diagnostic)" against the live stack, for the
  enabled `plus_half` / `EG` source, with the session the owner saved on the dev box (plan
  `free`, session valid into 2027-03):

  | source | status | reason / evidence |
  | --- | --- | --- |
  | zovocard | `unavailable` | `plan_not_quoted` — the vendor does not price `plus_half` for this region |
  | zzshu | **`passed`** | promotion `plus-2-months-50-pct-off`, current plan `free` |
  | chatgpt | **`passed`** | the account's own campaign list contains `plus` |

  **Verdict `passed`** — the owner was right and the store was wrong: before ADR-068 the first row
  alone (`ineligible/plan_not_quoted`) decided the check, which is every half-price row prod has
  (`10:27`, `09:19` on 2026-12-10, plus one `unavailable/timeout_after_send`). The diagnostic stored
  nothing: `half_price_checks` still holds those 3 rows, newest still `10:27`. The admin bundle on
  c4 serves the panel (`half-checks/diagnose` in `/srv/admin/assets`). Session used once.
  **Next:** one live half-price order end to end. A passing check is **not** a promise the vendor
  will execute: the execution gate now only refuses account-level reasons, so ZovoCard can still
  refuse `plus_half` at charge time, which fails over to zzshu (ADR-054).
- **2026-12-11 `sec/caddy-compress` (#155 → `abacb38`): main CI unblocked.** Main for `ca0dc41` failed
  "Build images + Trivy (web)" on `github.com/klauspost/compress` v1.20.1 inside `/usr/bin/caddy`
  (CVE-2026-116591, HIGH, fixed 1.20.2) — the same Dockerfile had passed hours earlier on the PR, so
  only the Trivy DB changed. The xcaddy stage gained a third `--replace` (pinned `v1.20.5`, the
  current 1.20 patch) and asserts it in the existing `caddy build-info` check. Because that job
  failed, the E2E smoke and both GHCR pushes were skipped, so `:main` was stuck at `aecb980` and
  ADR-067 (the 2FA code helper, #154) could not be deployed. Main CI for `abacb38` then went green
  end to end and published both images.
- **2026-12-11 `abacb38` deployed to production (ADR-067 on-device 2FA code + the Caddy rebuild).**
  Second deploy of the day, through the fixed `scripts/prod.sh`, which recreated `procurement`
  on its own this time; fresh backup `20261211T165542Z` first, no migration (0047 is head), all four
  app containers report `rev=abacb38…`, smoke green, `pre-deploy` / `deployed` blocks written.
  Verified on the demo first, then in production: `caddy build-info` inside the running web
  container shows `github.com/klauspost/compress v1.20.1 => v1.20.5`, so the CVE is fixed in the
  binary that actually serves, and Caddy serves normally after the rebuild. The 2FA helper is live:
  `https://shop.kesiv.com/assets/` serves both the strings (`Get 2FA code`, `Hide 2FA code`,
  `Changes in {s} s`, "worked out on your own device", and the zh-CN set) and the implementation
  (HMAC / SHA-1 via `crypto.subtle.importKey`, RFC 4648 base32 alphabet), on top of the RFC 6238
  vector tests in CI. **Next:** a delivered order carrying an authenticator secret is still needed
  to see the button in a real buyer view.

- **2026-12-11 Round 2 PR3: the 2FA code of a delivered account, on the device (`feat/delivery-totp-helper`,
  owner round 2, ADR-067, frontend only).** A delivered field that is an authenticator secret (the owner's
  label, or a long base32 value in a multi-field card) gets "Get 2FA code": six digits computed in the page
  (Web Crypto, RFC 6238, 30 s), a countdown, copy, and a line saying what to do with it and that it is worked
  out on the device. No link to a third-party 2FA page: the secret is a live factor of the account we sold.
  `pickOtp` makes every one-time-code box accept what people paste ("123 456", "code: 123456") and stay empty
  when the paste holds no code at all (buyer 2FA field, staff sign-in, turning 2FA on, funding step-up).
  Tests: `totp.test.ts` (RFC 6238 vectors, the field rule, `pickOtp`). **Next:** ship with the batch; manual
  delivery text is still plain text, so accounts with a 2FA secret should be sold in the card format.
- **2026-12-11 Round 2 PR3: the half-price check asks every source (`fix/half-price-eligibility`, owner
  2026-12-11, ADR-068).** The owner's session that both resellers call eligible was refused by the store: the
  check treated "ZovoCard did not quote the `*_half` key" as "the account is not eligible" (an inference of
  ADR-060) and recorded zzshu's contradicting answer beside the refusal. Now a missing price is `unavailable`,
  not `ineligible` (`plan_not_quoted` / new `no_quotes`), and the check asks ZovoCard -> zzshu -> ChatGPT's own
  promotion list, stopping at the first source that settles it (a pass, a rejected session, or an account-level
  refusal); a soft no never refuses a buyer alone, and an undecided check is `unavailable`. Every answer is kept
  in `detail['asked']`. The ChatGPT step is bounded (2 per buyer per hour, on top of 3/10 min per buyer, 60/h per
  tenant and the 6 h per-session dedup) and runs only where a client is configured (`__main__` now sets one).
  zzshu's flag is matched inside the vendor's wording. The engine's execution gate stops refusing a plan the
  preflight did not price (the vendor enforces the key itself, before any charge). New staff tool: Procurement ->
  Regions -> "Half-price check (diagnostic)" (`POST /admin/procurement/half-checks/diagnose` ->
  `/internal/half-diagnose`): one pasted session, every source's own answer, the verdict a buyer would get, the
  session's masked account / plan / expiry; no row, nothing stored, use one session once.
  **Next:** deploy with the batch, then run one live half-price order end to end (a pass is not a promise: the
  vendor can still refuse at execution, which now fails over to the standby source).
- **2026-12-11 Round 2 PR2: a used dedicated card is frozen, not deleted (`feat/dedicated-card-hold`, owner
  2026-12-11, ADR-066, migration 0047).** The dedicated card of a zzshu order is refunded and FROZEN when the
  order ends (ZovoCard `/cards/freeze`, vmcardio `/v2/freezeCard`), so it refuses later charges while a late
  refund from the vendor still lands on it, and is deleted when the hold is over: funding setting
  `zzshu_card_hold_days` (default 7, 0-90, 0 = the old delete-at-once), `procurement_jobs.card_hold_until` and
  the throttled `sweep_held_cards` pass. A refused freeze falls back to the delete; a create refusal still
  deletes at once. The console's order read no longer finishes the card (`JobSpec.read_only`). Timeline
  `card_frozen` / `card_swept` and `procurement.zzshu_card` carry `frozen` and `hold_until`.
  **Next:** deploy with the batch (migration 0047 first), then watch the first frozen card through its hold.
- **2026-12-11 Pay pages open the order; chat values without icons (`feat/pay-redirect-smart-text`, owner round 2
  items 8 + 9, frontend only).** Alipay and USDT pay pages: once the payment shows, "Opening your order in 3 s…" then
  the order page (codes, delivery) replaces the pay page; "Stay here" cancels; the countdown pauses in a background
  tab; a cart checkout (`C…`) goes to the order list; "View order" now opens the order itself. Chat smart text: an
  email, order number or number is plain underlined text (the ✉ / 🧾 / # icons read as labels); a tap opens a small
  sheet: Copy, Call (7-15 digit numbers, `tel:` with digits only), Send email (`mailto:`), View order, and in the staff
  console "Search orders" (Orders list filtered by the value, new tab). Links still ask before opening. 44 px actions,
  Escape closes. Tests: `linkify.test.ts` (+ numbers, phone rule), `smart-text.test.ts`, `paid-redirect.test.ts`.
- **2026-12-11 Batches 2-4 deployed to production (`71b699e`: #142 / #143 half-price for guests + zzshu fallback and
  shadow, #144 delivery labels per language, #145 buyer-price calculator, #148 payment channels per product, #147
  anti-scam notice, #149 inbox buyer-risk panel; test fixes #141 / #146) (`docs/batch24-closeout`).** Owner decisions:
  images from CI artifacts again (the GHCR token is still refused) and the human-review sign-off for #148. Demo first
  (`c3557b0`, then `71b699e`, a backup before each): DB 0044 -> 0045 -> 0046, all services healthy, the E2E smoke
  passed up to registration (the demo's `email_verify_on_register`), spot checks: risk panel (admin full address,
  agent masked, buyer 403, staff account 404), the scam notice in the web bundle, a product limited to Alipay showed
  only Alipay in its order totals and refused USDT with 422 `channel_not_allowed` (restored afterwards). Production:
  pre-checks (no open orders, payment attempts or checkouts; DB at 0044; 4.7 GB free), dump + config backup to the
  dev box (SHA256SUMS), rollback tags `goods24-{api,web}:rollback-8583b06`, `pre-deploy` / `deployed` blocks in
  `image-history.log`; images from CI run 48732321567's artifacts, identical on c4 by layers, config and labels;
  migrate 0044 -> 0046 (0045 gave 10 of 19 products their bilingual labels; no product is limited to some channels
  yet), then the app services only (Postgres / Redis / BEpusdt untouched). Smoke all PASS. One client got six 502s
  in the 5 s while the api container restarted; no errors since. c4 disk 4.1 GB free (81 %). Issues #131-#133
  commented, none closed (still open: the dual-supplier `upstream_direct` failure UX; fee overrides, per-variant
  lists and amount caps; VPN / honeypot / velocity / staff-offline guards). **Next:** staff add English labels to
  the 3 active products whose label is Chinese only; read the half-price shadow verdicts before touching the
  ZovoCard rule; a new GHCR `read:packages` token on the dev box.
- **2026-12-11 Batch 3 PR9: payment channels per product (`feat/product-pay-channels`, issue #132 §1, ADR-063,
  migration 0046).** `products.pay_channels` (`NULL` = every enabled channel) narrows a product to some channels, e.g.
  USDT only for high-value items. Orders are priced with the first allowed channel. Carts use the channels every
  line allows (none in common: 422 `channel_conflict_in_cart`). Each pay path and the payment challenge refuse
  other channels (422 `channel_not_allowed`) before anything is re-priced or reserved. `channel_totals` lists only
  allowed channels, so the storefront picker, buy sheet and cart offer just those. The console has a
  "Payment methods" multi-select. Not built (owner plan): per-variant lists, amount caps and fee overrides.
  **Next:** a security-reviewer / payment-auditor pass and an owner review (payment path).
- **2026-12-11 Batch 4 PR10: anti-scam notice with every payment QR (`feat/pay-scam-notice`, issue #133 §5,
  ADR-064, frontend only).** The Alipay and USDT pay pages show "pay only for your own order" with the order
  number, the amount and a scam warning, in the same card directly above the QR. The QR image itself is unchanged.
- **2026-12-11 flaky typing-limit test fixed (`test/typing-limit-clock`, test only).** The chat typing limit is a
  fixed 3 s window; two requests that straddled a window edge both passed, so
  `test_typing_authz_rate_limit_and_event` failed now and then (CI run on PR #142). The test now freezes the
  limiter clock, as the redemption log-budget tests do.
- **2026-12-11 Batch 4 PR11: buyer-risk panel in the staff inbox (`feat/inbox-buyer-risk`, issue #133 §6, ADR-065).**
  `GET /admin/users/{id}/risk` returns, from stored data only: the account facts, the buyer's order counts (paid,
  awaiting payment, expired / cancelled unpaid, held, refunded, paid total), up to 5 addresses from the last 30 days
  with "other buyers on this address" and blocked flags, and the latest user agent. Full addresses are
  admin-only; other staff see them masked. The inbox side panel shows this with Suspend (staff) and Block (admins)
  presets. Not built: country / VPN intelligence, fingerprints, auto-bans.
- **2026-12-11 Batch 3 PR8: buyer-price calculator in the console (`feat/buyer-price-calculator`, issue #132 §3,
  ADR-062).** Product and variant editors get "Price from what the buyer pays…": a target total and an enabled
  channel give the largest list price whose total does not exceed it (exact or not, nearest totals, the same price
  via the other channels); "use" fills the price field. Helper `buyerPriceFit` / `pricePoint` in `packages/shared`
  (the storefront's `lineFee`); channels from `GET /site/payment-channels`. No API change. Parity vectors (brute
  force, incl. `fee_round_whole` gaps) checked by vitest and by pytest against the server's `split_amount`.
  **Next:** PR9 per-product allowed channels + per-channel amount caps.
- **2026-12-11 Batch 2 PR7: delivery labels per language (`feat/delivery-labels-i18n`, issue #131 §4, ADR-061,
  migration 0045).** `products.delivery_format_i18n` (`{en?, zh-CN?}`); the product view's `delivery_format` and the
  order's `delivery_info.format_labels` use the buyer's language, else the old `delivery_format`. Create / patch
  refuse labels whose count differs between languages (`delivery_format_mismatch`). The migration gives the API's
  English defaults (`Card code`, the direct and card-mode defaults) their Chinese labels; staff-typed labels are left
  alone. Console: English / Chinese label tabs, bilingual presets (+ redeem code, Apple ID), a mismatch warning that
  blocks saving. Tests: `test_delivery_format_i18n.py` (buyer language incl. delivered order labels, fallback, count
  rule incl. separator changes, input validation, cross-tenant patch refused, the migration backfill), admin unit tests.
  **After deploy:** staff add English labels to the 6 products whose labels are Chinese only.
- **2026-12-11 Batch 2 PR6: zzshu subscription lookup as fallback and shadow of the half-price preflight
  (`feat/halfcheck-standby`, issue #131 §2, ADR-060, owner decision "fallback + shadow").** `ZzshuSupplier.half_price_check`
  reads `POST /tools/subscription-lookup` (read-only, free; only the verdict fields are kept, the e-mail and
  subscription details are dropped). In `procurement/halfcheck.py` ZovoCard still decides; zzshu decides only when
  ZovoCard could not answer (`detail.via = zzshu`), and on ZovoCard's `plan_not_quoted` zzshu's verdict is recorded as
  `detail.shadow` while the refusal stands. ZovoCard read timeout 45 s -> 20 s, zzshu 15 s. `HalfCheck` moved to
  `suppliers/base.py`; the zzshu mock answers the lookup. Tests: `test_halfcheck_standby.py` (fallback for timeout and
  error with the order running at ZovoCard, zzshu refusals, both down / garbled / slow, no standby, another
  tenant's zzshu never used, no fallback when the plan cannot run, shadow kept beside the refusal with no e-mail
  stored or logged, other ZovoCard answers never ask zzshu, the verdict parser, the adapter).
  **Next:** measure the shadow verdicts in production before touching the ZovoCard rule; PR7 `delivery_format_i18n`.
- **2026-12-11 Batch 2 PR5: guests may run the half-price check (`feat/halfcheck-instant`, issue #131 §3, ADR-059).**
  `create_check` no longer refuses instant accounts (`half_check_register` is gone). An instant buyer pays a fresh
  `halfcheck` proof of work per check (verified before any budget is spent) and has extra budgets: 3 / 10 min and
  10 / day per address, 30 / day per /24 (/48) network. Registered buyers are unchanged. Storefront: a guest buying a
  half-price plan gets an instant account, then the check sheet (proof of work with progress), then the order; no
  login redirect. `chatgpt_direct` keeps its 24 h account-age rule (production uses `vendor_preflight`). Tests: proof
  required / wrong scope / single use, the guest buys, the shared address budget, registered buyers unaffected.
  **Next in Batch 2:** PR6 zzshu `subscription-lookup` fallback + shadow verdict; PR7 `delivery_format_i18n`.
- **2026-12-11 flaky redemption log-budget tests fixed (`test/redeem-log-budget-clock`, test only).** The budget is a
  fixed 60 s window (`ratelimit.hit`), so 40 requests that crossed a minute boundary got two budgets (CI saw 39 rows
  instead of 30). Both log-budget tests in `test_redeem_admin.py` now pin the limiter clock to mid-window, the same
  pattern as `test_chat.py` and `test_commerce_v5.py`. No application change.
- **2026-12-11 Batch 1 deployed to production (`8583b06`: #135 Redis ACL, #136 reconciler, #137 held-order exits,
  #138 deploy history / log trim / disk alert) (`docs/batch1-closeout`).** Demo first (dev box, `/opt/24goods-demo`,
  was `4fb8db2` / #78): backup, ACL runbook rehearsed (SET / MGET / DEL on `rl:proc:*` ok, other keys `NOPERM`),
  DB migrated 0037 -> 0044, all services healthy on `8583b06`; the E2E smoke passed up to registration, which the
  demo's own `email_verify_on_register` setting blocks (CI's E2E on the same images passed in full). Production:
  pre-checks (no open orders / attempts, DB at head 0044), dump + config backup to the dev box (SHA256SUMS), rollback
  tags `goods24-{api,web}:rollback-1d3325c`, `pre-deploy` / `deployed` blocks in `image-history.log`. The GHCR token
  had expired, so (owner decision) the images came from CI run 48625861353's artifacts, verified identical on c4 by
  layers + config and revision label (procedure in `docs/production.md`); app services only, Postgres / Redis /
  BEpusdt untouched. Then the Redis ACL runbook (live check as `procurement` ok; two requests hit a 500
  `BusyLoadingError` during the one-second AOF reload), the BEpusdt log trim (`task.log` 283.9 MB -> 5.2 MB), smoke
  all PASS, no warnings since. BEpusdt was idle (it scans a chain only while a trade waits, plus 3 h). Issues
  #129-#131 commented; none closed (pricing, X Layer RPC, encrypted backups, stale funding row and Batch 2 items
  remain). Follow-ups here: docs say CI starts on push / PR again (since 2026-12-10), the artifact deploy fallback,
  and `record-images` prefers the referenced repository's digest. **Next:** a new GHCR `read:packages` token on the
  dev box; Batch 2 (half-price for instant buyers, zzshu fallback + shadow verdict, `delivery_format_i18n`).
- **2026-12-11 picomatch audit exception re-reviewed and extended to 2027-01-16 (`sec/picomatch-review`, owner
  approved).** GHSA-fc5q-39xc-vjpf still has no patched release (`<= 4.0.7`, nothing after 4.0.7) and the latest
  vue-router (5.7.0) still depends on `picomatch ^4.0.7`, so neither an upgrade nor removing it is possible. Re-verified
  per the review procedure: one version, reached only through `vue-router@5.4.0`; the production web image of
  `8583b06` has no Node.js and no `picomatch` / `tinyglobby` / `unplugin` in its 184 shipped JS files. New
  `MANDATORY REVIEW: 2027-01-16` in `frontend/pnpm-workspace.yaml`; results in `docs/security-exceptions.md`.
- **2026-12-10 Deploy history with digests, BEpusdt log trim, disk alert (`fix/ops-deploy-history`, issue #129).**
  `scripts/prod.sh deploy` wrote only the image ids that ran BEFORE a deploy (the last hand-written entries stop at
  #125). It now appends a `pre-deploy` and a `deployed` block (time, api revision, optional `DEPLOY_NOTE`, every
  container with its image reference and content digest); `scripts/prod.sh record-images` does the same by hand.
  BEpusdt's own `task.log` (no volume, no rotation, 283 MB, mostly Polygon RPC warnings) gets an hourly trim on c4
  (`deploy/trim-bepusdt-log.sh` via `scripts/prod.sh install-log-trim`: above 50 MB keep the last 5 MB, cut in place
  with `fallocate --collapse-range`, safe for the O_APPEND writer; tested against a concurrent appender). The
  reconcile tick sends platform staff a Telegram alert when the shared host disk is below 15 % / 3 GB free (at most
  every 6 h). Runbook: `docs/production.md` "Disk space", "USDT" logs, "Update", "Rollback". Tests:
  `tests/test_disk_alert.py`.
- **2026-12-10 Exits for held orders (`fix/held-order-exits`, issue #131 item 1 / #130 item 3, ADR-058).** (1) A
  staff price change while the buyer's pay attempt is open now asks for a confirmation (409 `reprice_open_payment`,
  the console confirms and resends); the audit row keeps the exact old subtotal / fee. (2) A payment of the price
  before the change (`amount_changed` / `amount_mismatch` hold) is accepted with "accept the paid amount": the old
  price is restored only when the payment equals it exactly (no promo, parts recorded), `order.price_reverted` is
  audited and the payment ledger that settle skipped is booked; before, every accept of such a hold failed the ledger
  check and only a refund was left. (3) An SMS order whose session failed can be handed over by hand (admin): the code
  is sealed into `card_stock` and delivered by the worker from the hold (never in clear in DB / audit / outbox); the
  buyer's SMS panel then reveals it. `hold.actions` / `paid_differs` drive the console buttons; new error codes in
  shared i18n (en + zh-CN). Tests: `tests/test_issue131_held_exits.py` (revert + ledger, mismatch refused, no-confirm
  path, SMS hand-over incl. plaintext scan, open session refused, cross-tenant).
- **2026-12-10 Reconciler stops polling abandoned attempts of paid payables (`fix/reconcile-abandoned-attempts`, issue
  #130 item 4).** `close_abandoned` closed an open attempt older than 72 h only when its payable was expired /
  cancelled / refunded; an attempt the buyer abandoned for another gateway or channel on an order that was then paid
  stayed `ready` / `superseded` and was re-queried hourly for ever (production: 374 and 248 polls). Now also `paid`,
  `delivered`, `completed`, `manual_review` (only `pending_payment` keeps its attempts open); the rule is unchanged
  otherwise (a fresh gateway query must say unpaid / not found, a late payment still settles by `gateway_ref` and
  raises the duplicate-payment alert). The tick's back-off bookkeeping (`checked_at`, `attempts += 1`) now touches only
  open attempts, not the settled / closed / failed siblings of the same payable. Tests in
  `tests/test_issue72_payments.py` (each paid state, a paid answer or a younger attempt stays open, settled sibling
  untouched).
- **2026-12-10 Redis ACL for the SMS route cooling (`fix/redis-acl-procurement`, issue #130 item 1).** The `procurement`
  Redis user (bootstrap.sh) had no MGET / SET / DEL, which `procurement/sms.py` uses for route cooling and no-code
  streaks and `procurement/halfcheck.py` for its dedup cache. Production logged `sms streak not counted (redis)` 3x
  (2026-11-28, 12-09, 12-10), and the MGET failure was swallowed silently, so a failing route was never cooled
  since #127. Now `+mget +set +del` (still only `~rl:proc:*`), the swallowed read logs a warning, every SMS Redis
  warning names the error class. New `backend/tests/test_redis_acl.py` builds a Redis user from the exact
  bootstrap.sh line and runs the SMS cooling / streak, `hit()`, the half-check cache and the progress publish
  through it, and checks the user still cannot write other keys, list keys or publish elsewhere (all other tests use
  the default Redis user, which is why this slipped through). Existing deployments: `docs/production.md` "Redis ACL"
  (in-place edit of `secrets/users.acl`, then restart redis; AOF keeps the data).
- **2026-12-10 Maintenance plan for issues #129-#133 (owner approved: 4 batches, standing deploy approval per batch).**
  Verified against code, production logs and data (details on each issue): B1 = production P1 fixes (Redis ACL for SMS
  cooling, reconciler closing abandoned attempts, exits for held orders, deploy history / log trim / disk alert); B2 =
  half-price check for instant buyers, zzshu lookup as fallback + shadow verdict, `delivery_format_i18n`; B3 = buyer-price
  calculator, per-product allowed channels; B4 = anti-scam pay notice, inbox buyer-risk panel. Postponed / rejected with
  reasons on #132 / #133: per-product fee overrides, fingerprinting, MaxMind, velocity engine, offline guard, honeypot
  auto-ban. **CI:** push / pull_request events still start no workflow on this account and PRs #110-#128 were merged
  without any CI run; from now on every branch and `main` get `gh workflow run CI --ref <branch>` before merge / deploy.
  Production ops done 2026-12-10 18:05 UTC (owner approved): channel `usdt_polygon` disabled through the console's own
  settings function (audit `site.updated` + `ops.operator_script`; BEpusdt cannot scan Polygon, its RPC needs a paid
  plan, so a Polygon payment would never be detected); buyers now see Alipay and USDT X Layer only.
- **2026-12-10 vue-i18n 11.4.17 -> 11.4.25 (`sec/vue-i18n-audit`).** GHSA-9qc3-h48f-7h96 (high, `@intlify/*` <
  11.4.19, `sanitizeTranslatedHtml` bypass) made `pnpm audit --prod --audit-level high` fail, so the frontend CI job
  and every `main` publish were red (baseline CI run on `main`, 2026-12-10). Not reachable here (no translated HTML is
  rendered; rich text goes through the server's nh3 + `SafeHtml`), upgraded anyway. 11.4.25 (2026-12-02) is the newest
  release older than the 7-day Dependabot cooldown (`minimumReleaseAge` refuses 11.4.28). Open: the picomatch exception
  (GHSA-fc5q-39xc-vjpf) reaches its mandatory review on 2026-12-17; vue-router 5.7.0 still depends on picomatch 4.0.7
  (no patched release), so the exception needs a fresh check and an owner decision before that date.

- **2026-11-27 18:48 UTC PRODUCTION DEPLOY of #127 (SMS verification codes, ADR-057; owner: "proceed with development
  and deploy to the production environment").** c4 runs `1d3325c` (api / web / delivery / procurement healthy), migration
  `0044_sms_sessions` applied (FORCE RLS on `sms_products` / `sms_sessions` / `sms_attempts`), 105 orders before and after,
  `prod.sh smoke` all pass. Dump `/root/kesiv-backups/predeploy-20261127T183358Z/goods24.dump` (sha256 verified, also on
  c4 with `procurement.env.bak`, 54 tables); rollback images `goods24-{api,web}:rollback-02859f7` and `:rollback-91324a2`
  (`:rollback-7dcf5a4` removed for disk; c4 root 92 %). `env/procurement.env` gained `HEROSMS_APP_SECRET` (same key as
  OpsDev). One-off operator script (audit `ops.operator_script`): supplier `herosms` (production, enabled, priority 400,
  id `6b1be78e…`), product "OpenAI (ChatGPT) SMS verification code" (`01ee26f9…`, category `chatgpt`, ¥7.61 + 5 % Alipay
  fee = ¥8.00; USDT ¥7.61), SMS settings = spec defaults, enabled. First availability check 18:50:13 UTC: in stock, stock
  12 (HeroSMS USD 10.73 / 0.85 cap). The GHCR token in `/root/.secrets/ghcr_token` is refused (`denied`); pulls still
  work. **Owner next:** one real purchase to walk the buyer flow (pay ¥8, Get number on the order page, enter it on
  OpenAI, code appears), then mark the result; keep the HeroSMS balance topped up (shared with OpsDev).

- **2026-11-27 SMS verification codes, `upstream_sms` (`feat/upstream-sms`, ADR-057, owner request).** Spec + data:
  [`docs/research/sms-upstream-2026-11-27.md`](research/sms-upstream-2026-11-27.md) (OpsDev: 5/5 OpenAI JP codes, median
  29 s; HeroSMS 24 h rate JP 56.8 %; listed stock is not buyable stock). One code per order, no buyer choices, "one code or
  a full refund". After payment the buyer presses "Get number" on the order page; procurement rents a number from HeroSMS
  (ordered routes JP 182 -> TH 52 -> US 187 with USD caps 0.60 / 0.30 / 0.85, `NO_NUMBERS` and 3-no-code streaks cool a
  route in Redis), polls every 3 s, seals the first code (`<code>----+<number>`) into `card_stock` and delivery delivers it
  (reveal); swap after 120 s (old number cancelled = refunded upstream), 5 numbers / 30 min window / 72 h to start; a
  failed session -> `procure.failed` -> `manual_review` (manual refund, owner). Stock = enabled, live route, daily cap
  (30), HeroSMS balance covers open sessions + 1 at the highest cap; checkout: qty 1, 3 per buyer per UTC day, not in
  carts. Adapter `herosms` (suppliers row, key `HEROSMS_APP_SECRET` in procurement.env only), migration `0044_sms_sessions`
  (`sms_products`, `sms_sessions`, `sms_attempts`; FORCE RLS; no code column). Admin: product SMS settings dialog,
  order drawer attempts (masked), 7-day stats (code rate per route, cost per code, session success rate). Buyer:
  `SmsCodePanel` on the order page. Tests: `backend/tests/test_sms_upstream.py` (fake HeroSMS; end to end, fallback +
  cooling + swap, exhausted / not started -> manual review, checkout guards, admin validation, cross-tenant), web/admin
  vitest. Setup: `docs/production.md` "SMS verification codes". Open: a second code on the same number, buyer-chosen
  services, reseller vouchers.

- **2026-11-26 15:02 UTC PRODUCTION DEPLOY of #125 (alerts + EPay deposit guard; owner: "deploy").** c4 runs `02859f7`
  (api + web verified), migration `0043_gateway_deposit` applied. Dump `/root/kesiv-backups/predeploy-20261126T150159Z/`
  (sha256 `bf757efa…`, also on c4, 54 tables); rollback images `goods24-{api,web}:rollback-91324a2` and `:rollback-7dcf5a4`.
  Smoke all pass; 8 x 502 only during the 3 s restart (15:02:50-53 UTC), no errors since. Xiaodou: the owner paid the full
  deposit (CNY 449.48 = max(50, 661 x 68 %)); before the deploy a 0.01 CNY test create (unpaid) was accepted with a QR (it
  refused creates 13:09-13:41 UTC). Entered on the gateway (audited `payment.gateway_updated`): deposit 449.48, 68 %,
  floor 50 -> due 449.48, single-payment cap 661.00 (larger payments go to snpay first). Gateway order unchanged (Xiaodou 10,
  snpay 20, fixed priority). Telegram toggles `event_direct_verify` / `event_gateway_down` / `event_large_payment` default on.
- **2026-11-26 Alerts for Stripe verification, gateway refusals and large payments; per-gateway deposit guard (`feat/payment-alerts-deposit-guard`,
  owner request, ADR-056).** Triggered by two silent incidents on 2026-11-26: Xiaodou refused creates ("merchant deposit unpaid", failover to snpay
  worked but nobody knew) and a ZovoCard direct order waited 180 s for the operator's Stripe check. (A) The ZovoCard webhook keeps
  `captcha_kind` / `captcha_state` / `captcha_expires_at`; a NEW `gpt_direct.*` event with `stage native_captcha` or `captcha_kind stripe_3ds` (not
  `solving`, not terminal) sends an URGENT Telegram (event `direct_verify`, once per vendor order + expiry per 15 min; names our order, the
  deadline in UTC and "zovocard.com/direct") and a staff SSE `attention` event; the console beeps and shows an urgent notification even when focused
  (click opens https://zovocard.com/direct, `noopener,noreferrer`). The buyer view never carried the vendor sentence (test added). (B) Telegram event
  `gateway_down`: gateway refusal (6 h per gateway), unreachable (1 h), every gateway failed (urgent, 15 min). (C) Migration `0043` adds nullable
  `deposit_minor` / `deposit_pct` / `deposit_floor_minor` to `payment_gateways`; routing skips a guarded gateway for a payment above
  `floor(deposit * 100 / pct)` (kept as a last resort when nothing else is left); event `large_payment` alerts when a settled payment exceeds the
  gateway's previous 30-day largest, with the deposit due / paid / short; admin gateway list shows the 30-day largest, due and cap and the Gateway
  settings page edits the three values. New events default ON in `notifications` settings. Tests: `test_direct_verify_alert.py`,
  `test_epay_gateway_alerts.py`, `test_gateway_deposit.py`, admin vitest. Not deployed. Owner to do: enter Xiaodou's paid deposit (+ 68 % / 50 CNY floor)
  in Settings -> Payment -> Deposit.
- **2026-11-25 EPay pay page shows only a QR code, never the upstream gateway host (`feat/epay-qr-only-pay-page`, owner request).**
  New unauthenticated `GET /api/v1/pay/epay/go/{attempt_id}` (tenant-scoped, rate limited, `no-store`, `Referrer-Policy: no-referrer`):
  302 to the attempt's stored, already vetted redirect payload only while the attempt is `ready`, unexpired, has a provider and the order /
  checkout is `pending_payment`; otherwise 302 to `/orders` with nothing leaked. `payment_view` now returns `qr_svg` of that hop URL for kind
  `redirect` (origin = the shop's own verified custom domain, else `public_base_url`) and `open_url` (the hop, or the payload for a
  `https://qr.alipay.com/` QR); `redirect_url` / `redirect_host` are gone. The page shows the QR and "Scan the QR code with Alipay to pay."; touch
  devices get one "Open Alipay to pay" button. The attempt id is only returned by the buyer's authenticated view. Owner to verify once: scan the QR
  with the Alipay app (Alipay may show its own notice for external links). Tests: `backend/tests/test_epay_qr_page.py`. Not deployed.
- **2026-11-25 EPay slow create no longer blocks the order; admin gateway test goes through the relay (`fix/epay-slow-create-recovery`).**
  Incident: snpay answered `/mapi.php` after about 9 s, our 6 s read gave up, the attempt became `unknown` and every later pay returned 503
  until the order expired. (A) Creates now get a 15 s read budget (`CREATE_READ_S`, `CREATE_TIMEOUT_S` 16 s; connect budget and queries unchanged;
  two gateways in a row stay under Caddy's 45 s). (B) `gateways.prepare`: an `unknown` attempt at least 20 s old is queried at its own gateway; a
  definite not found / unpaid answer marks it `superseded` (audit `payment.attempt_superseded_unknown`, detail provider_id + gateway_answer) and a
  fresh attempt (new `gateway_ref`) is created; superseded stays in reconcile's open set so a late payment still settles. A paid answer, a failing
  query or a younger attempt keep the 503, now with code `payment_pending_check` (buyer text en + zh-CN). (C) `test_gateway` tests the relay address
  when the host has a relay (relay-only: no direct check; otherwise either route passes) and returns `route: relay | direct`, shown in the admin test result.
  Tests: `backend/tests/test_epay_slow_create.py`. Not deployed.
- **2026-11-25 vmcardio as the second issuer of the zzshu dedicated card (`feat/vmcardio-issuer`, ADR-055, owner decision).**
  ZovoCard stays first; vmcardio opens the card only after a definite "nothing opened" (wallet low, no product / slot,
  vendor refusal before any card exists). New adapter `vmcardio` (V2 client, token cache, request id
  `zz-<job uuid hex>-open-<n>` with a persisted per-job sequence, a duplicate goes to staff and is never adopted, sweep with `refundCard` +
  `deleteCard`), `CardIssuers` ordered list (`ZZSHU_FUNDING_SUPPLIER=zovocard,vmcardio`, funding setting
  `zzshu_card_issuers` editable in the Funding panel), `vmcardio_bin_priority`, `vmcardio_reserve_slots`, webhook
  `POST /api/v1/webhooks/vmcardio` (hint only, signature verified when `APP_VMCARDIO_WEBHOOK_PUBLIC_KEY` is set;
  without it production refuses with 401, dev / test store it unverified), the issuer asked is persisted on the job
  before the call, mock vendor, migration `0042_vmcardio_adapter` (also `card_open_seq`, `card_open_issuer`). Setup: `docs/production.md`. Open: the webhook
  public key (owner is asking vmcardio support; production refuses the webhook until it is set); deployed 2026-11-25
  13:13 UTC (see the deploy entry below); the
  vendor returns no label, so after a lost answer staff find the card by label in the vendor console (security review
  of #119: no adoption by amount / time).
- **2026-11-25 zzshu points in the console and limit alerts (`feat/zzshu-points-limit-alerts`, owner request).**
  Every probe and the periodic balance refresh read the zzshu points and store `points` / `points_at` in
  `suppliers.settings`; the admin supplier list returns them and the supplier row shows "Points: N (checked ...)".
  New funding setting `zzshu_points_alert` (0 to 1000, default 3, 0 = off; 2FA write, audited like the others).
  Telegram (reconcile tick, `once` dedup): points at or below the limit (fresh reading within 2 h, once per 6 h
  while low); daily top-up cap 80 % used (once per UTC day) and a job refused with `funding_cap_reached` today
  (once per UTC day), both only with `auto_recharge` on and a cap above 0. Tests: test_card_funding_unit,
  test_procurement_breaker, test_zzshu. No migration.
- **2026-11-25 EPay cashier link on the provider's own site (`fix/epay-payurl-sibling-host`).** snpay (德云付) answers
  `mapi.php` with `payurl` on `www.snpay.cn` while the API host is `api.snpay.cn`; the create check accepted only the
  gateway host (plus Alipay / WeChat), so every snpay create ended "unknown" (test payment `gateway_unknown`). Now a
  link on the gateway's registrable domain (`*.snpay.cn`, three labels for `com.cn`-style suffixes) is accepted too;
  any other host and plain http stay refused. snpay gateway on production: created 2026-11-25, priority 20, OFF until
  its test payment is paid. snpay minimum amount 0.10 CNY.

- **2026-11-25 vmcardio (backup card issuer) and snpay (德云付, payment channel) researched (docs only).** Notes:
  [`docs/research/vmcardio/vmcardio-api.md`](research/vmcardio/vmcardio-api.md) and
  [`docs/research/snpay/snpay-epay-api.md`](research/snpay/snpay-epay-api.md), vendor pages under `vendor/`.
  Verified read-only from the dev box and c4: vmcardio V2 production token / balance / products work (no IP whitelist
  in V2; sandbox is a separate account); snpay `api.php?act=query` works (merchant active). snpay V1 is the EPay
  protocol: it can be added as one more EPay gateway in the console (Alipay) without code. vmcardio needs an adapter
  (decision pending: dedicated cards for zzshu orders first). Credentials in `/root/.secrets/{vmcardio,snpay}.env`.

- **2026-11-25 15:28 UTC PRODUCTION DEPLOY of #123 (EPay pay page shows only a QR via a first-party hop link; owner:
  "deploy #123").** Why: snpay's `/mapi.php` always returns `payurl` (`www.snpay.cn/pay/submit/<trade_no>/`; tried
  device pc / mobile / alipay / qrcode with unpaid 0.10 CNY orders), never a `qr.alipay.com` code like Xiaodou, so the
  page showed an "Open payment cashier" link. That snpay page is a hop: desktop -> its own frame of Alipay's QR, mobile /
  Alipay app -> `openapi.alipay.com` wap pay. Now the QR encodes `/api/v1/pay/epay/go/<attempt id>` on the shop's own
  origin (302 to the stored, vetted cashier link only while the attempt is ready and the order pending); touch devices
  also get an "Open Alipay to pay" button. Security review: nothing blocking. c4 runs `91324a2` (api + web verified),
  no migration. Dump `/root/kesiv-backups/predeploy-20261125T152704Z/` (sha256 `375cf303…`, also on c4, 54 tables);
  rollback images `goods24-{api,web}:rollback-7dcf5a4` and `:rollback-a6986aa`. Smoke all pass; an unknown hop id
  answers 302 `/orders` with `no-store` / `no-referrer`. Gateways: the owner tested snpay as primary (14:45 UTC, paid)
  and put Xiaodou back first at 14:47 UTC (Xiaodou 10, snpay 20, fixed priority). Open: owner scans one real snpay QR
  with the Alipay app to confirm the hop opens smoothly.

- **2026-11-25 14:21 UTC PRODUCTION DEPLOY of #121 (EPay slow create recovery, relay-aware gateway test; owner:
  "Once the build is complete, deploy it—deploy #121—with Xiaodou as the primary gateway and snpay as the secondary").**
  Cause (13:31 UTC): snpay answered `/mapi.php` after ~9 s (its log: order created 9 s after our request), our 6 s read
  gave up, the attempt went `unknown` and every later pay on that order got 503 until it expired; the admin Test button
  for Xiaodou has failed since 2026-11-23 because it connected directly (blocked) instead of through the relay, while real
  Xiaodou payments kept working. c4 runs `7dcf5a4` (api + web verified), no migration (still `0042_vmcardio_adapter`).
  Dump `/root/kesiv-backups/predeploy-20261125T142049Z/` (sha256 `e1ce16ea…`, also on c4, 54 tables); rollback images
  `goods24-{api,web}:rollback-a6986aa` and `:rollback-f6a6659`. Smoke all pass. Gateway self-tests: Xiaodou ok via
  `relay`; snpay ok `direct` (one of four runs took >5 s and reported "unexpected response": snpay latency, not a fault).
  Routing stays "Fixed priority": Xiaodou 10 (primary), snpay 20 (backup). Main CI needed one re-run: the flaky
  `test_half_price.py::test_required_endpoint_is_rate_limited` (unrelated, passed on the PR and on re-run).

- **2026-11-25 13:13 UTC PRODUCTION DEPLOY of #118 + #119 (snpay cashier link, vmcardio second issuer, ADR-055;
  owner: "I'm explicitly authorizing you to perform this operation ... Deploy to production").** c4 runs `a6986aa`
  (api + web revision verified), migration `0042_vmcardio_adapter`. Dump `/root/kesiv-backups/predeploy-20261125T131204Z/`
  (sha256 `3692c874…`, also on c4, 54 tables); rollback images `goods24-{api,web}:rollback-f6a6659` and
  `:rollback-431f5d5`. `env/procurement.env` gained `VMCARDIO_APP_ID`, `VMCARDIO_APP_SECRET`, `VMCARDIO_BASE_URL` and the
  cardholder / billing address values, `ZZSHU_FUNDING_SUPPLIER=zovocard,vmcardio` (backup
  `procurement.env.bak-20261125T131250Z`). Smoke all pass; `POST /api/v1/webhooks/vmcardio` answers 401 (no public key
  yet, as designed). Supplier `vmcardio` (production, enabled, priority 300, no sources) created by a one-off operator
  script (audit `ops.operator_script`, password prompt skipped); probe ok: token, balance 66.87 USD, 23 card products.
  snpay: ¥1.00 console test payment `T46682DB0784F9503` paid by the owner (confirmed 13:20:45 UTC by server re-query;
  two earlier re-queries timed out, snpay answers in 1-3 s), then the snpay gateway was enabled at priority 20, the
  backup behind Xiaodou (priority 10, routing mode priority).
  OpsDev (mywebtools #16, deployed earlier): Gmail SMTP (same account as the shop) and the production API token added to
  `/etc/mwtops/secrets.env` for subscription reminders; SMTP login and `GET /admin/orders` verified.
  Open: vmcardio webhook public key (owner asks support), ZovoCard wallet top-up by the owner.

- **2026-11-25 08:42 UTC PRODUCTION DEPLOY of #113 (zzshu standby provider, ADR-054; owner: "Deploying the zzshu
  provider ... Pro 20x to use the backup provider. The maximum limit per top-up transaction is $250").** c4 runs
  `431f5d5` (api + web revision verified), migration `0041_zzshu_adapter`. Dump
  `/root/kesiv-backups/predeploy-20261125T084039Z/` (sha256 `b8db2cdd…0e71f`, also on c4); rollback images
  `goods24-{api,web}:rollback-56bb559` and `:rollback-fcfa678`; `env/procurement.env` gained `ZZSHU_APP_SECRET` +
  `ZZSHU_FUNDING_SUPPLIER=zovocard` (backup `procurement.env.bak-20261125T084104Z`). Smoke all pass. card.zzshu.pro
  answers c4 directly (`GET /user` 200 in 0.27 s, 15 points), so no relay is needed. Console setup done by a one-off
  script that called the console's own route functions inside the api container (validation + audit rows unchanged;
  the password / 2FA prompts were skipped on the owner's instruction and recorded as audit `ops.operator_script`):
  supplier `zzshu` (production, priority 200, enabled, probe ok, health ok); 16 sources go / plus / pro_5x / pro_20x x
  PH / US / EG / CL, priority 200 (ZovoCard 100), USD cost = the ZovoCard source's cost (pro_5x PH keeps the exact
  91.0052: its floor equals that cost, a rounded 91.01 is refused); funding `per_topup_max_usd` 250 (daily cap stays
  300, margin 20 %). Funding wallet at setup: 122.02 USD, so zzshu Pro 20x (card 168-240 USD) stays "funds
  insufficient" until the ZovoCard wallet holds more; a Pro 20x card also uses most of the 300 USD daily cap.

- **2026-11-25 07:10 UTC PRODUCTION DEPLOY of #110, #111, #112 (owner: "if there are no issues, proceed directly").** c4
  runs `56bb559` (api + procurement revision verified, no migration). Dump `/root/kesiv-backups/predeploy-20261125T070848Z/`
  (sha256 `f37edbc5…f2fd`, also on c4); rollback images `goods24-{api,web}:rollback-fcfa678` and `:rollback-a6371e4`.
  Verified: live `GET /fx/rates` conversion in procurement (Pro 5x CL quote CLP 86,365 = USD 84.84 vs bound
  95.62), smoke all pass, no errors. **#113 (zzshu, ADR-054) is merged (`a801158`) but NOT deployed:** the deploy step that
  adds `ZZSHU_APP_SECRET` to `env/procurement.env` (enables sending card numbers to card.zzshu.pro) needs the owner's
  explicit go-ahead. After it: create supplier `zzshu` and its sources in the console (docs/production.md "zzshu standby
  provider"); `per_topup_max_usd` 200 is below a Pro 20x dedicated card (cost ~140–171 USD x 1.2).

- **2026-11-25 Long text in chat (`feat/chat-long-text-file`).** Both composers no longer truncate pasted text
  (removed `maxlength=2000`); text over 2000 characters is sent as a `.txt` file (kind `file`), 501-2000 asks (buyer
  dialog, staff confirm box); over 1 MB (UTF-8) is refused with an i18n error (`longTextTooLarge` in shared
  `longtext.ts`). Backend `MAX_FILE_BYTES` is now 1 MiB (Caddy body limit is 10 MB, unchanged). Received files keep
  the existing open / download actions.
- **2026-11-25 Direct GPT orders for Chile / Egypt / Japan stopped before ordering (`fix/direct-quote-fx`).** 48-hour
  review: both Pro 5x Chile orders (GVJ4BDSI6HIXE, GHMGCE5HDXXPO) went `needs_manual` with `quote_currency_mismatch`
  right after submit (nothing charged; the owner fulfilled them by hand). The vendor's preflight quotes in the region's
  currency (CLP / EGP / JPY) but `GET /gpt-direct/plans` bounds GPT plans in PHP only. Fix: a quote whose currency differs
  from the catalogue's is converted with the vendor's `GET /fx/rates` (`usd_per_unit`, cached 30 min, refused when older
  than 4 days or malformed -> `quote_fx_unavailable`) and held to the offer's USD bound (cost estimate x 1.1), like USD
  quotes. Live check 2026-11-25: Pro 5x CL quote ~CLP 86,365 = USD 84.8 vs bound USD 95.6. Also found: 459 ZovoCard
  webhooks rejected "bad signature" in 48 h (production holds a self-made secret; the vendor's `whsec_` secret from the
  dashboard was never configured), so the shop runs on polling only.
- **2026-11-25 ADR-053 (`feat/direct-session-upgrade-settings`; owner: "proceed with development … by default upgrading
  from Plus to Pro is charged at full price … the backend can be configured").** Funding switches
  `upgrade_pay_difference` and `cancel_renewal_before_upgrade` (both off; admin Procurement → Funding); full-price
  upgrade orders keep the upgrade quote for delivery but may buy the full plan; sessions refused only by their own
  `expires`; buyer reasons `session` / `account_flagged` with fresh-Incognito-session instructions; vendor
  `GPT_SESSION_INCOMPLETE` logged. **Production webhooks fixed 2026-11-25 06:17 UTC:** `APP_ZOVOCARD_WEBHOOK_SECRET` now
  holds the vendor's API-key and general `whsec_` signing keys (owner, from zovocard.com/developer; also in
  `~/.secrets/zovocard.env`; old api.env in `/opt/kesiv/backups/api.env.bak-20261125T061717Z`); the vendor's backlog
  replayed: 105 deliveries 200, all stored and processed.

- **2026-11-25 zzshu standby provider (`feat/zzshu-provider`, ADR-054).** card.zzshu.pro for ChatGPT direct top-ups:
  adapter + mock + tests, definite pre-charge fallback from ZovoCard, automatic cool-down (3 pre-charge failures in 60 min
  -> ZovoCard direct sources behind the others for 30 min, staff alert), a NEW dedicated card per zzshu order loaded with
  cost x (1 + `zzshu_card_margin_pct`, default 20, admin Funding panel) and swept + deleted afterwards. Migration `0041`.
  Deployed 2026-11-25 08:42 UTC (supplier + 16 sources live, see the hand-off). Next: check the real `funding_hold_status` vocabulary on the first live fallback.

- **2026-11-23 06:50 UTC PRODUCTION DEPLOY of #108 (owner: "bypass 141 by default … deploy PR #105 … take the
  necessary actions").** c4 runs `fcfa678` (revision verified, no migration). `deploy/env/api.env` gained
  `APP_ZPAY_RELAY_ONLY=true` (old file in `/opt/kesiv/backups/predeploy-20261123T064918Z/api.env.bak`). Dump
  `/root/kesiv-backups/predeploy-20261123T064918Z/` (sha256 `399503eb…afa0`, also on c4); rollback images
  `goods24-{api,web}:rollback-a6371e4` and `:rollback-1ef7d20`. Verified: three gateway status queries through the shop
  code took 1.1–1.8 s via the relay alone (paid 121.80 found as paid, the 1.05 / 661 tests as unpaid); smoke all pass;
  no errors. Still open: pin `pay.xiaodouap.cn` in the dev box's `/etc/hosts` (relay DNS 1–14 s; needs the owner's
  OK on the dev box); owner re-enables the Alipay channel and pays a new ¥1 test order.

- **2026-11-23 Xiaodou: relay only, 429 refusals, failure logging (`fix/xiaodou-relay-only`).** PR #105 deployed to
  production 06:2x UTC (`a6371e4`, no migration; dump `/root/kesiv-backups/predeploy-20261123T061731Z/`, sha256
  `20552ca2…bbc`; rollback images `goods24-{api,web}:rollback-1ef7d20` and `:rollback-8aa24a3`). Findings: the owner's
  ¥1.05 test (02:31 UTC) WAS created at Xiaodou but the shop could not read the answer, left the attempt `unknown`, and
  every further "Pay" got 503 "Temporarily unavailable" (an unknown attempt blocks a second create). Diagnostic creates
  through the relay at about 02:40 UTC got HTTP 429 `{"code":-1,"msg":"请求过于频繁，请稍后再试"}`; at 06:2x UTC a create
  sent straight from the dev box succeeded (`code 1`, `qr.alipay.com` QR + Xiaodou payurl). The dev box's DNS lookup of
  the gateway takes 1–14 s, and the relay does one per connection. Changes: `APP_ZPAY_RELAY_ONLY` (no direct attempt,
  no lookup on c4, whole connect budget for the relay); a 429 JSON refusal on CREATE is a clean `ZPayRefused` (buyer
  may pick another method, order not blocked), never on queries; failures after sending log endpoint, exception class
  and HTTP status (never the parameters). Owner disabled the Alipay channel meanwhile.

- **2026-11-22 Xiaodou payments broken: production cannot reach the gateway directly (`fix/zpay-relay-budget`).** From c4
  (141.98.198.150) TCP to `pay.xiaodouap.cn` (159.75.195.113, Tencent CLB Guangzhou) times out on 80 and 443; the dev
  box and the relay path reach it. Creating payments works through the relay (connect budget 4.5 s), but every status
  query failed: its 1.8 s budget left the relay 0.4 s per connect phase while the relay's TLS takes about 0.5 s
  ("relay path not reachable"). Fix: queries get `QUERY_CONNECT_S` 4.0 of a 6 s timeout. Notify handling re-queries the
  gateway, so paid orders could not be confirmed until this is deployed. Owner's channel: back on the OLD channel
  (2.80 %) since 2026-11-23 00:42 CST; the new merchant-direct channel (2.25 %) put the owner's Alipay under risk
  control until next month. Xiaodou's `buyerId`/`buyerPhone` (HMAC-stored, for buyer frequency / blacklists) exist only
  on their RSA2 open API for merchant orders, not on the EPay-compatible interface we use.

- **2026-11-22 whole-yuan fee rounding switched OFF in production (owner: "restore the previous settings … decimals are
  fine").** `payments.fee_round_whole` = false (audited `site.updated`): rounding the 5 % fee UP to a whole yuan made a
  ¥1 item pay a ¥1 fee and a ¥34 item ¥2. Fees are to the fen again (¥34 → 1.70, total 35.70); prices stay whole yuan
  (charm endings). The switch remains in Settings → Payments.

- **2026-11-22 16:33 UTC PRODUCTION DEPLOY of ADR-052 (#102, owner: "deploy the upgrade change").** c4 runs `1ef7d20`
  (revision verified), migration `0040_procurement_order_terms` applied (app_procurement may read `orders.terms`).
  Dump `/root/kesiv-backups/predeploy-20261122T163147Z/` (sha256 `ffa6460b…8533`, also on c4; 51 orders); rollback images
  `goods24-{api,web}:rollback-e9207be` and `:rollback-8aa24a3` (removed `:rollback-bb0a4bd`). Smoke all pass, no errors.

- **2026-11-22 ADR-052 built (#102, deployed, see above; owner: "(a) charge the difference plus the markup … continue
  the analysis … proceed with development").** Plan upgrades via `upgrade-quotes` (difference + markup, credit shown),
  free-account rule fixed, clearer refusals, chat read state (server read marker, awaiting-reply tag/filter, read
  receipts, realtime `read`). Migration `0040`. Findings: Pro 5x refusals 13:45/13:49 UTC and Plus refusals 15:14 UTC
  were `purchase_not_yet`; dashboard orders #1047748 / #1048807 are invisible to the API (404). Alipay ¥661 order
  GHVTL3PZP6JY4 (14:05 UTC): EPay returned a valid Alipay QR, 30 status checks unpaid, buyer cancelled 14:11 — the
  failure was inside Alipay / the upstream merchant (largest earlier success on that provider ¥121.80).

- **2026-11-21 16:58 UTC PRODUCTION DEPLOY of ADR-051 (#100, owner: "deploy the pricing change").** c4 runs
  `e9207be` (revision verified), no migration (`0039`). Dump `/root/kesiv-backups/predeploy-20261121T165721Z/` (sha256
  `8f7b3de9…9580`, also on c4; 48 orders); rollback images `goods24-{api,web}:rollback-8aa24a3` and `:rollback-bb0a4bd`.
  Settings applied (audited `pricing.settings_updated`): markups Pro 5x 0.079 / Pro 20x 0.0793 / Pro 50x 0.0604,
  `price_ending` 9, `payments.fee_round_whole` true (channel list shows `fee_whole: true`). Live recommendations
  checked read-only: Pro 5x 729/699/629/659/639, Pro 20x 1449/1239/1229/1019/1179, Pro 50x
  3549/3399/3059/3229/3119 (US/JP/CL/PH/EG). Prices are NOT applied yet: the owner clicks "Apply" on the 15 Pro rows
  (Go / Plus rows also show new suggestions under the 12 % default + ending 9; the owner keeps those prices).

- **2026-11-21 ADR-051 built (#100, deployed, see above; owner: Pro 5x ≈ 7.90 %, Pro 20x ≈ 7.93 %, Pro 50x ≈ 6.04 %,
  Go / Plus unchanged, endings 9 / 8, whole-yuan totals after the Alipay fee, deploy).** Per-unit `markups`,
  `price_ending`, `payments.fee_round_whole` (server + buyer previews). After deploy: settings applied in production
  (markups on the three Pro products, `price_ending` 9, fee rounding on); the owner applies the 15 Pro prices with
  "Apply" in Procurement → Pricing (an audited price edit; the API needs the owner's session).

- **2026-11-21 PRODUCTION DEPLOYS of #97 (15:57 UTC, `bb0a4bd`) and hotfix #98 (16:18 UTC, `8aa24a3`).** Owner's
  go-ahead in the same message as the request. Dumps `/root/kesiv-backups/predeploy-20261121T155706Z/` (sha256
  `5b12fe44…9739`) and `predeploy-20261121T161745Z/` (`74ec2b20…f7b3`), both also on c4; no migration (`0039`).
  Rollback images `goods24-{api,web}:rollback-bb0a4bd` and `:rollback-38975ac`. The first scheduled sweep on `bb0a4bd`
  failed safely (`DetachedInstanceError`, nothing moved); #98 fixed it and its first pass swept USD 11.62 from card
  921097 (·8575) at 16:18:30 UTC (`procurement.card_swept`). Smoke all pass after both deploys.

- **2026-11-21 funding follow-ups (#97 + #98, deployed, see above; owner: "add scheduled recovery … include pending
  orders in the inventory check … optimize … deploy").** (1) `topups.reserved_usd`: paid direct jobs still `queued`
  and never sent reserve `cost_estimate × 1.08` (USD offers) from the wallet in every sold-out check (`FundingPolicy.
  reserved`); a job's own pre-check excludes itself. (2) Scheduled leftover sweep every 30 min in the supplier loop
  (`engine.sweep_all`, same rules as the post-order sweep). (3) After a direct job the offers are re-checked at once
  (`refresh_offers` after the balance refresh), so the storefront's stock follows the money within seconds. The
  owner's refill line stays 60 → 100 USD ("$100 should be fine for Plus").

- **2026-11-21 14:3x UTC PRODUCTION DEPLOY of ADR-050 (#95; owner: "deploy it to the production environment").**
  c4 runs `38975ac` (image revision verified), no migration (still `0039`). Pre-deploy dump
  `/root/kesiv-backups/predeploy-20261121T143256Z/` (sha256 `18d14566…5b9f`, also on c4; 48 orders); rollback images
  `goods24-{api,web}:rollback-b55c293` and `:rollback-0196c60` (removed `:rollback-53588c6`). `env/api.env` gained
  `APP_BEPUSDT_ADMIN_USER/PASSWORD/ENTRY` (backup `api.env.bak-<ts>` next to it). BEpusdt wallet #4 `usdt.polygon` ->
  Agentic Wallet `0x97f6…7b4b` (added through the new client, verified by its list), shop channel `usdt_polygon` ON
  (audited). Checkout now offers Alipay, USDT (X Layer), USDT (Polygon PoS); TRC20 and Arbitrum off. Smoke all pass.
  opsdev runs mywebtools `aa2d49f` (#15: Polygon refill route, automatic OKB / POL purchase). Owner's next step: one
  real Polygon USDT test purchase confirms detection end to end.

- **2026-11-21 ADR-050 built (#95, deployed, see above; owner: "Alipay, X Layer, and Polygon … add wallet addresses
  myself … as versatile as possible … deploy").** Catalogue of 19 USDT/USDC networks (BEpusdt v1.24.3 list), admin
  Crypto wallets panel over BEpusdt's admin API, dynamic network table in Settings → Payments, shared label helper.
  Console (mywebtools #15): Polygon refill route, automatic OKB / POL purchase for network fees (1 USDT swap when
  low). Order G7MQTQK2OHKSB (`7cbb54e7`) was fulfilled by the owner at 11:01:51 UTC. TRC20 disabled in production
  12:5x UTC (audited `settings.updated`).

- **2026-11-21 12:42 UTC PRODUCTION DEPLOY of ADR-049 + the session fix (#93, #92; owner: "Please help me complete
  this and then redeploy to production").** c4 runs `b55c293` (api + procurement revision verified), migration
  `0039_card_open_sweep` applied. Pre-deploy dump `/root/kesiv-backups/predeploy-20261121T124139Z/` (sha256
  `c7b3051c…201f`, also on c4; 54 tables, 48 orders); rollback images `goods24-{api,web}:rollback-0196c60` and
  `:rollback-53588c6` (removed `:rollback-a6c3b9c`; disk 92 %, 1.8 GB free); `prod.sh smoke` all pass, no errors.
  The platform tenant's stored funding settings predate ADR-049, so the new keys use their defaults (open cards ON,
  sweep ON, wallet alert 60).
- **2026-11-21 12:44 UTC USDT receiving address switched (owner request).** BEpusdt on c4: Arbitrum One and X Layer ->
  the OKX Agentic Wallet "Account 1" `0x97f64f884cec7272515849cdac6b37b874cf7b4b` (was the OKX app wallet
  `0x5bde…0741`); TRON TRC20 unchanged `TTAWA…1N2` (the Agentic Wallet has no TRON). Zero waiting BEpusdt orders;
  container stopped, data dir backed up to `/opt/kesiv/backups/bepusdt-preagentic-20261121T124357Z/`, rows updated,
  restarted (v1.24.3 started OK). Late transfers to `0x5bde…0741` must be reconciled by hand.
- **2026-11-21 opsdev: OKX -> ZovoCard refill live (mywebtools #14, `2025a30`).** Every 10 min: ZovoCard wallet below
  `refill.low_usd` 60 -> USD₮0 on X Layer from the Agentic Wallet up to 100 (10–200 per transfer, 300 per UTC day, 2 h
  between automatic sends), recipient and token pinned in the wallet agent; hash submitted to ZovoCard
  (`/recharge/submit-tx`); unclear transfers pause automatic mode + Telegram. OKX policy: double confirmation turned OFF
  by the owner, no limits. Agent unit `RuntimeMaxSec=120`. At deploy: ZovoCard 59.49 USD, OKX USD₮0 1.15 -> no transfer
  (below the 10 USDT minimum), the owner gets a "fund the OKX wallet" Telegram note. No live transfer has run yet: the
  first one confirms the CLI send flow and that ZovoCard credits USD₮0 on X Layer automatically.

- **2026-11-21 ADR-049 built (#93, deployed 12:42 UTC, see above; owner: "issue cards on demand … recover any
  remaining balance … enable them by default … send an automatic Telegram notification … fix the Order button").**
  On-demand funding cards (`POST /cards/open` from the paid job's fresh check, BIN priority, first load = order need),
  leftover sweep after each direct order (`POST /cards/refund`, never a buyer's card / a busy card), Telegram alert when
  the ZovoCard wallet is below `wallet_alert_usd` (60), new switches in Procurement → Cards → Card funding, migration
  `0039`. Held supplier orders: the order drawer shows "Open supplier job" (deep link `?job=`) instead of "Accept
  payment". Done by hand on ZovoCard (owner's word): `count_failures=false` for gpt/claude/grok (card ·2612 got its use
  back). Findings 2026-11-21: order `7cbb54e7` (Alipay ¥121.80) failed at ChatGPT checkout (`checkout_blocked`, not
  charged); the owner topped the account up by hand at 09:02:40 UTC on card ·2612 ($15.45); a SECOND $15.45 charge on
  ·2612 at 09:57 UTC matches no shop order (owner to check which account). Every card had used its 3 light uses →
  "Out of Stock". ZovoCard wallet USD 5.59; OKX Agentic Wallet ≈ USD 2.25 (X Layer USD₮0 1.15, Polygon USDT0 0.90),
  policy: no daily limits, double confirmation ON. ZovoCard deposit address (API-verified for XLAYER/BSC/POLYGON):
  `0x41e498B2E18F027a05071B9C74dB8B54985e5dD9`; API deposits ≥ 10 USDT, `POST /recharge/submit-tx` speeds them up.

- **2026-11-21 fix: an expired buyer session is "session invalid", not an outage (`fix/session-expired-code`, NOT deployed).**
  The vendor now answers an expired session with the undocumented `400 GPT_SESSION_EXPIRED` ("not charged"). It was
  not in our list, so the pre-payment check said 503 `preflight_unavailable`, the redeem relay said "unavailable" and,
  at order time, an unknown 400 on a write is "maybe charged" (staff). One shared `dr.SESSION_REJECTED_CODES`
  (`*_SESSION_INVALID`, `*_SESSION_EXPIRED`, `SESSION_REQUIRED`) now drives the account check, the half-price check,
  `errors.TABLE` (FATAL) and redeem (`credential_invalid`).

- **2026-11-21 04:47 UTC PRODUCTION DEPLOY of the preflight fix (#91, owner: "deploy the preflight fix to production").**
  c4 runs `0196c60` (api + procurement image revision verified; `PREFLIGHT_TOKEN_MAX` 32768 live). Pre-deploy dump
  `/root/kesiv-backups/predeploy-20261121T044600Z/` (sha256 `f4b3dc2a…f958`, also on c4; 54 tables, 45 orders); no
  migration (still `0038`); rollback images `goods24-{api,web}:rollback-53588c6` and `:rollback-a6c3b9c` (removed
  `:rollback-8704a64`; disk 92 %, 1.8 GB free); `prod.sh smoke` all pass, no errors in the logs. GHCR login with
  `~/.secrets/ghcr_token` is DENIED now (token from 2026-11-06, likely the old account); the pull worked without it.

- **2026-11-20 fix: every direct order refused its account check (#91, deployed 2026-11-21, see above).**
  Owner's Go PH orders at 18:45 and 18:48 UTC: `POST /orders` 503 `preflight_unavailable`; audit
  `order.direct_preflight_refused` `vendor_reason=malformed_preflight`. Cause: ZovoCard's preflight token is now a
  compact JWE of 9,832 characters (measured on production, read-only preflight); `parse_preflight` capped it at 512,
  so every preflight was "unreadable" and every direct product failed closed. Same cap in `redeem.py` (separate
  `PREFLIGHT_TOKEN_RE` now; the redemption token keeps 512). The mock now issues a JWE-shaped ~9.8 KB token.

- **2026-11-19 21:46 UTC PRODUCTION DEPLOY of the 2FA step-up fix (#87, owner: "deploy the 2FA fix to production").**
  c4 runs `53588c6` (image revision verified). Cause (audit 21:12-21:15 UTC): the card-funding save answered a wrong / reused
  code with 401, the console signed out on 401, each new sign-in spent the next code and the owner retyped it: a loop. Now
  422 `two_factor_invalid` / `two_factor_used`, session kept. Pre-deploy dump `/root/kesiv-backups/predeploy-20261119T214445Z/`
  (sha256 `a8b36eb5…0b86`, also on c4; 54 tables, 45 orders); no migration (still `0038`); rollback images
  `goods24-{api,web}:rollback-a6c3b9c` and `:rollback-8704a64` (removed `:rollback-55ad99a`; disk 92 %, 1.8 GB free);
  `prod.sh smoke` all pass, no errors in the logs. The owner has two accounts with separate 2FA entries: admin
  `a***@kesiv.com` (shop + admin dashboard) and buyer `a***@gmail.com` (Google, shop only).

- **2026-11-19 PRODUCTION DEPLOY of ADR-048 (owner: "deploy ADR-048 to production", same message).** c4 runs `a6c3b9c`
  (image revision label verified), started 20:59 UTC. Pre-deploy dump `/root/kesiv-backups/predeploy-20261119T205836Z/goods24.dump`
  (sha256 `731ec09c…eb92`, identical on c4 in `/opt/kesiv/backups/predeploy-20261119T205836Z/` with the old `.env`; 53
  tables, 45 orders before and after). Migration `0038_card_funding` applied; `procurement_fundings` ENABLE + FORCE RLS,
  grants as designed (app_api SELECT; app_procurement SELECT/INSERT/UPDATE). Rollback images `goods24-{api,web}:rollback-8704a64`
  (and `:rollback-55ad99a`); removed `:rollback-eed9972` / `:rollback-d074ac3` (disk 92 %, 1.9 GB free). `prod.sh smoke` all
  pass; no errors in the new logs. `GET /admin/procurement/funding` answers (automatic top-ups OFF, caps 300 / 200, the six
  BINs). The 27 enabled ChatGPT sources were re-checked at 20:59:54 UTC: all sold out (top-ups off, card #921097 USD 0.30),
  as designed. **Owner next:** turn on 2FA for the admin account, then Procurement -> Cards -> Card funding -> automatic
  top-ups ON (TOTP).

- **2026-11-20: opsdev SMS follow-up live** (mywebtools #10–#13, deployed by 10:18 UTC; owner go-ahead).
  #10 relay alerts: "xray/mihomo is unknown" was one empty `systemctl is-active` answer (services were up); now
  3 readings for a real down state, 6 for unknown, `[relay ok]` on recovery. #11 quality: HeroSMS 24 h delivery
  rates per country / operator (shrunk by volume), own code and registration rates, score 0–10, sort quality /
  value (price ÷ own registration rate) / price, best pick with automatic buy and fallback, every attempt recorded
  (registration result marked by the owner), "My success rates". #12 usability: searchable service / country
  pickers (EN / zh, ISO, +dial, favourites), numbers shown grouped and copied as digits, sheets, timers, code
  alerts; one 2FA code opens a 30-minute window for SMS / email purchases and settings. #13 email codes (HeroSMS
  email activations, 0.5 USD per email, shared daily cap). Opsdev DB copy before #11:
  `/root/mwtops-ops-predeploy-20261120.db`. Not checked in a browser (needs the owner's sign-in).

- **2026-11-20: opsdev SMS tab live** (mywebtools #9, `4d4cefa`, deployed 05:15 UTC; owner request: personal SMS
  reception, HeroSMS only). One-time numbers (SMS / call / voice) and rentals (1–180 days) from live offers; resend /
  finish / cancel with refund / swap / extend / reuse; history, stats; Telegram push of new codes. Fresh TOTP per money
  action; limits one-time 2 USD, rental 10 USD, day 10 USD (UTC), owner-approved, editable in Settings → `sms`.
  Webhook `https://opsdev.kesiv.com/hook/herosms/<token>` (owner entered it in HeroSMS; token in
  `/root/.secrets/herosms.env`): unsigned upstream, so path token + source IPs `84.32.223.53`, `185.138.88.87` via
  `CF-Connecting-IP`; the body is a hint, codes are fetched from the API; poller 8 s while a number is open, else 5 min.
  Key + token added to `/etc/mwtops/secrets.env` (backup `.bak-20261120`); old code `/root/mwtops-src-rollback-20261120`.
  Checked: Cloudflare passes the POST to the origin (403 from a non-HeroSMS IP, 404 on a wrong token), first sync OK,
  balance USD 3.0076. **Owner next:** a real webhook test from HeroSMS and the first purchase (needs the console TOTP).

- **2026-11-19 CHECKPOINT (owner: Pro plan 5-hour window; resume here).** Branch `feat/card-funding`, draft PR (ADR-048).
  **Done and tested locally** (138 tests: card modes, direct, direct audit, funding API, unit): own card pick from
  `GET /cards`, card need in USD (fail closed), automatic top-ups (off by default, 2FA-gated settings
  `GET/PUT /api/v1/admin/procurement/funding`), `procurement_fundings` + migration `0038`, sold out only when no money can
  pay, no-money paid orders to staff at once, charge check `GET /api/v1/admin/procurement/jobs/{id}/charge-check` and
  `charge_checked` required on a direct hand fulfil. Production: `ADMIN_ALLOW_IPS` now has the owner's IPv6
  `2403:71c0:2000:1118::/64` (owner OK, 15:47 UTC). Live ZovoCard 2026-11-19: wallet USD 32.73 (owner), card #921097
  USD 0.30, min top-up USD 10, open fee USD 1.50 (`GET /products`).
  **Admin UI done (same branch):** `FundingPanel` on the Cards tab (switch, caps, BIN priority, TOTP dialog, top-up log), charge-check section + required tick in the direct hand-fulfil dialog, EN + zh-CN; api-contract section added.
  **Reviews done:** security-reviewer (1 Medium + 3 Low) and payment-auditor (1 High + 3 Medium + 2 Low) on 2026-11-19; fixed: top-up never resent after done, unclear top-up keeps its card/key (no second plan), documented refusal codes only, wallet/catalogue read failures retry, same-key resend skips the funding gate, tenant-wide caps, server-side charge-check marker; open by design: `sent` rows are settled by staff (no automatic recharge reconcile yet), cap-reached goes to staff without failover. 531 + 93 tests pass locally.
  **i18n-mobile review done** (no blockers; stale charge-check answers, i18n states, one TOTP submit, focus/announce, per-top-up <= daily fixed). **opsdev Cards tab deployed** (mywebtools #8, `73b5b95`, 2026-11-19): wallet, cards (balance, min top-up, BIN, note, usage), card products (open fee USD 1.50, first-load minimums), top up / refund / delete with a fresh TOTP each time, freeze / note / usage reset in the re-auth window; mywebtools #6/#7 (relay) untouched. **PR #85 merged after all CI green; production deploy waits for the owner's go-ahead** (migration `0038`; hand procedure as in the launch block; then the owner enables automatic top-ups in the admin with their TOTP).
  **Next (in order):** ~~(1) admin UI: "Card funding" panel (switch, caps, BIN priority, TOTP prompt, top-up log) on the
  cards page + charge-check section and the `charge_checked` tick in the job drawer's direct hand-fulfil (EN + zh-CN);
  (2) `docs/api-contract.md` for the 2 new endpoints~~ (done); (3) security-reviewer + payment-auditor pass (procurement money
  path); (4) CI green, merge; (5) deploy to c4 with the owner's go-ahead (migration `0038`), the owner turns automatic
  top-ups on in the admin with their TOTP (2FA must be on for their admin account); (6) opsdev card controls
  (top up / refund / freeze / delete / remark / usage reset, TOTP): pull mywebtools `main` first (it has a newer PR #6
  not from this session) and check `zucchinistockton/vps-console` (public repo, local `/root/02project/23vps_console`)
  without touching its latest features; (7) later, on request: auto-open new cards by BIN priority.

- **2026-11-19 (owner go-ahead round):** markup on the **official price only** (`markup_on_price` default 1, never below full cost; #77); **pre-orders** built (U10, #78, migration `0037`, ADR-047: manual products, window min–max days, buyer must confirm, snapshot in `orders.terms`, window drives deadline/overdue/escalation); Caddy built with Go 1.27.4 (#75). **Owner console live at https://opsdev.kesiv.com** (private repo `zucchinistockton/mywebtools`, copy of `stackoracode/mywebtools` with history; PR #1): profile `MWT_PROFILE=ops`, service `mwtops.service` (user `mwtops`, code `/opt/mywebtools/src`, venv `/opt/mywebtools/venv` on Python 3.12 in `/opt/python`, data `/var/lib/mwtops/data`, env `/etc/mwtops/app.env`, port 8092), Caddy site `/etc/caddy/sites/opsdev.kesiv.com.conf` (Cloudflare-only origin), DNS A record created 2026-11-19 with the owner's token (proxied). Owner sign-in = password + TOTP; first run needs the single-use setup token in `/var/lib/mwtops/data/ops/SETUP_TOKEN` (24 h; a new one is written while no owner exists). Modules: pricing (cheapest region, net-of-VAT web prices, live FX, whole yuan), session desk (masked, nothing stored), wallet (read-only: sudo rule `/etc/sudoers.d/mwtops-onchainos` allows exactly `onchainos wallet status|addresses|balance --all`), audit log. Deploy: `rsync` the repo to `/opt/mywebtools/src`, `uv pip install --reinstall-package mywebtools /opt/mywebtools/src` into the venv, `systemctl restart mwtops`. OKX wallet **logged in 2026-11-19 06:28 UTC** (email login, "Account 1"; EVM/X Layer address `0x97f64f884cec7272515849cdac6b37b874cf7b4b`, Solana `F8V7Wbrsv6dcvVfS58Ghpu3vA3wY6ZtZ4rqbMoJEsxZh`; no TRON support in the Agentic Wallet; spending limits were OFF at login: owner to set them on OKX). The console reads the wallet through a socket-activated read-only agent (`mwtops-wallet.socket` + `mwtops-wallet@.service`, runs as `onchainos`, answers only status/addresses/balance); the sudo rule was removed and `mwtops.service` runs with NoNewPrivileges. TRON (TRC20): the console watches the OKX **app** wallet's TRON address (TronGrid, read-only; changing it needs a TOTP code). mywebtools PRs #2–#4. **Console top-ups (mywebtools #5, 2026-11-19):** Top-up tab (ZovoCard direct with env switch and card id, card.zzshu.pro direct with a typed card or a ZovoCard card, manual record; account check via ZovoCard preflight; job list with refresh/cancel/mark; sessions never stored), Settings tab showing every key in full (owner decision; saved values override `/etc/mwtops/secrets.env`, which holds the ZovoCard prod+sandbox, ipcook and Telegram values copied from `/root/.secrets`), 2FA re-check at most every 10 min for orders and settings, polished wallet page. Verified from the console host: ZovoCard production balance call OK (spendable USD 6.27); sandbox key answers 401 (sandbox account expired 2026-11-18); zzshu key not on the server yet (owner enters it in Settings). Wallet sends are not enabled yet (OKX spending limits still OFF). **Demo runs `main` `4fb8db2`** (deployed 2026-11-19 06:05 UTC, migration `0037_preorders`, pre-deploy dump `/root/demo-backups/demo-20261119T060506Z.dump`); ChatGPT demo prices re-applied with the markup on the official price (Go EG 27, Plus PH 116, Pro 100 CL 651, Pro 200 PH 1,049, Pro 500 CL 3,228 CNY; floors = full cost incl. fees, whole yuan); pre-order showcase product "Custom AI avatar portrait (pre-order demo)" (manual, ¥39, ships 1–3 days, stock 20), buy sheet checked in headless Chrome at 375 px.

- **2026-11-19 (owner answers, plan v2):** [`docs/research/ops-console-and-upgrades-2026-11-19.md`](research/ops-console-and-upgrades-2026-11-19.md) v2: whole-number prices (demo: `round_step_minor` 100, every ChatGPT price and floor a whole yuan; code default + buyer display without `.00` in #74), pre-orders designed (U10, not built), the owner console goes into `08mywebtools` (public repo `stackoracode/mywebtools`, no push access from `zucchinistockton` yet; recommendation: make it private) at `opsdev.kesiv.com` (`tools.kesiv.com` is the separate VPS Console app, port 8091). **OKX wallet on this server:** `onchainos` 4.6.11 (OKX GitHub release, static build, SHA-256 checked) at `/usr/local/bin/onchainos`, run as system user `onchainos` (home `/var/lib/onchainos`, 700); only the CLI, no agent skills or A2A daemon. Run it as `runuser -u onchainos -- env HOME=/var/lib/onchainos onchainos ...`. Owner login (browser, OKX page) started 2026-11-19; the first poll timed out unanswered, so check `onchainos wallet status` before relying on it. Set the OKX Policy (whitelist + limits) before any send.

- **2026-11-19: plan for the owner's separate ops console and the next 24goods upgrades** (OKX wallet, zzshu second supplier, first-order manual review, upgrade plans, price reference table): [`docs/research/ops-console-and-upgrades-2026-11-19.md`](research/ops-console-and-upgrades-2026-11-19.md). Plan only; owner decisions D1–D8 in its §8. Demo prices corrected the same day (net-of-VAT web prices, below).

- **Production (c4) ran `8704a64` until 20:59 UTC 2026-11-19 (now `a6c3b9c`, see the ADR-048 deploy entry above)** (deployed 2026-11-19 07:57 UTC, owner's go-ahead in the same message; everything through #81: #36–#81 incl. pre-orders, official-price markup, account pre-check, session sharing, live progress, redemption admin). Migrations `0031`–`0037` applied (database at `0037_preorders`), FORCE RLS verified on the new tables, 45 orders before and after, `prod.sh smoke` all pass. Pre-deploy dump `/root/kesiv-backups/predeploy-20261119T075440Z/goods24.dump` (sha256 verified; also on c4 in `/opt/kesiv/backups/predeploy-20261119T075440Z/` with the old `users.acl`, `Caddyfile.prod` and `.env`). Rollback images on c4: `goods24-{api,web}:rollback-55ad99a` (restore the dump to roll the schema back), older `:rollback-d074ac3`, `:rollback-eed9972`; removed the old `arifulcrypto` images and `:rollback-24a64fb` (disk 88 %, 2.7 GB free). Changed by hand on c4: Redis `users.acl` procurement line now has `&rt:procprogress` and `+publish` (ADR-043, Redis restarted), `Caddyfile.prod` from `main` (adds `/redeem/config`), `.env` `ADMIN_ALLOW_IPS="141.98.198.150 38.175.222.75 107.173.10.79"` (owner 2026-11-19: dev/ops box added; IP-based only, no country rule; gate re-checked closed from a US proxy IP). Hand procedure as in the launch block (`--profile procurement`); `prod.sh smoke` now knows when it runs from an allowlisted box. **Production ChatGPT catalogue (2026-11-19, owner request, admin API, audited):** category `chatgpt` ("ChatGPT" / "ChatGPT 会员", sort 0) with five `upstream_direct` products (Go; Plus + Plus half price; Pro 100 (5x); Pro 200 (20x); Pro 500 (50x)), 32 plan × region variants (PH, EG, CL, JP, US; half price PH/EG) on supplier `zovocard` (production), sources `card_mode=auto_existing`. Costs: PH = ZovoCard production checkout amounts (go 300, plus 982.14, plus_half 491.07, pro_5x 5,794.64, pro_20x 8,919.66, pro_50x 29,008.93 PHP), other regions = official web price without VAT; price = ceil(cost CNY × 1.12), floor = ceil(cost CNY); production pricing settings: FX 6.680778, `target_markup` 0.12, `markup_on_price` 1, step 100, GPT service fee 0 (vendor `service_fee_usd_minor` 0). **Not purchasable yet:** every source check says `no_card_pick` (ZovoCard wallet USD 6.27; the only card #921097 has USD 0.30 and `google_chatgpt_blocked`), so every variant shows stock 0 until the owner funds the wallet and opens a ChatGPT-capable card. Old ChatGPT products (Go manual, Plus CDK, Plus manual, [iOS] Plus manual) set to draft; no open orders on them. **Admin 403 for the owner (2026-11-19):** the owner's browser reaches Cloudflare from IPv6 `2403:71c0:2000:1118::a` (xTom Japan, a VPN/proxy server), which is not in `ADMIN_ALLOW_IPS`; `2403:71c0:2000:1118::/64` added to `ADMIN_ALLOW_IPS` on the owner's explicit OK (2026-11-19 15:47 UTC; `.env.bak-20261119T154726Z` on c4; web recreated healthy). **Why the ChatGPT products show sold out (analysis 2026-11-19, no change yet):** (1) Open API direct orders are paid from a card (`card_id`), never from the wallet: wallet USD 19.01, card #921097 USD 0.30; Go needs about USD 6.7 on the card, Plus about USD 17.4 (PHP price + vendor buffer max(5 %, USD 2)). (2) The vendor's pick preview skips #921097 (`skip_reason` "not in the current card selection priority": default card rules, segment `11107407P` not in the cascade), so `pick` is null -> `no_card_pick` -> `last_check_ok` false -> stock 0, whatever the balance. (3) Latent bug: GPT plans are priced in PHP, `_plan_cost` returns `None` for non-USD plans, so our card-balance check is skipped (unknown cost counts as enough); this card product is deleted upstream after 3 declines for insufficient balance. (4) `google_chatgpt_blocked` is about ChatGPT bought through Google Play; the card's restricted merchants (GOOGLE, KIRO, CURSOR, APPLE, CLAUDE) do not include OpenAI web checkout. Proposed fix (waits for the owner's go-ahead): our own card pick from `GET /cards`, cost converted to USD with the vendor buffer and fail closed, stock = card or wallet can cover it, optional just-in-time card recharge from the wallet, opsdev card operations.
- **Demo (demo.kesiv.com) runs `main` `31d8918`** (deployed 2026-11-18 20:43 UTC; everything through #71: the redemption site rework and staged showcase redemptions; CI run 44391825849 images as `goods24-{api,web}:m2-demo`, previous as `:demo-prev`; migrations up to `0036_support_sessions`; pre-deploy dump `/root/demo-backups/demo-20261118T204235Z.dump`; browser-checked at 375 px: prefill, paste summary, progress screen, resume after a reload, done after 23 s). **Demo prices 2026-11-19 (owner, verified):** cost = the official **web** price of the plan and region **without local VAT** (PH 12 %, EG 14 %, CL 19 %, JP 10 %, US none), the method of hvoyai.com that the owner's figures come from; web prices from hvoyai.com (verified 2026-11-19): Go PH 300 / EG 220 / CL 7,990 / JP 1,400 / US 8; Plus PH 1,100 / EG 999.99 / CL 19,990 / JP 3,000 / US 20; Pro 100 ("Pro 5x") PH 6,490 / EG 5,400 / CL owner net 86,364.78 / JP 16,800 / US 100; Pro 200 ("Pro 20x") PH 9,990 / EG 9,999.99 / CL 199,990 / JP 30,000 / US 200; Pro 500 ("Pro 50x") PH 32,490 / EG 27,000 / CL 509,990 / JP 84,000 / US 500; Plus half price = half of Plus. FX open.er-api.com 2026-11-19 00:02 UTC (CNY 6.680778 per USD). Cheapest region per plan = the owner's five figures (Go EG, Plus PH, Pro 100 CL, Pro 200 PH, Pro 500 CL). Selling price = (cost + supplier service fee USD 0.30 + 2 % top-up fee + failure allowance) x 1.12 (`target_markup`), floor = that cost without the markup; applied through the audited console actions (pre-change dump `/root/demo-backups/demo-20261119T033343Z.dump`). Examples: Go EG 29.80, Plus PH 120.10, Pro 100 CL 665.80, Pro 200 PH 1,071.40, Pro 500 CL 3,294.30 CNY. The demo prices are a showcase: production takes the cost from the supplier's live quote. **Demo redemption site:** `redeemdemo.kesiv.com` (Cloudflare DNS record created 2026-11-18, proxied, same origin) and `redeem-demo.kesiv.com` both serve it (`REDEEM_HOST="redeemdemo.kesiv.com, http://redeem-demo.kesiv.com"`); the "ChatGPT Plus" code product links `https://redeem-demo.kesiv.com/`. The simulator keeps issued codes in memory: a demo redeploy forgets them (buy a new code to test). In showcase mode a simulated redemption is "processing" for about 20 s (funding, dispatch, payment submitted) before it succeeds, so the redemption page's progress screen and the resume after a reload can be seen. Demo Redis ACL: the
  `procurement` user has `&rt:procprogress +publish` (backup `/root/demo-backups/users.acl-20261117T214314Z`). Demo redemption page `redeem-demo.kesiv.com` (production page
  `redeem.kesiv.com`). Testing guide: `docs/testing-guide.md`. **The demo's supplier is the built-in simulator**
  (`sandbox-off.sh` run 2026-11-18 07:49 UTC, env backup `deploy/env.bak-20261118T074913Z`); the supplier row is
  still labelled `zovocard · Sandbox`. **Demo showcase (2026-11-18, set up through the admin API, audited):** the
  direct product is live as "ChatGPT Plus · direct top-up (demo)" with four plan × region variants (Plus and Plus
  half price × Philippines / US; 99 / 69 / 169 / 139 CNY), all sources on the simulator's funding card `1`.
  **Demo catalogue (2026-11-18, owner request):** the simulator runs with `APP_MOCKZOVO_CATALOG=full` (demo
  `deploy/env/mockzovo.env` only): every documented GPT direct plan is on sale (Go, Plus, Plus half price, Pro 5x,
  Pro 20x, Pro 50x; synthetic PHP prices) in the five regions PH / US / JP / CL / EG. The category "ChatGPT Direct
  Top-up (Demo)" holds one product per plan with one variant per region (half price on Plus only), for the owner to
  pick what goes to production. Renewal (`*_renew`) and Codex credit plans are not direct top-ups (the adapter
  refuses them) and are not listed.
  **Owner test 2026-11-18 (11:46–11:55 UTC) and fixes:** order GGDZ26YVZJAN6 went to manual review with
  `duplicate_code`: the demo simulator restarted at the 11:20 deploy and reused vendor order id 801 (already
  delivered at 10:38); the engine correctly refused a second delivery. The simulator now seeds its vendor ids from
  the clock at start-up. The owner's Chrome froze while pasting the session (Incognito worked: an extension in the
  normal profile scanning the long text); the session sheet now takes a paste out of the text box at once and shows
  a confirmation (masked account, current plan, validity, size) or a clear problem (cut off, token only, missing
  part, expired) instead of rendering the token. Regions are listed cheapest first and the cheapest region in stock
  is preselected (owner rule). A direct order in manual review now points the buyer to the progress panel (not
  "checking the payment"), and the fresh-session button is primary when the server asks for a new session.
  **Account pre-check before payment (owner decision 2026-11-18, review-v12 §24, ADR-045):** every direct
  checkout (and every session resupply) asks the supplier's preflight first; a signed-out session, an account
  that already has the plan (or another subscription), a "not yet" or a vendor block is refused with a clear
  message BEFORE any order exists, and an unanswered check refuses too (fail closed). On the demo the
  simulator takes the account's plan from the pasted session (`account.planType`; e-mail tags `+active`,
  `+blocked`, `+wait`, `+recover` for the other outcomes).
  **Owner test 2026-11-18 (afternoon), live updates:** the buyer page showed "Live updates paused" and the
  direct progress stood still: the demo log had many `429` on `/api/v1/stream` (4 streams per account; behind
  Cloudflare a closed tab is noticed late) and the progress panel did not refetch on the polling tick. Now a new
  stream replaces the account's oldest one, and the panel refetches on every polling tick and on any order
  change. Times show seconds everywhere (buyer and console). The console's order drawer shows the supplier
  progress of a direct order live (staff stream `order_progress`), the Procurement job drawer refreshes live. The
  storefront shows "Bought in the last hour" (real deliveries, masked buyer, `GET /recent-purchases`).
  **Audit issue #54 (2026-11-18):** all seven findings reproduced and fixed (review-v12 §25): backup fencing of
  procurement, verified off-site pulls, the console order read after rollback, staff release of late-paid supplier
  orders, half-price CDKs kept out of the cart, the settings link, card-list pagination.
  **Session sharing with support (owner decision 2026-11-18, review-v12 §26, ADR-046):** the session sheet asks
  (ticked by default) whether support may see the session if the top-up fails; a consented session of an order
  that goes to staff or fails is kept sealed for 72 h and shown in the console's order drawer after a written
  reason (audited). Migration `0036_support_sessions`.
  **Owner feedback 2026-11-18 (evening):** the session sheet shows a full-width button that opens
  `https://chatgpt.com/api/auth/session` in a new tab; buyer pages never mention a supplier (progress steps,
  pre-check texts and the privacy note reworded, EN and zh-CN); the order page catches a delivery that finished
  before its live stream opened (one catch-up fetch on open, and a 4 s look while an automatic order is "paid");
  the cost model takes a markup on cost (`target_markup`, 0.12 for ChatGPT on the demo); the redemption link is
  no longer on the product page: after delivery the code comes first, then "Redeem now", which opens our own
  redemption page with the code filled in through the URL fragment (never sent to a server) and copied. The
  demo simulator's orders now report the pasted account (showcase mode), which had held the owner's demo direct
  orders as `order_mismatch`.
  **Redemption site (owner request 2026-11-18):** the pasted session is taken out of the text box at once
  and summarised (masked account, current plan, validity, size; cut-off / token-only / incomplete / expired
  refused with a clear message), never rendered, like the shop's session sheet; a full-width button opens
  `https://chatgpt.com/api/auth/session` in a new tab; "Redeem now" switches to the progress screen at once
  (steps, percent, elapsed time) instead of waiting on the button; a reload in the same tab resumes the progress
  (only the redemption token and request id are kept, in `sessionStorage`, dropped at the end); no supplier
  wording; times with seconds. The vendor's reference CDK site (no licence, ADR-044) was used as a feature
  checklist only (resume after reload and a timeline were taken over as ideas, no code).
- **The ZovoCard sandbox is NOT available and cannot be used for the time being (2026-11-18).** The sandbox
  token and test account have expired (the authenticated API answers 401 since at least 04:38 UTC), the testing
  period has ended and the support-ticket deadline has passed, so no new sandbox can be requested now. **Rule
  from now on:** proceed on the vendor's documentation and on what was verified against the sandbox on 2026-11-16/17; everything still marked [I] stays unconfirmed and keeps its fail-closed handling (unknown vendor values never map to completed / failed, guessed codes go to
  staff, vendor card switching stays refused for production suppliers). Nothing below may assume a sandbox run.
  An item that needs real vendor behaviour can only be confirmed in production, with the owner's explicit
  go-ahead, as a small first order watched by staff, or by a written answer from the vendor.
- **Open work, in order** (tracking issue #33; owner accepted all suggestions; demo only):
  1. ~~#27 PR #38~~ **done**: plan × region variants + half-price check before payment, merged `401c401` after three
     fix rounds and re-audits (review-v12 §20.8), deployed to the demo, browser-checked (buyer product page at
     375 px, console Procurement → Regions in light and dark). **Before real money:** a `manual` check on a direct
     source has no account binding (vendor preflight is the gate); demo has no plan × region variants yet (create
     them with "Generate plan × region variants" on a CDK / direct product to try the buyer flow); e-mail
     verification at registration is off by default (the 24 h account-age gate is the control for `chatgpt_direct`).
  2. #29 automatic card selection / issuance (owner: yes). **Parts 1 and 2 done** and on the demo: PR #42 `9b38f1a`
     (card modes, review-v12 §21) and PR #45 `edbf0f9` (console Cards tab: pool, schedule preview, rules editor,
     failed-usage reset, decline monitor; §21.8), browser-checked against the real vendor sandbox (before it
     expired). **Before real money (no sandbox any more):** that the vendor rule `auto_switch_on_fail` cannot
     override our per-order `no_auto_card_switch=true` is documented but unexercised, so keep the vendor rule at
     `auto_switch_on_fail=false` in production; the guessed vendor codes / shapes marked [I] stay unconfirmed
     (handled fail-closed). #29 stays open only for
     automatic card issuance (waits for the vendor's answer).
  3. ~~#30~~ **done**: PR #47 `6978938` (buyer progress steps + live updates via a least-privilege relay, redemption
     page progress, staff supplier timeline; review-v12 §22, ADR-043), on the demo, browser-checked (order page at
     375 px light/dark, redemption page markup, console job detail). The vendor status / stage values marked [I]
     cannot be confirmed (no sandbox); unknown values map to safe in-progress steps, never to completed or failed.
  4. ~~#31~~ **done**: PR #49 `347c9d6` (redemption admin in the console: attempt log with masked data, code lookup,
     stats, settings with announcement and maintenance switch, vendor disable / enable for codes we sold; review-v12
     §23, ADR-044; own design, the vendor's unlicensed repo used only as a checklist), on the demo, browser-checked
     (console tab light/dark; maintenance switched on and off end to end, banner at 375 px). Vendor CDK list shape
     is [I].
  **Next (not started):** 5. #35 shop sells codes, redemption on its own platform (both modes kept; direct can be
     switched off per product), 6. #34 OKX Agentic Wallet top-ups (later).
- **Audit exception (owner-approved 2026-11-17, temporary):** `pnpm audit` ignores GHSA-fc5q-39xc-vjpf (picomatch
  ReDoS, no patched release) only; not reachable at runtime or from untrusted input. **Mandatory review
  2026-12-17** (`pnpm lint` fails after that date; extended on 2026-12-11 to 2027-01-16, see that entry).
  Assessment: `docs/security-exceptions.md`.
- **Owner decisions of 2026-11-17** (details on the issues): five ChatGPT regions (PH, EG, CL, JP, US); price
  recommendations only (#28); virtual cards never shown or sold to buyers (#32, done); ZovoCard may pick/issue cards
  automatically (#29); half-price check method admin-selectable, `chatgpt_direct` = plain read-only check, no
  fingerprinting / anti-bot workarounds (#27).
- **Owner tasks still open for production**: top up the ZovoCard wallet (6.27 USD at launch), set the production
  webhook callback, create products/sources, rotate the ZovoCard keys and `APP_OWNER_PASSWORD` (pasted in chat),
  file the security review report, encrypted backups + restore drill.
- Owner's Chrome freezing after pasting a session: our pages are fine in a clean Chrome (measured); likely an
  extension or Chrome writing help in the everyday profile; the session boxes now opt out of such tools.

**v12 released to `main` (2026-11-17, owner decision).** The owner stated on 2026-11-17 that the independent
security review (M1 exit gate, AGENTS.md §1.11) has been passed and approved merging v12 procurement to `main`,
deploying it to production and selling with real money. The review report itself is not in the repository yet:
file it under `docs/research/` or link it here.

**Demo testing guide and demo redemption host (2026-11-17).** `docs/testing-guide.md` is the hands-on guide for the
shop, the console and the ZovoCard features (CDK, virtual cards, direct subscriptions, refunds, staff actions).
`redeem.kesiv.com` serves production only; the demo's own redemption page is **`redeem-demo.kesiv.com`** (Cloudflare
DNS → the demo box's Caddy `/etc/caddy/sites/redeem-demo.kesiv.com.conf` with the wildcard origin certificate →
demo stack, `REDEEM_HOST=redeem-demo.kesiv.com`).

**Production launch of v12, 2026-11-17 (owner's go-ahead in the same message).** Production (c4) runs `55ad99a`
(`main` after the release merge #23 `d074ac3` and the redeem fix #24); migrations `0023`–`0030` applied (database at
`0030_cred_delete_backstop`); api / web / delivery / **procurement** healthy; `prod.sh smoke` all pass; data intact
(42 orders before and after); FORCE RLS on every new table. Pre-deploy dump:
`/root/kesiv-backups/predeploy-v12-20261117T040400Z` (sha256 verified, 44 tables). Rollback images on c4:
`goods24-{api,web}:rollback-eed9972` (before v12; to roll back the schema too, restore that dump) and
`:rollback-d074ac3` (v12 before #24). Set up by hand on c4 (backups `deploy/env.bak-20261117T042914Z`,
`.env.bak-*`, `/opt/kesiv/backups/users.acl-*`, `/opt/kesiv/backups/certs-*`): session keypair
`secrets/cred_{public,private}_keys.json` (kid `c20261117-e7…`, private key 0400 for the container user only),
`env/procurement.env` (DB role `app_procurement`, Redis user `procurement`, production ZovoCard keys,
`APP_PROCUREMENT_ALLOW_PRODUCTION_WRITES=true`, redeem proxy `APP_REDEEM_*` with `SUPPLIER_ENV=production`),
`env/api.env` additions (procurement URL / token, session public key, production webhook key,
`APP_PROCUREMENT_ALLOW_PRODUCTION=true`), `APP_DB_PROCUREMENT_PASSWORD` in `env/migrate.env`, `REDEEM_HOST` in
`.env`. **Compose commands on c4 now need `--profile procurement`** (otherwise the procurement process is not
started; `scripts/prod.sh deploy` does not pass it and still has the dead registry token — use the hand procedure).
Production supplier `zovocard` (env production) created and enabled through the admin API; probe green (auth, IP
allowed, card + direct permissions). **Vendor wallet balance at launch: 6.27 USD.** Production webhook endpoint
verified with a self-signed event (signed 200, forged 401).
**`redeem.kesiv.com` moved to production:** new Cloudflare Origin CA certificate for `shop` + `redeem`
(id `15699080…`, valid to 2041; key and old files in `~/.secrets/prod-certs/`, old set in `old-*`), per-hostname
authenticated origin pull enabled for `redeem.kesiv.com`, origin rule port 8088, DNS A → 141.98.198.150. The page
and the proxy answer against the production vendor (an unknown code gets `code_unavailable`). The demo is back on
`redeem.localhost`; the dev box's `/etc/caddy/sites/redeem.kesiv.com.conf` was removed (backup in
`/root/demo-backups/`).
**Owner to do before selling supplier products:** top up the ZovoCard wallet; set the production webhook callback
to `https://shop.kesiv.com/api/v1/webhooks/zovocard` in the vendor console (signing key = `ZOVOCARD_WEBHOOK_SECRET`);
create the products and their sources (plan / card product, price, cost estimate, our funding card for direct
products) in the console; rotate the ZovoCard production API key and webhook key and `APP_OWNER_PASSWORD` (all
were pasted in chat); file the security review report. Still open: encrypted backups and a restore drill (#28);
c4 disk at 88 %.

**Production deploys 2026-11-16 (owner's explicit go-ahead, by hand).** (1) `24a64fb`: dark mode #6 + Telegram
language #7, no migration. (2) `eed9972`: optional two-factor login #10, migration `0022a_user_totp` (additive;
FORCE RLS verified on c4). `prod.sh smoke` all pass after each; api / web / delivery report `eed9972`.
Rollback images on c4: `goods24-{api,web}:rollback-24a64fb` (before #10; drop table `user_totp` is not needed
to run it) and `:rollback-d881dfa`. Before (2), two-factor login was walked through in a real browser on the
demo (set up, sign in with a code, turn off). Hand procedure, still valid (`scripts/prod.sh deploy` has a dead
registry token): tag rollback images from the running `:main`, `compose pull api web`, `run --rm migrate`,
`up -d --wait`, `scripts/prod.sh smoke`. c4 root disk is at 87 %: old rollback images can be pruned.
**Backups: the nightly off-host copy had been failing since 2026-11-08** (the dev-box cron ran
`scripts/prod.sh backup`, which refuses until #28 is done; c4 itself kept making its 03:30 set). Fixed:
`scripts/pull-prod-backups.sh` (read-only on c4, checksum-verified, keeps 14 sets) is what the cron runs now;
the 2026-11-16 03:30 set is in `/root/kesiv-backups/nightly-20261116T033001Z` (`pg_restore --list`: 43 tables).
Backups are still unencrypted and there has been no restore drill (#28, owner).

**Optional two-factor login (2026-11-16, PR `feat/totp-2fa`, ADR-039, migration `0022a_user_totp`).** Buyers
and staff can turn on an authenticator app (TOTP). Login for an enrolled account is password → pending token
→ code (`POST /auth/login/2fa`); ten single-use recovery codes; admins can reset another user's second
factor (Users page). Buyer app: second step on the login page (also after Google sign-in), My account →
Settings → Two-factor login. Console: second step on the login page, user menu → Two-factor login. Tests:
`tests/test_twofactor.py`, `tests/test_totp_core.py`. Not built: "require 2FA for staff". Security-reviewer (2026-11-16): pass with notes, no bypass of the second factor; its High finding (race in
the wrong-code limiter) and the Medium ones (password reset keeps a squatter's enrolment; admin could reset
another admin) are fixed, the rest are recorded as accepted risks in ADR-039. **Needs a human review before
merge (auth path, AGENTS.md §5.3); the UI was typechecked by CI only and never seen in a browser.** When v12 reaches `main`, `0023_procurement` must revise `0022a_user_totp`.
**Hand-off 2026-11-16 (this block supersedes the ones below).**

- **v12 M2 is merged into `feat/v12-procurement`** (PR #2, squash `bfbd21c`, CI green incl. E2E on the same
  tree). Work on v12 continues on `feat/v12-procurement` (branch from it; this worktree,
  `.claude/worktrees/agent-af3aa371765135692`, now has it checked out). `feat/v12-procurement` contains `main`
  up to `faaa5bf`; it is **not** in `main` yet (waits for M3 and the M1 exit gate, AGENTS.md §1.11).
- **Audit trail.** Re-audit findings N1–N8 and the `request_hash` rule fixed (`eca5b8b`..`1887c6c`). A second
  payment-auditor pass closed all of them except the write-side half of N3, which it failed (**F1, High**:
  "plan not offered after an ambiguous write" could clear `maybe_sent` after the supplier had issued a code,
  then buy again elsewhere). That half was removed (`560896f`): the fresh-catalog pre-check stays, an
  ambiguous write keeps the same-key reconcile and never fails over. F1's fix was not re-audited (it deletes
  the path, as the auditor proposed). Auditor notes left open (Low, M3): no separate alert when the supplier
  refuses the void of a refunded order's code (`_apply_void` puts the job back to `fulfilled`); pre-check
  retries use the submit retry budget; the catalog pre-check and the submit share one 120 s lease.
- **Demo (`demo.kesiv.com`) runs the merged M2 build** (CI images of run 43789343563 loaded as
  `goods24-{api,web}:m2-demo`; previous ones kept as `:demo-prev`; migration `0027`; checkout
  `/opt/24goods-demo` on branch `demo-m2` = `origin/feat/v12-procurement`). New there: the **procurement
  process and the `mockzovo` simulator run** (`env/procurement.env`, `env/mockzovo.env`, Redis ACL user
  `procurement`, `APP_PROCUREMENT_URL/TOKEN` in `api.env`); the API verifies webhooks with **both** sandbox
  keys (key-level first, then general). Backups: `/root/demo-backups/demo-20261116T*.dump`,
  `deploy/env.bak-20261116T*`. Checked in a browser on the demo: buyer home, product, login and order lookup
  in dark and light, console Procurement and Suppliers pages in dark — all render correctly. Not exercised by
  hand: an `upstream_cdk` purchase on the demo (the E2E smoke covers it in CI).
- **Production (c4) runs `eed9972`** (2026-11-16, by hand with the owner's go-ahead: dark mode #6, Telegram
  language #7, two-factor login #10 with migration `0022a_user_totp`; `prod.sh smoke` all pass). Rollback
  images on c4: `goods24-{api,web}:rollback-24a64fb`, `:rollback-d881dfa`. Details and the hand procedure are in
  the top block of `docs/progress.md` on `main`. Nightly off-host backup pull fixed there too
  (`scripts/pull-prod-backups.sh`).
- **Redemption site (spec §8, §8.1): merged** (PR #13, `196ace4`). Public `/redeem/*` proxy on its own listener
  in the procurement process (`app/procurement/redeem.py`, off unless `APP_REDEEM_ENABLED=1`), `redeem` compose
  network, Caddy site for `REDEEM_HOST`, static bilingual page in `deploy/redeem/` (no framework, strict CSP, no
  storage), mock vendor endpoints, `tests/test_redeem.py` (60), E2E scenario `v12_redeem`. Security-reviewer:
  pass with notes; fixed: result is POST only, body deadline, explicit `APP_REDEEM_SUPPLIER_ENV` in prod, poll
  back-off, the page forgets input on leave. Accepted / open: the shared per-step budget (vendor limits per
  egress IP) can be exhausted from a few addresses — add a Cloudflare rate-limit rule on `/redeem/*` when the
  host goes live; no CAPTCHA on preview; the vendor's real preflight / result field names are unverified
  (shapers in `redeem.py` may need adjusting on the first real redemption); `/recover-subscription` is not
  proxied. **To go live it needs a DNS name** (`redeem.<domain>` in Cloudflare → the origin) and
  `REDEEM_HOST` + the `APP_REDEEM_*` lines (see `deploy/bootstrap.sh`).
- **`https://redeem.kesiv.com` is live (2026-11-16) on the DEMO stack against the vendor SANDBOX**, not
  production: real customer codes cannot be redeemed there until v12 is in production. Setup: Cloudflare DNS
  `redeem.kesiv.com` → this box (proxied, zone mode Full strict); TLS ends at the box's own Caddy
  (`/etc/caddy/sites/redeem.kesiv.com.conf`, Cloudflare Origin CA wildcard certificate, Cloudflare-only),
  which forwards to the demo stack on `127.0.0.1:18888`; demo `deploy/.env` `REDEEM_HOST=redeem.kesiv.com`.
  A "flexible" (plain HTTP to origin) rule was NOT used: the page carries account credentials. The demo's
  procurement process now talks to the **real ZovoCard sandbox** (`env/procurement.env`; backup
  `env.bak-20261116T10*`) instead of the simulator: **put the simulator lines back after the sandbox expires
  on 2026-11-18 10:57** (`ZOVOCARD_SANDBOX_APP_ID=mock`, `_APP_SECRET=sk_mock_ok`,
  `_BASE_URL=http://mockzovo:8005/openapi/v1`). Because every request reaches the demo's Caddy from the box's
  Caddy, per-IP limits there collapse into one bucket (stricter, acceptable for a demo).
  **Verified against the real sandbox through that host with a real session text:** preview, preflight
  (`preflight_token`, `payment_country`, `payment_currency`, `subscription_recovery_required`), redeem
  (`status: succeeded`), result 404 (as documented for the sandbox); no credential in any log. Two defects
  found and fixed that way: a real session text is ~37 KB and was refused with 413 (#16: session 64 KiB, body
  96 KiB, Caddy 128 KB); the order id is `data.order.id` and was dropped (this PR). Still unverified: the
  result shape (the sandbox never has one) and a non-mock redemption.
- **Demo** runs the v12 branch incl. two-factor login and the redemption site (CI images loaded by hand).
  `user_totp` was created by hand there (it was already past 0022a). The mock supplier row is enabled.
- **M3 part 1 (`upstream_vcc`, virtual cards per order): merged** (PR #15, `985a589`, migration `0028`, spec §17).
  Adapter (open → optional top-up → read card), engine with every M2 rule, the card sealed as one secret
  `pan----MM/YY----cvv` through the existing vault path, 3DS one-time codes to the card owner (Redis TTL + SSE,
  never stored; `GET /orders/{ref}/card-otp`), ledger links by card id, console (card mode, source form, masked
  card in jobs, admin-only card paste) and buyer UI (code panel on the order page), en + zh-CN.
  Payment-auditor: first pass failed it (refund of a delivered card left it live; a replayed open could make
  a second card); F1–F11 fixed; re-audit pass with notes; the four notes fixed (not audited again).
  Security-reviewer: pass with notes; fixed: the card fingerprint no longer derives from the card data
  (`lookup_fp` NULL), card paste is admin-only, the leak test sweeps every table.
  **Verified against the real ZovoCard sandbox on the demo (2026-11-16):** a card order was bought (10 USD,
  product `USMAB01`), sealed, delivered and revealed (16 / 5 / 3 characters, mask equal to the console's);
  after an after-sales refund the job went to `voided` and the supplier reports the card `DELETED` with
  balance 0. Not verified: the recharge-pending 400, a real `card_3ds_otp` event, real fees (the sandbox
  charges none), the buyer and console screens in a browser (typechecked by CI only).
- **M3 part 2 (`upstream_direct`, the supplier subscribes the buyer's own account): merged** (PR #18 `c64a052`,
  then #19 and #20 from the sandbox test; migrations `0029`, `0030`; spec §18). The buyer's account session is
  sealed at checkout with a SEPARATE procurement keypair (`credvault.py` seals in the API; `credopen.py` opens,
  procurement only; table `procurement_credentials`, FORCE RLS, `app_api` cannot read the blob), opened only for
  the supplier call, deleted when the order ends (engine sweep at the start of every pass, 5 h cap) with a
  database backstop (`app_api` may delete rows older than 6 h; checkout pauses with 503 `direct_unavailable` if
  that ever fires). Preflight account-state checks, quote bound, funding-card checks (ours, ACTIVE, uses left, one
  order in flight per card, never a card sold to a buyer), async order with polling, slow poll of held orders,
  ledger by kind, console (mode, source form, job view, admin-only hand fulfil, refund acknowledgement) and buyer
  UI (account-session sheet at purchase, order status, re-supply). Payment-auditor: first pass failed it (H1
  funding card could be a buyer's card; H2 failover after a possible send); fixed with M1–M8; re-audit pass with
  notes; N1–N6 fixed (not audited again). Security-reviewer: pass with notes, all fixed.
  **Verified end to end on the demo against the real ZovoCard sandbox (2026-11-16/17):** funding card opened in
  the sandbox (`PP5259RC`, id 257662, 50 USD), direct product `gpt/plus` sold on the demo with the owner's test
  session → supplier order 50675 completed → order `delivered`, buyer sees `s***@…` + `gpt/plus`, delivery text
  `gpt/plus----<masked account>----<supplier order>`, cost 20 USD recorded, stored session deleted, no credential
  in any log. Two sandbox quirks found and handled for the host `sandbox.zovocard.com` ONLY (production
  unchanged): orders must be sent WITHOUT the preflight token (#19), and the sandbox reports different synthetic
  accounts in preflight and order (#20). One extra sandbox order (50674) was placed directly by the orchestrator
  while diagnosing; sandbox money only. Not verified: a real quote (the sandbox returns `quotes: null`),
  idempotency-key retention, production behaviour, the new screens in a browser.
- **Demo setup added for M3 part 2:** `deploy/secrets/cred_{public,private}_keys.json` generated on the demo
  (kid `c20261116-72…`), `APP_CRED_*` lines in `api.env` / `procurement.env` (backups `env.bak-20261116T2*`).
  The sandbox test product is set to draft.
- **Browser check (2026-11-17, headless Chrome, 390 px, light + dark):** buyer direct product → buy sheet ("one per
  order") → "Connect your account" sheet → delivered direct order with the account panel; console direct job
  detail. Fixed from it (#22): step numbers in the account sheet, no "Your codes / Reveal codes" box on a direct
  order. The console CSP error seen there is Cloudflare's injected bot-detection script being blocked (also on
  production; harmless). Both sandbox test products on the demo are set to draft.
- **Production deploy of `main` (`7951c4c` = #14 two-factor hint fix + docs) was refused by the session
  permission system on 2026-11-17**; production stays on `eed9972`. Today's backup is pulled
  (`/root/kesiv-backups/nightly-20261117T033001Z`). Hand procedure unchanged (tag `rollback-eed9972` first).
- **Next, in order:** (1) **after 2026-11-18 10:57** run `/opt/24goods-demo/deploy/sandbox-off.sh` on the demo host
  (puts procurement back on the simulator, backs up `env/`; not in git); (2) look at the M3 screens (cards, direct) in a browser; (3) v12 to `main` and
  production wait for the M1 exit gate (independent security review, AGENTS.md §1.11) — production will also
  need the credential keypair (§18.5) and the procurement process; (4) sandbox webhook: still no vendor delivery
  observed since 01:39 UTC on 2026-11-16.
- **Re-audit verdict (2026-11-15, head `2895860`): pass with notes — no Critical/High, no path to a double
  purchase or double delivery.** Original findings: H1, M1, M2, M4, M5, L1, L2, L4, L7 closed; H2, M3, L5
  partly; L3 and L6 deferred (`TODO(v12-M3)`). New findings and the decided fixes (paths under
  `backend/app/`):
  - **N1 (Medium)** the recovery of a closed job (`maybe_sent`, no `upstream_ref`) replays the key and can buy
    for a refunded order, and skips the kill switches (`procurement/engine.py` `_offer_any`,
    `_lease_detached`). Decision (orchestrator; **the owner may overrule**): the replay stays, because it is
    the only way to learn whether a code exists, and the cost is bounded at one issue fee per job. It must
    wait while the supplier is disabled or its `hard` breaker is open, then end in `needs_manual` with
    `recover_blocked` (maybe charged). Document in §16.
  - **N2 (Medium)** the recovery of a hand-fulfilled job can disable the code the buyer received
    (`modules/admin/procurement_jobs.py` `_schedule_recovery`, `engine.py` dvoid). Fix: record `upstream_ref`
    and write a critical audit row (`procurement.recovered_after_manual_fulfil`); never disable. Disabling
    stays an explicit staff `void`. Jobs closed by refund / fail keep the disable.
  - **N3 (Medium)** the pre-check uses the 60 s plan cache, so a just-paused plan still ends as maybe-sent
    after ~27 min (`suppliers/zovocard/supplier.py`). Fix: fresh catalog in the pre-check; after an ambiguous
    `request_failed` on a write, one fresh availability check — plan definitely not offered => `_unsent`,
    `last_check_ok=false`, fail over.
  - **N4 (Medium)** `last_balance_at` is stamped before `evaluate()`, whose errors are swallowed
    (`procurement/service.py`). Fix: stamp only after a successful evaluation (or gate on `last_eval_at`).
  - **N5 (Low)** a refund leaves `fulfilled` but undelivered units valid at the supplier. Fix: move them to
    `void_pending` (disable + void the `card_stock` row) with audit rows; delivered units untouched.
  - **N6 (Low)** the recovery's FATAL path clears `maybe_sent` on `IDEMPOTENCY_CONFLICT`; mirror the main path.
  - **N7 (Low)** a passed pre-check resets `attempts`, so a RETRYABLE submit retries forever. Do not reset.
  - **N8 (Low)** a queued, never-sent job parked behind a balance breaker never moves to a healthy source.
    Fix: fail over when another usable source exists; the job-stuck alert also fires for a long park.
  - **M5 caveat** a `maybe_sent` job with `request_hash` NULL is treated like a mismatch (`needs_manual`,
    maybe charged); a never-sent job gets its hash at first lease.
  - **N9–N11: no code change** (fail-closed `unknown_cost`, the 0027 trigger trusting `app_api`-writable job
    columns, the conservative `first_sent_at` backfill). Optional one-liner: put `unknown_cost` and the
    offending count into the breaker reason text.
  - Tests the auditor asked for: stale-cache paused plan (N3); recovery vs disabled supplier and `hard`
    breaker (N1); hand-fulfil where the recovered code is the pasted one (N2); failed evaluation after a good
    balance read (N4); unbounded RETRYABLE (N7); parked job with a healthy alternative (N8); refund with a
    fulfilled-undelivered unit (N5); recovery `IDEMPOTENCY_CONFLICT` (N6). The fresh pre-check adds one
    `GET /gpt-direct/plans` per first send: check the mock's rate limit and the e2e scenario plans.
- **Done in the 2026-11-15 session.** Audit fixes for H1, H2, M1–M5, L1, L2, L4, L5, L7 (`38754af`..
  `6469097`, migration 0027, 40 tests); admin page handles the new codes (`5531880`); `main` merged into the
  branch and procurement alerts moved to the Telegram message catalog (`2895860`). Behaviour change: a source
  cannot be switched on without a cost estimate unless the supplier reports its own USD price. On `main`:
  dark mode (#6, `3ce457e`) and the Telegram language switch (#7, `faaa5bf`), CI green, images published,
  **deployed nowhere**; dark mode has never been seen in a browser.
- **Sandbox webhook: one vendor delivery seen, none since.** 2026-11-16 01:39:10–16 UTC the demo API logged
  three `POST /api/v1/webhooks/zovocard` (one event, retries after 2 s and 4 s), all 401 "bad signature". At
  that time the demo knew only the API-key-level key; the owner has since confirmed that the keys in
  `~/.secrets/zovocard.env` match the console, so that event was almost certainly signed with the
  general-callback key. The demo now verifies with BOTH keys (self-signed events with either -> 200, forged ->
  401). The event arrived 40 s before this session's sandbox calls, so the API calls did not trigger it; three
  scripted passes (issue / disable / enable / disable; CDK ids 275–277) produced no delivery, and a packet
  capture until 06:00 UTC saw only our own test posts (capture stopped, file deleted). Conclusion so far: the
  sandbox does not send CDK events for API-driven changes; something done in the console does. Next: ask the
  owner to repeat a console action (save the webhook settings, redeem a CDK on the vendor's page) and watch
  `supplier_events` on the demo. Unverified against the real vendor until then; the engine's polling /
  reconcile path does not depend on webhooks. Rotate the signing keys (pasted in chat) before go-live.
- **TOTP 2FA (spec §13): built, PR #10 open against `main`, CI green (backend, frontend, E2E).** Branch
  `feat/totp-2fa` (worktree `.claude/worktrees/totp`). Backend, buyer UI (login second step, Settings →
  Two-factor login), console UI (login second step, user menu, Users → Reset 2FA), en + zh-CN, API contract,
  ADR-039, migration `0022a_user_totp` (**when v12 reaches `main`, `0023_procurement` must revise it**).
  Security-reviewer: pass with notes; its High (limiter race) and Medium findings are fixed, the rest are
  accepted risks in ADR-039. **Open before merge: a human review (auth path, AGENTS.md §5.3) and a look at
  the UI in a browser** (the demo runs the v12 build, which does not contain this branch). Not built:
  "require 2FA for staff".
- **Deployed:** production (c4) `d881dfa`; demo = local image `goods24-api:m2-demo` (`15d7f22`, an M2 build
  from before the audit fixes; no migration 0027). Unchanged: do not use `scripts/prod.sh deploy` until its
  registry login is fixed.
- Housekeeping: `docs/research/zovocard/` is untracked in the main checkout (vendor docs; decide whether it
  belongs in git); stale local branches `worktree-agent-*`, `fix/pay-ux`, `docs/deploy-*` can be deleted.

**Hand-off 2026-11-15 (superseded by the block above; kept for the M2 build notes and the original
audit findings).**

- **START HERE.** Branch `feat/v12-procurement-m2` (worktree `.claude/worktrees/agent-af3aa371765135692`,
  draft PR #2). Order:
  1. Check CI on the branch head (`gh run list --branch feat/v12-procurement-m2`). The run on `1430b47` had
     frontend + E2E green and the backend suite still running; the head after it adds the security fixes
     (`7eef58c`) and this note, so read the newest run. Fix what fails.
  2. Payment-auditor findings: **fixed 2026-11-15** (commits `38754af`..`6469097`, migration 0027, 40 tests in
     `tests/test_procurement_audit.py`; rules in spec §16; L3 and L6 left as `TODO(v12-M3)`). **Re-run the
     payment-auditor on the fixes** and close what it still finds before merging.
  3. Merge `main` into `feat/v12-procurement` (it is behind), take PR #2 out of draft and **squash-merge** it
     into `feat/v12-procurement` (this removes the WIP commit `68ca6df`).
  4. Redemption site (spec §8) as its own PR, after M2 is merged (owner decision).
  5. Own PRs: dark mode, Telegram notification language switch, optional TOTP 2FA (spec §13).
  Owner standing instructions (2026-11-15): merge green PRs to `main` without asking; deploy to demo and
  production once tested (tag rollback images first); English only.
- **M2 state: everything in spec §10 except the redemption site is built.** Backend (implementer, 8 commits
  `1543fcf`..`1d4a037`): admin password for production suppliers; cost ledger (`procurement/ledger.py`, one
  unique insert for webhook + `balance-logs` backfill, migration 0025); balance breaker
  (`procurement/breaker.py`, kinds `hard` / `balance`, auto-recovery, staff alert); admin API under
  `/api/v1/admin/procurement` (`/sources`, `/jobs` with requery / retry / switch / fulfil / void / fail,
  `/cost` summary / margin / unreconciled / CSV; migration 0026 grants); `POST /admin/suppliers/{id}/reset-breaker`;
  procurement + `mockzovo` in `scripts/dev.sh`, compose demo profile, `bootstrap.sh`, and
  `e2e/smoke.py::v12_procurement` (timeout-after-send, 409, 202, 503 failover, duplicate webhook, forged
  signature). Orchestrator: several webhook signing keys per environment (comma-separated), admin console
  page `ProcurementPage.vue` (jobs / sources / costs) + `api-procurement.ts`, Suppliers page password field and
  breaker reset, product dialog offers `upstream_cdk`, buyer app shows `upstream_cdk` as instant
  (`isInstantMode`), en + zh-CN strings. Not done: `docs/dev-setup.md` for the two new dev processes;
  ADR-038 update for M2; the admin UI was typechecked by CI only and not looked at in a browser.
- **Payment-auditor on M2 (2026-11-15): FAIL for real-money use; no double purchase or double delivery
  found under normal operation.** Open findings (paths under `backend/app/`):
  - **H1** a reconcile/verify call can buy after the order left `paid`, and `_fulfil` ignores order status
    (`procurement/engine.py` `_lease` order check only in the submit branches, `_fulfil`;
    `aftersales/service.py` `refund_order` never touches jobs). Refund during a reconcile => supplier paid,
    buyer refunded, code sealed to a refunded order. Fix: order check for every executing mode; `_fulfil`
    refuses a non-paid order, stores `upstream_ref`, goes `void_pending`; refund moves open jobs to
    failed / void.
  - **H2** a paused plan (HTTP 400 `request_failed`) opens the HARD breaker for the whole supplier and the
    job replays ~27 min, then is stuck as maybe-charged (`suppliers/zovocard/errors.py`, `engine.py`
    `_open_breaker`, `candidates`, `_lease`). Fix: `availability()` before the first submit; no
    supplier-wide breaker from an ambiguous `request_failed` (per-offer stop, `last_check_ok=false`).
  - **M1** staff `fulfil` / `fail` while the supplier call is in flight orphans a charged code
    (`modules/admin/procurement_jobs.py`; the engine then drops its OK result, `upstream_ref` never stored).
    Fix: refuse while the lease is live, or reconcile once to record the ref and void.
  - **M2** a stale `procure.failed` strands an order in `manual_review` with every job fulfilled
    (`delivery/worker.py` `handle_procure_failed` / `handle_procured`). Fix: ignore the event when no job is
    unresolved; deliver an order held for `procurement_failed` once all units are bound.
  - **M3** the balance breaker fails open (unknown reserve counts 0; `min_spendable` default 0; no
    evaluation when the balance read fails) and its recovery does not resume jobs that were failed over
    (`procurement/breaker.py`, `engine.py`). Fix: fail closed (cost estimate or known plan cost required to
    enable an offer; unknown cost opens the breaker; stale balance => no lease); back off queued jobs on a
    balance breaker instead of failing them over.
  - **M4** `maybe_charged` is a heuristic over `error_code`, so "switch" can reach a second supplier after
    the first may have charged (retry/requery clear the code; `offer_missing` not listed). Fix: persist a
    `maybe_sent` flag in the `_lease` commit and base switch / failover on it.
  - **M5** reconcile/verify do not compare `request_hash` (an edited offer replays another body under the
    same key) and there is no maximum age for a same-key replay. Fix: enforce the hash in every mode; add
    and document a replay age limit.
  - **Low:** L1 store `upstream_ref` before any early exit in `_fulfil` (and cap that loop); L2 void does
    not void the `card_stock` row, touch the order or allow a replacement job, and voids a maybe-charged
    job without a supplier call; L3 late-payment upstream orders in `manual_review` cannot be released;
    L4 lock order job->order->siblings (admin) vs job->siblings (engine) can deadlock; L5 ledger backfill
    stops at the first page without new rows, naive timestamps assumed UTC, `ref_id` = CDK id unverified,
    silent CSV / summary truncation, margin includes refunded orders; L6 `handle_event` pulls
    `next_poll_at` forward on a leased job (matters for M3); L7 409 `IDEMPOTENCY_CONFLICT` should be FATAL
    + maybe charged, not "still running".
  - **Test gaps:** refund or hold during a reconcile; paused plan vs breaker; staff action racing an
    in-flight call; stale `procure.failed`.
- **CI findings fixed on the way:** `ruff format` on 0025; the `procurement` Redis ACL user lacked `INCRBY`
  (the rate limiter in the probe route answered 503 in the E2E stack; `deploy/bootstrap.sh`). **An already
  bootstrapped stack (demo, later production) needs the Redis ACL line updated by hand.**
- **Security-reviewer on M2: pass with notes, no critical/high.** Fixed in `7eef58c`: password also required
  to switch an existing production supplier on (M1 of the report); `code_prefix` no longer stored from CDK
  events; production and sandbox webhook keys must differ (settings validator, >= 32 chars in prod); CSV
  currency cell guarded; mock scenario plans only in demo mode. Left as notes: manual fulfil answers 409
  `duplicate_code` (a slow existence oracle for staff, rate limited); engine/ledger queries rely on the RLS
  pin without an explicit `tenant_id` filter (defence in depth); any staff role may fulfil manually (as
  specified).
- **Sandbox (expires 2026-11-18 10:57): second pass recorded in spec §12 / §14.3.** Settled: the CDK list
  exposes no idempotency key. Not measurable there: redemption cost (mock redemption), recharge-pending 400,
  `card_3ds_otp`. **No vendor-sent webhook has reached the demo yet.** Owner saved a key-level subscription;
  its signing key is in `~/.secrets/zovocard.env` (`ZOVOCARD_SANDBOX_KEY_WEBHOOK_SECRET`) and is what the demo
  API now verifies with (`/opt/24goods-demo/deploy/env/api.env`, backup `api.env.bak-20261115b`). Open
  questions to the owner: the key-level callback URL was pasted as `demo.kestv.com` (must be
  `demo.kesiv.com`); which of the two general-callback keys is the sandbox one. When answered, re-run the four
  sandbox calls (issue, disable, enable, disable) and watch `supplier_events` on the demo. The demo still
  runs the M2 image of `d043908` (single key per environment, no procurement process).
- **Production (c4) runs `d881dfa`** (PR #3 email redesign + #88), deployed 2026-11-15 by hand; rollback images
  `goods24-{api,web}:rollback-222b03b` on c4; details in the block on `main` (#5). Do not use
  `scripts/prod.sh deploy` until its registry login is fixed (dead token, and its logout removes c4's working
  login). Production webhook callback: leave blank until v12 is deployed there. To rotate before go-live: the
  ZovoCard production API key and signing key (pasted in chat), `APP_OWNER_PASSWORD` on c4 (printed once in a
  session log).
- **CI triggers work again** on the new repository (`push` and `pull_request` start runs).

**Hand-off 2026-11-15 (session ended early on quota; read this block first).**

- **START HERE (next session).** Work on `feat/v12-procurement-m2` (worktree
  `.claude/worktrees/agent-af3aa371765135692`, draft PR #2, CI green at `d043908`). Order: (1) finish M2 per
  spec §10 — check each item against the code first: admin-password confirmation for production suppliers,
  procurement + `mock_zovocard` in `scripts/dev.sh` and the e2e smoke, manual fulfil/void/switch, cost report,
  redemption site; (2) while the sandbox lives (until 2026-11-18 10:57) settle the [I] items of §14.3 and get
  one vendor-sent webhook (redeem a sandbox CDK); (3) security-reviewer + payment-auditor on M2, squash the
  WIP commit, merge into `feat/v12-procurement`; (4) security-reviewer on PR #3 (email redesign), merge;
  (5) own PRs: dark mode, Telegram language switch, TOTP 2FA. Local test loop without the full dev stack:
  `docker start kesiv-dev-pg kesiv-dev-redis`, then pytest with `TEST_DATABASE_URL` on port 55440 and
  `TEST_REDIS_URL` on 56390 (passwords in `.dev/.secrets`), under `flock .dev/heavy.lock`; stop the two
  containers afterwards. CI on the new repo: `gh workflow run CI --ref <branch>`.
- **Demo runs the M2 branch (2026-11-15):** `/opt/24goods-demo` is on local branch `demo-m2`
  (= `origin/feat/v12-procurement-m2` at `d043908`, remote switched to the new repo), images
  `goods24-{api,web}:m2-demo` loaded from the CI artifacts of run 43674783330 (`gh run download <run> -n
  image-api -n image-web`, `docker load`, no local build), migration `0024` applied, `deploy/.env` backup
  `.env.bak-20261115`. Added: `APP_DB_PROCUREMENT_PASSWORD` (migrate.env) and
  `APP_ZOVOCARD_SANDBOX_WEBHOOK_SECRET` (api.env); a `zovocard` sandbox supplier row was inserted by SQL. The
  procurement process is **not** running there (no `env/procurement.env`, no Redis ACL user), so stored
  events stay queued. Webhook verified through Cloudflare at `https://demo.kesiv.com/api/v1/webhooks/zovocard`:
  signed -> 200 and stored once, duplicate -> 200 and not stored again, forged -> 401. That was a self-signed
  test event (`selftest:20261115-1`); a vendor-sent event has not been observed yet. To return the demo to
  `main`: restore `.env`, check out `main`, load or pull the `main` images.
- **CI triggers and publishing (settled 2026-11-15):** on the new repo no check suite is created for any
  push or PR, so `push` / `pull_request` never start workflows; only `workflow_dispatch` runs. Repository
  settings are normal (Actions enabled, workflows active, account publicly visible), so this is an
  account-level restriction on the new GitHub account (inference; nothing to configure). **Procedure:** for a
  PR `gh workflow run CI --ref <branch>`; after merging to `main`, `gh workflow run CI --ref main`, which now
  also publishes the images (#4). First publish done: `ghcr.io/zucchinistockton/goods24-{api,web}:main` and
  `:75163f3` (run 43678521886, all green). c4 has a persistent `docker login ghcr.io` with a `read:packages`
  token and can read both images (checked with `docker manifest inspect`). Production itself still runs
  the old `arifulcrypto` `:main` images; nothing was deployed. There is no `rollback-*` image on c4: tag the
  running images before the next deploy. `~/.secrets/ghcr_token` on the dev box is still the dead token;
  `prod.sh`'s transient login will fail until it is replaced (or skip it, c4 is already logged in).
- **Repository moved (2026-11-15):** the old account `arifulcrypto` is suspended (appeal filed, answer
  expected in 3–5 business days). Development continues at **`zucchinistockton/24goods-web`** (private; remote
  `origin`; the dead remote is kept as `old`). Pushed: `main` (`19c7625`), `feat/v12-procurement`,
  `feat/v12-procurement-m2`. PR #1 moves the owner/image references (`ghcr.io/zucchinistockton/...`), PR #2
  is the M2 draft. Old PR/issue numbers (#1–#89) refer to the old repository and are not migrated.
  **Not done yet:** branch protection on `main` (needs a paid plan while the repo is private); Dependabot and
  `ENABLE_CODEQL` settings; a GHCR token from the new account on c4 (`~/.secrets/ghcr_token` is the old,
  dead PAT) — **production cannot pull new images until that exists**; the demo updater's token likewise.
  PR events did not start CI on the first PRs; `gh workflow run CI --ref <branch>` does.
- **ZovoCard sandbox (account valid until 2026-11-18 10:57): probe green and one CDK scenario verified**
  (issue, same-key replay, void; spec §12). Key in `~/.secrets/zovocard.env`. Open: webhook test (needs the
  sandbox signing secret, the demo stack running and M2 deployed there), the remaining [I] items of §14.3.
- **Checked 2026-11-15:** production (c4) serves normally on the old images `ghcr.io/arifulcrypto/...:main`
  (containers up 4 days, disk 82 %); the `rollback-*` images were pruned, so **there is no local rollback
  image: tag the running images before the next deploy**. c4 has `gh` logged in as the new account but no
  Docker registry login; `prod.sh` logs in transiently with `~/.secrets/ghcr_token`, which is still the dead
  token (a new one needs `read:packages`). **No image exists under the new owner yet:** on the new repo only
  `workflow_dispatch` starts CI (0 push / pull_request runs, also for the merge of #1), and the GHCR push job
  runs only on a push event to `main`. Likely an account-level restriction (inference): verify the account
  email, then push to `main` again; otherwise allow the push job on a manual run. The demo stack on the dev
  box is stopped (exited 2 days ago). Repo-local git identity now `zucchinistockton` (noreply address).
- **Branches (local):** `main` is 2 behind `origin/main` (`19c7625`, which already contains pay-ux #88;
  `fix/pay-ux` has no diff against it and can be deleted). v12 M1 is merged into **`feat/v12-procurement`**
  (#89, `a00b58e`), **not into `main`**. M2 lives on `feat/v12-procurement-m2` in the worktree
  `.claude/worktrees/agent-af3aa371765135692`.
- **v12 M2 state (updated 2026-11-15):** draft PR #2 on the new repo; **full CI green** (run 43674783330:
  backend suite incl. `tests/test_procurement_m2.py`, frontend, Semgrep, gitleaks, images, E2E smoke). Fixed
  on the way: 0024 lacked an UPDATE policy for the outbox claim (`procurement_claim`; `SELECT ... FOR UPDATE`
  must pass one, so the engine saw no work), a late non-terminal webhook status no longer replaces
  `consumed`/`disabled`, four test corrections. `68ca6df` is still a WIP snapshot: squash before merge.
  **Still open for M2 (spec §10), verify each against the code before building:** admin-password confirmation
  for production suppliers, procurement + `mock_zovocard` in `scripts/dev.sh` and the e2e smoke, manual
  fulfil/void/switch, cost report, redemption site; then security-reviewer + payment-auditor. PR #3 (email
  redesign, CI green) touches `app/core` and waits for the security-reviewer pass before merge.
- **Done this session:** `app/suppliers/gpt_session.py` (`0bfcd4e`) — offline pre-check of a pasted ChatGPT
  session, 18 unit tests green, not wired to any endpoint yet. Live checks (spec §15): test session valid,
  ipcook SOCKS5 exits work. Credentials saved: `~/.secrets/gpt-test-session.json`, `~/.secrets/ipcook.env`.
- **Queue (owner, 2026-11-15), each its own PR, none started:**
  1. Dark mode for the buyer app and console, following the system theme (`prefers-color-scheme`); validate on
     the demo.
  2. Optional TOTP 2FA (`feat/totp-2fa`, spec §13).
  3. Telegram notifications: English by default, language (en / zh-CN) selectable in the admin console,
     texts through i18n.
  4. Email templates: redesign the outgoing emails (clearer subjects, formatted HTML body with a plain-text
     part, key information first). Owner confirmed 2026-11-15: a design/content upgrade, no new behaviour.
  5. Second GPT supplier adapter built on the open-source payment protocol
     (`crhywun/gpt-subscribe-studio-1`; owner fork `arifulcrypto/gpt-subscribe-studio-dev`, local `/opt/gss/src`)
     plus the browser-session-injection path, as a backup to ZovoCard. **Future work, parked** (owner,
     2026-11-15: payment instrument and billing countries undecided; spec §15).
  6. ~~ZovoCard sandbox probe~~ done (see above).

**v12 procurement M1 — built (2026-11-14, branch `feat/v12-procurement-m1`, ADR-038, migration
`0023_procurement`):** `app/suppliers/` (protocol, ZovoCard read-only client with the status/error-code
table, mock + manual suppliers), `app/procurement/` (health loop, internal probe API on :8004, CLI
`python -m app.procurement probe --supplier zovocard --env sandbox`), compose profile `procurement` with its
own env file / egress network / DB role / Redis user, admin **Suppliers** page with "Test connection",
`app/devtools/mock_zovocard.py`. No order reaches a supplier yet. Next: sandbox key -> run the probe (spec
§12), then M2. Existing hosts: add `APP_DB_PROCUREMENT_PASSWORD` to `env/migrate.env` (or `ALTER ROLE
app_procurement LOGIN PASSWORD ...`), generate `env/procurement.env` and the API's `APP_PROCUREMENT_URL` /
`APP_PROCUREMENT_TOKEN` before enabling the profile (bootstrap does this for new hosts).

**v12 procurement — in progress (2026-11-14, branch `feat/v12-procurement`, spec
`docs/review-v12-procurement.md`, ADR-038):** multi-supplier procurement and upstream fulfilment
(`upstream_cdk` / `upstream_vcc` / `upstream_direct`), first supplier ZovoCard. New process
`backend/app/procurement/` (egress, vault public key only) and adapter layer `backend/app/suppliers/`;
delivery keeps its boundary. Production key verified read-only (allowlist set, balance/plans/products OK);
sandbox waits for a support ticket, so development runs on the mock supplier. Vendor docs and response
samples are local only: `docs/research/zovocard/` (git-ignored, public repo). Secrets:
`~/.secrets/zovocard.env`. **No production write calls and no real funds before the security review.**
Order of work: M1 (adapter + probe + process + admin Suppliers page) -> M2 (CDK, webhook, ledger, manual
ops, redemption site) -> M3 (VCC, 3DS, direct top-up). Side PRs: `fix/pay-ux-reco` (USDT/Alipay pay UX,
exclude-from-recommendations flag), `feat/totp-2fa` (optional TOTP, spec §13). Status of each: see the
spec's §10 and the open PRs.
**Production deploy 2026-11-15: `d881dfa` (pay-page fixes #88, email redesign #3; no migration).**
Images `ghcr.io/zucchinistockton/goods24-{api,web}:main`; c4 `.env` now points at the new owner (backup
`.env.bak-20261115`). Rollback images kept on c4: `goods24-api:rollback-222b03b`, `goods24-web:rollback-222b03b`
(to roll back: set `API_IMAGE` / `WEB_IMAGE` to them, `compose up -d --wait`). Deployed by hand (sync, pull,
migrate, up) because `prod.sh deploy` logs in with `~/.secrets/ghcr_token` (dead) and then logs c4 out of its
working registry login: fix `prod.sh` or replace the token before using it again. `prod.sh smoke`: all pass.
`push` and `pull_request` events start CI again on the new repository (seen on #3 and on `main`).
PR #3 security review: pass, two low findings fixed (a code can no longer reach a subject; test send brand).

**Email redesign (2026-11-15, branch `feat/email-design`):** every outgoing mail (verification code, password
reset, order paid, order delivered, and the admin test send) is now a complete HTML document with a
plain-text part: site-name header, the admin-editable body, one focal block (the code in a large box; for
orders a summary table — order number, item, amount, status — and a "View order" button), a safety note and a
footer; light/dark via `prefers-color-scheme`, table layout with inline styles, no remote assets. New default
subjects and bodies in en / zh-CN (codes are not placed in subjects). Templates stay editable in Settings;
stored values that equal the previous built-in text follow the new defaults (`_LEGACY`), real edits are kept.
No migration, no API change. `tests/test_email_layout.py`. Not done: a rendered preview in the console.

**Production deployed 2026-11-10 16:24 UTC: `222b03b`** (v11 #82 + #83 + #84, migrations 0020–0022) from
`5f709d3`. Pre-deploy backups (v1 script, sha256-verified off-host copies, `pg_restore --list` OK);
rollback images `goods24-{api,web}:rollback-5f709d3`. Smoke all pass; order / payment / card / ledger
counts identical to the pre-deploy baseline (ledger sum 0); FORCE RLS intact on the new and touched
tables; the existing service record got ref `SV-3EUADH`.
**Incident (same day, ~2–3 min downtime):** the first attempt (`cd90d33`) failed at 0022 — FORCE RLS
also binds the migrate role, so the `ref` backfill saw no rows and `SET NOT NULL` failed; compose had
already removed the running api/web, so the site returned 521 until api/delivery/web were rolled back
to `5f709d3` (DB at 0021, additive; data unchanged). Fixed in #84: data steps run with FORCE lifted
inside the transaction, a regression test migrates a DB with pre-existing rows, and `prod.sh deploy`
now runs the migration as a one-off **before** recreating containers. Rule for future migrations:
any data backfill on a FORCE-RLS table must lift FORCE (see 0022 `_owner_sees_all_rows`).
Follow-ups (owner): Cloudflare rewrites `Cache-Control` to a 4 h browser TTL (`/sw.js` is `no-cache` at
the origin; harmless for service-worker updates); old rollback images on c4 can be pruned (disk 87 %).

**v11 features (2026-11-10, branch `feat/v11-features`, PR #82, spec `docs/review-v11-features.md`,
ADR-037, migrations `0020_product_variants`, `0021_chat_v11`, `0022_v11_content_ops`):** product
variants (own price / floor / stock / terms, disjoint stock pools, variant quotes, move pre-variant
cards); Telegram-style chat (replies, vertical context menu, sticky pinned bar, sender edits with
audited history, typing indicator; "Quote in draft" removed); buyer chime + desktop notifications
(admin defaults) and console notifications through a service worker (work while minimised, default
on); announcements (unread badge, list, mark all read, one-time prompt); manual service records
without order/customer (`SV-XXXXXX` ref, reminders); pin + drag sort for products and categories with
a default storefront sort; 16 generic SVG avatars; recently viewed moved from Home to My account.
Cold payment-auditor, security-reviewer and i18n-mobile-reviewer passes: no Critical/High; all
Medium/Low findings fixed in the PR. Not built: Web Push with the browser closed, per-variant images,
two-dimension option matrices.

**Build toolchain (2026-11-10, branch `fix/node-lts-typescript-pins`, supersedes Dependabot #74/#78):**
web image build stage and CI on **Node 26 Active LTS** (EOL 2029-04-30) instead of 22; pnpm installed
with npm from `packageManager` (Node ≥ 25 images have no Corepack); **TypeScript 6.0.3** (newest that
vue-tsc 3.3.14 supports; TS 7 waits for vue-tsc). Dependabot ignores `node` 27.x until it is LTS
(2027-10-20) and `typescript` 7.x until vue-tsc supports it. Build tooling only: the runtime `caddy`
stage and the app code are unchanged, so no deploy is required for it. Dev box still runs Node 20 (EOL):
install Node 26 there when convenient.

**Production deployed 2026-11-10 UTC: `5f709d3`** (owner-approved) from `5fb2575`: Dependabot #75
(vue-i18n 11.4.17), #76 (vitest 5.1.0, dev) and #77 (@types/node 26, dev). Frontend dependencies only: no
backend change, no migration. `scripts/prod.sh smoke` all pass; api/delivery/web report revision
`5f709d3`. **No pre-deploy backup was taken for this deploy** (the remote backup command was not
permitted in that session; latest sets: `predeploy-20261110T045019Z` and the nightly). Rollback: pin
`API_IMAGE`/`WEB_IMAGE` to the `:5fb2575e53a16c246431641e0425ea0927030d2f` tags (docs/production.md
"Rollback"). Not merged: #74 (node 25 image has no corepack, web image build fails; 25 is not an LTS
line) and #78 (TypeScript 7 breaks vue-tsc: `./lib/tsc` is no longer exported). c4 root disk is at 86 %.

**Production deployed 2026-11-10 04:52 UTC: `5fb2575`** (#73, issue #72 remediation, migration
`0019_attempt_closed`, owner-approved) from `1528264`. Pre-deploy backup with the installed v1 script,
sha256-verified off-host copy, `pg_restore --list` OK (41 tables). Rollback: retag
`goods24-{api,web}:rollback-1528264` to `:main` and `up -d` (0019 is an index only; no DB restore
needed). postgres/redis were recreated once for the digest pins (same images). Smoke all pass; order,
payment, attempt and ledger counts identical before/after (ledger sum 0); job passes succeed under the
new lock; API -> BEpusdt 200. Follow-up: the origin sends a strong ETag for the SEO HTML but
Cloudflare strips it unless the zone's "Respect Strong ETags" is enabled (owner decision).

**Issue #72 remediation (2026-11-10, branch `fix/issue-72`, one PR):** every held order and payment
attempt now has an exit (ADR-035): USDT refusal no longer locks the order (B1); admin "release hold"
accepts a verified payment or closes an unpaid held order after a fresh re-query (B2); attempts reach
a terminal `closed` state (B3, migration `0019_attempt_closed`, additive); a second trade on a refunded
order alerts staff (S12); redirect gateways are healthy only after a real payment/self-test (A3); dead
delivery jobs alert staff and the Operations overview shows open attempts and paid-undelivered
auto-card orders (A4); the periodic jobs take a Redis lock (A1); email change needs a code sent to the
new address (S6, ADR-036); tenant-scoped primary-key lookups + Semgrep rule (S10); ledger property and
concurrent-settlement tests (A8); clearer buyer copy for held orders (B4). Supply chain (S4/S11):
SECURITY.md, CODEOWNERS, secret scanning + push protection, Dependabot alerts/security updates (npm,
docker, docker-compose ecosystems added), private vulnerability reporting, CodeQL enabled
(`ENABLE_CODEQL=true`, free while the repo is public — turn it off if it goes private), Semgrep image
and all base images pinned by digest, `pnpm audit --prod` blocking at high.
**Still open (owner):** S1 independent review, S2 backups/restore drill (#28), S3 credential rotation
(#30), S5 public vs private repository. Not done in code: S7 (seal buyer input / manual delivery
text), S8 (staff TOTP), S9 (separate media origin), A5–A7, A9 — see #72 for the reasons.

**Production deployed 2026-11-09 01:30 UTC: `a8160cb`** (#50 + #51, owner-approved) from `e1fb9e7`;
no migrations. Pre-deploy backup with the installed v1 script, sha256-verified off-host copy in
`/root/kesiv-backups/predeploy-20261109T012730Z/`, `pg_restore --list` OK (40 tables). Rollback:
retag `ghcr.io/arifulcrypto/goods24-{api,web}:rollback-e1fb9e7` to `:main` and `up -d`. Smoke all
pass; api->BEpusdt 200. Demo also on `a8160cb`.

**Gateway egress (2026-11-09, `feat/egress-sticky-relay`):** ZPay API calls pick the path per gateway
host in the app — sticky last-success between direct and a configured relay (`APP_ZPAY_RELAYS`),
fallback only on connect failures; replaces the c4 DNAT + 5-minute DNS timer.

**Several EPay gateways (spec v10, `feat/epay-gateway-routing`, migration `0018_gateway_routing`):**
priority + sticky failover across enabled gateways (`ZPayRefused` / `ZPayUnreachable` fail over,
ambiguous outcomes do not), admin Settings -> Payment priority list / enabled switch / routing mode
/ last OK + failure, and a test-payment dialog with a server-rendered QR (`payment_tests`, ledger
`test_receipts`). See ADR "several EPay gateways" in docs/architecture.md. Not deployed yet.

**Production deployed 2026-11-09 08:22 UTC: `84b4dc0`** (#64, migration 0017). **Xiaodou EPay:** c4's route
into mainland China is lossy (two-way tests vs a Tencent GZ VPS); API traffic now goes through a
TLS-passthrough relay on the dev box (docs/production.md "Xiaodou EPay relay"); the ZPay client
now parses Xiaodou's 4xx JSON replies (404 = order not found) instead of failing them.

**#58 quick items (2026-11-09, `fix/issue-58-quick`):** policy pages name no governing-law
jurisdiction (owner: no Singapore for now) and carry no contact address; `SiteFooter`
("Kesiv · Contact: support@kesiv.com") is the single place, now also on article pages. USDT order
X Layer -> Arbitrum One -> TRC20. Admin Orders: payment-method column + filter (`channel`, `none`).
Unpaid-order cap default 2; order creation throttled per account (3/60 s) and per IP (10/300 s,
looser for carrier NAT) on buy-now, checkout and quote accept, with one high-severity
`risk.order_flood_detected` audit row per identity and window (`orders/riskctl.py`). Declined:
EPay amount jitter (see #58 comment).

**Production deployed 2026-11-09 04:00 UTC: `42de235`** (#53 policy pages/help + #56 subscriptions,
migration 0014; owner-approved). Backup `/root/kesiv-backups/predeploy-20261109T035854Z/` (sha256
match, 40 tables); rollback images `:rollback-a8160cb`. **Cloudflare Redirect Rules (#54):**
`kesiv.com`/`www` -> `https://shop.kesiv.com{path}` (302, query kept) and `http://shop` -> https
(301). HTTP->HTTPS lives at Cloudflare, so the origin's `http_redirect` from #53 was reverted
(a plaintext hit on :8088 fails again, as `prod.sh smoke` expects).

**Integrity v8 (2026-11-09, `fix/integrity-v8`, spec `docs/review-v8-integrity.md`, issue #59 A-D/F/G):**
auto-card stock is reserved per order (no oversell of the last card), admins can requeue a held
order or refund a paid-undelivered one, buyers can report `not_received` after the delivery ETA;
every refund needs a reference (the staff confirm the money went back) shown on the order;
subscription refunds take back only the refunded periods; open after-sales tickets hold reseller
markup (`disputed_minor`); `orders.terms` snapshots purchase terms; manual stock release returns
only what was reserved (`orders.stock_reserved`). Migration `0015_order_integrity` (additive).
Not built: provider refund APIs (#55), vaulting manual delivery text (#59 E / #8).

**Subscriptions v7 (2026-11-09, `feat/subscriptions`, spec `docs/review-v7-subscriptions.md`):**
products can be marked as subscriptions (`products.subscription`); after-sales defaults to one
calendar month (`products.after_sales_months`, tenant `after_sales_default {unit,value}`; legacy hours
still honoured); job `sync_subscriptions` turns delivered subscription orders into services (new or
renewed, audited as `system`); Services page shows order no./product/buyer/source/days left,
renewal candidates and a date picker instead of pasted UUIDs; buyers see their service period on
the order. Migration `0014_subscriptions` (additive). Not built: buyer self-service renew, recurring
charge. Follow-up: (refunded renewals now shorten the service, see Integrity v8); with two open services for one buyer+product the job
skips the order and logs it for staff.

**Policy pages v2 + help center (2026-11-09, `docs/legal-help-sg`):** Terms / Privacy /
After-sales / Platform rules rewritten (venue positioning, Singapore law, generic payment and
sign-in wording, no hosting/vendor details; footer = brand + law + support@kesiv.com), help guide
rewritten and 6 general help articles added (EN + zh-CN); Help page translates category names,
reloads on language change, links the policies; site footer on Help/Me. Prod Caddy answers
plain-HTTP hits on :8088 with a 308 to https (was a 400 from Cloudflare for `http://shop.kesiv.com`).
See `docs/legal/README.md`.

**Legal text (2026-11-09, `docs/legal-terms-privacy`):** real Terms of service + Privacy policy
replace the template banner (#48 §5, #40); see `docs/legal/README.md` for the approach and the
open governing-law decision.

**CI/local speed-up (2026-11-09, `ci/faster-pipeline`).** Measured on its own PR run: backend tests 616 s -> 107 s. Before: ~16 min, backend pytest
616 s on the critical path, then image builds waited on it (web 119 s, mostly a single-threaded
xcaddy compile), then E2E. Changes:

- `create_app` reuses a once-per-process analysed route table (`_route_table`). FastAPI's
  `include_router` re-analysed every endpoint (~0.5 s) and the suite builds one app per test:
  the same 41 tests went 40.8 s -> 15.0 s locally. Each test still gets its own app/middleware.
- Images build in parallel with the tests (nothing is pushed until `publish`, which now needs
  backend + frontend + e2e + semgrep + gitleaks), with a buildx GHA layer cache; the web
  Dockerfile installs dependencies from manifests before copying sources. A weekly
  `OS_PATCH_EPOCH` build arg keeps cached `apk/apt upgrade` layers from going stale.
- A `changes` job skips backend/frontend/image/E2E work a PR does not touch (pushes to `main`
  always run everything). The image matrix skips per step, never at job level, so its
  per-matrix required checks still report.
- Backend installs with uv (`uv pip install --system`), pytest prints `--durations=15`.
- `scripts/dev.sh check`: changed-files-only local loop under `.dev/heavy.lock`.
**Issues #48 / #49 triage + fixes (2026-11-09 UTC, `fix/issues-48-49`).** #49 is the more accurate
review; where they disagree #49's reading of the code was right. Fixed, with regressions:

- **49 A** cart `buyer_input` (may hold a session token) no longer touches `localStorage`: only
  ids/qty/ticks persist, legacy values are purged on load, and inputs are dropped on sign-out or an
  account switch (guest -> signed in keeps them: same person, same tab).
- **49 B** list summaries now carry `buyer_input` (null = off), so Home/Search quick buy shows the
  form; BuySheet treats a missing field as unknown and fetches the product before allowing submit.
- **49 C** one stock rule (`lib/stock.ts`) for row/card/detail/quick buy: null unlimited, 0 sold
  out, positive caps quantity -- manual stock 0 no longer shows an enabled Buy.
- **49 D** catalog feed, Home strips/categories and My Account's recent strip refetch on a language
  switch; responses from the old locale are discarded.
- **48 §1.1** Vant's icon CSS `//at.alicdn.com` woff fallback is stripped at build time and the
  build now **fails** if any emitted CSS loads a remote `url()` or mentions alicdn (both SPAs).
- **48 §1.2** a 428 on a non-catalog route (My Account, chat, cart) shows an inline access banner
  instead of a silent failure; reads retry after clearance. No blanket gate over recovery routes.
- **48 §2.1/2.2/2.3** one manual-delivery badge + one note per card (BuySheet badge only); admin
  Services page padding; `/me/settings` (language, media prefs, credentials, delete account; closes
  #38) and zh `自动（浏览器）` -> `自动`.

Not done, deliberately: SSE `withCredentials: true` (same-origin EventSource already sends
cookies; #49 is right); Turnstile `connect-src data:` (unverified console line); random payment
tail and USDT rate buffer (no provider evidence; need a pricing decision, AGENTS §1.3); legal
banner removal (needs approved text, #40); agent skill (exists: `skills/24goods-admin`). Image
thumbnails for product grids are a real win but need the public-read vs CPU-admission split #49
describes -- separate change. **Owner:** disable Cloudflare Web Analytics automatic setup for
shop.kesiv.com in the dashboard (our API token has no RUM scope); do not whitelist the beacon.

**USDT receiving wallets replaced on production (2026-11-09 00:36 UTC, owner request).** BEpusdt on
c4: Arbitrum One and X Layer -> `0x5bde040754d531a6c25027845adc99b2d8100741`, TRON TRC20 ->
`TTAWAWPXTouM5Pztv6Tu5dhqFZXJtSh1N2`. The owner supplied X Layer as `XKO5bde…`; `XKO` is OKX's
display prefix for the same EVM `0x` address. Done with zero waiting BEpusdt orders; SQLite
backup first (`/opt/kesiv/backups/bepusdt-prewallet-20261109T003615Z.db`). The old wallets
(`0xe2dc…653c`, `TQkeo…vMu5`) are no longer watched -- any late transfer to them must be
reconciled by hand.

**v6 blockers closed + owner UX round (2026-11-08 UTC).** Read [HANDOFF-v6.md](HANDOFF-v6.md) for the
implementation inventory. Since that checkpoint, on `feat/issues-25-30-hardening`:

- Both Medium re-review blockers are fixed with regressions that fail without the fix:
  USDT-only cancellation no longer falls through to an unconfigured legacy EPay gateway (the legacy
  key, not the current channel, gates the drain, so an old EPay URL stays drainable after a switch);
  and a durably committed settlement now travels with unresolved evidence
  (`UnresolvedEvidence.settled`) so its broadcast and duplicate-payment alert still fire while
  cancellation keeps failing closed. Admin Operations shows translated event families.
- Owner UX round: four-tab storefront (Home / Messages / Cart / My Account) with Orders moved under
  My Account plus `?tab=` deep links; presence defaults to busy for support and offline for admin
  (never online); CS quick replies (built-in bilingual starters + tenant-scoped, RLS-enforced
  `cs_reply_templates`, personal vs admin-only shared); staff browsing the shop are told which
  account is in the way and sent to the console inbox instead of buyer chat (`/chat` is buyer-only).

Read-only security-reviewer and payment-auditor passes were run on those commits; both found the
first cut of the cancel fix **fail-open** (it cancelled over an unverifiable legacy pay URL) and
both findings are fixed, with regressions that fail against the fail-open version:

- `cancel.py` now gates on the payable's own channel: with no usable legacy key an EPay payable
  raises 503 (fail closed) and only a USDT payable cancels. While the key is present the legacy
  query still runs for USDT, so an EPay URL issued before a switch stays drainable.
- `reconcile.py` now carries committed outcomes out of **every** post-commit failure (`_carrying`),
  not only the unresolved/unavailable flags, and no longer re-queries an already-settled original
  (which replayed the duplicate-payment audit trail and re-broadcast on every tick).
- `cancel_group`'s emit is best-effort so a failed broadcast cannot turn the 503 into a 500; a
  teammate's private reply template answers 404 rather than confirming its id.

**The reviews above were NOT independent** (same session wrote and reviewed). A cold-started
re-review on Opus 5.5 (2026-11-08) found more on the money path, which `sec/legacy-pay-url-marker`
fixed in **#44 (`ad14f01`, merged)** after full CI and a second cold auditor pass that found no remaining cancel-over-money path (ADR-027):

1. Cancel inferred "could a legacy URL exist?" from the current channel / key / provider history.
   Fail-open after a channel switch, a provider cutover, or full de-configuration (#32); and a
   fail-closed false positive -- every EPay cancel 503'd for a tenant on durable providers with no
   env key. Fixed with a durable `legacy_pay_urls` record (migration 0013, backfilled).
2. Reconciliation carried committed outcomes only through `Unavailable`; any other exception, or a
   `wait_for` timeout, lost the broadcast and duplicate alert permanently (#33). Now carried
   through every exception and collected in a caller-owned sink.
3. The attempt was marked settled only after the settlement committed, so a crash in between
   replayed the duplicate audit row and alert. The mark now rides in the settlement's commit.
4. Merging outcomes kept one duplicate trade, dropping a refund alert when three originals paid.

Not affected: **production** (`7f36926`) predates all of this code -- the defects were never live.

Verified on the demo after deploying `ad14f01` (migration `0013`): FORCE RLS restored on `orders` and
`checkouts`; `legacy_pay_urls` RLS-forced, `app_api` = `INSERT, SELECT` only; as `app_api` an insert
is idempotent, other tenants see nothing, `UPDATE`/`DELETE` are refused, a cross-tenant insert
violates the policy. **The backfill processed zero rows there** (the demo had no pending payables), so
it is first exercised for real on production: record the pending-payable count before deploying and
check it equals the marker count after.

Also 2026-11-08: the demo had SEO indexing **on** (mock products and a mock gateway indexable on the
owner's domain); turned off in the DB and it survives redeploys (`seed` never touches it). robots.txt
now refuses training crawlers only; AI search indexers and user-triggered fetchers are allowed (#43).

**Production deployed 2026-11-08 18:42 UTC: `e1fb9e7`** (owner-approved), from `7f36926`, applying
migrations `0010`-`0013`. Pre-deploy backup was taken with the installed v1 script, validated with
`pg_restore --list`, and copied off-host with matching sha256 to
`/root/kesiv-backups/predeploy-20261108T181022Z/`. Rollback images are pinned on c4 as
`goods24-{api,web}:rollback-7f36926`; all four migrations are additive (new tables only), so
**rollback = retag those images, no DB restore**. Verified: revisions `e1fb9e7`, alembic `0013`,
FORCE RLS on all payment tables, `scripts/prod.sh smoke` all pass, `via` gone + CORP present
(`Caddyfile.prod` had drifted from `Caddyfile` -- fixed in #46), `/ai.txt` live, robots refuses
training crawlers only, api->BEpusdt HTTP 200, all 14 background jobs succeeded post-deploy.
Prod had **zero** pending payables, so the 0013 backfill processed no rows (as on the demo).

**`main` is branch-protected** (7 required checks, enforced for admins, linear history). Merge with
`gh pr merge --squash --auto`.

**Backup trap (fixed in code, not on c4):** c4 still runs the **unencrypted v1** backup script from
cron; `deploy/backup.sh` is v2 (age) and c4 lacks `age` and both recipient files. `prod.sh backup` /
`install-backup-cron` used to overwrite the working cron script with v2 and silently break nightly
backups; `install_backup_script` now refuses until c4 is ready. Installing age + recipients is the
owner-only part of #28 -- until then backups contain plaintext secrets.

**Next (owner):** the small live USDT test transfer on https://shop.kesiv.com (now on current code);
#28 age recipients; #30 rotate the Xiaodou secret/PID.

**Merged and deployed (2026-11-08 UTC).** The above landed as PR #31 (`b2e7a1b`) with full CI
green; two follow-up PRs merged on top:

- **#37 → `4d079c9`** — container memory was reported as "Unknown / Unknown" because the overview
  collector read only the cgroup **v2** paths and this host is still on **v1** (older LXD, #6). Now
  falls back to the v1 hierarchy, treats v1's `LONG_MAX` "unlimited" sentinel as unknown rather
  than an ~8 EiB budget, and keeps v2 precedence. Verified live in the running container: **161 MB
  / 192 MB**. Also: the admin Operations page had no horizontal padding because its root carried
  only `.operations`, not the shared `.page` class.
- **#41 → `fed2927`** — the repository had **no LICENSE at all**. Adds a proprietary
  all-rights-reserved LICENSE (prohibited uses, machine-learning use, payment integrity, logging
  as evidence, good-faith security-research carve-out), `/ai.txt`, `robots.txt` refusal for 20
  training/answer-synthesis agents (search crawlers deliberately still allowed, with a test), a
  one-time console copyright notice in both SPAs, and `docs/legal/README.md`.
- **#42 (open)** — a 422 showed only "Please check your input" while the API was already sending
  `"<field>: <constraint>"`; `toastError` discarded it. Now appended, for the `validation` code
  only, so log-oriented prose from other codes cannot reach a toast.

**Deliberately not built:** DevTools detection/blocking, requested by the owner. Everything shipped
to a browser is already on the visitor's machine and `curl` fetches the bundle without executing
any defence, so it stops nobody who is actually copying the work while breaking assistive
technology, hanging some mobile browsers, resembling malware to scanners, and locking staff out of
diagnosing a customer's payment problem. Reasoning in `docs/legal/README.md` and `notice.ts`.

**Also deliberately not built:** VPN/proxy/VPS and "genuine location" detection (#39). The console's
existing wording — IP and headers are untrusted hints, location is not inferred — is correct and
should not be weakened into a verdict staff act on.

**Still not established:** the independent pentest before real money (M1 gate) has not happened,
and the owner has stated an intent to make a small live USDT transfer anyway. No key rotation. The
Xiaodou merchant secret and PID should still be treated as exposed (#30).

_Last updated 2026-11-08 UTC._

- *(Superseded 2026-11-10: production has since been deployed several times and runs
  `1528264` / migration `0018`, see "Current state" at the top.)* **Prod** https://shop.kesiv.com (c4, IIJ Japan) ran **`7f36926`** (v5.2 + #23), verified
  2026-11-08 via `scripts/prod.sh status`. That was **15 commits behind `main`**, missing migrations
  `0010_payment_attempts`, `0011_operations_renewals`, `0012_cs_reply_templates`. `0010` matters
  most: `PaymentAttempt` is the durable attempt binding the USDT reconcile path depends on, so real
  USDT testing on prod today exercises v5.2, not the current pipeline. **Real BEpusdt v1.24.3 is
  already running there** (compose profile `usdt`) with the owner's three wallets configured —
  (replaced 2026-11-09: Arbitrum One and X Layer share `0x5bde…0741`, TRC20 is `TTAWA…1N2`). Nothing to configure; the
  gap is the deploy. c4 has ~1.8 GB RAM free vs this box's ~180 MB.
- **Demo** https://demo.kesiv.com runs `:main` — updated **manually** via
  `/opt/24goods-demo/deploy/demo-update.sh`; there is **no** `goods24-demo-update` systemd timer on
  this host (checked 2026-11-08), so it only moves when invoked. `seed` is additive — no deletes —
  but it writes an agent status only when none exists, so a stale seeded row persists across
  deploys (the demo's support agent was left reading "online" until corrected directly in the DB).
  USDT here is the **simulator** `mockusdt`, by design; real wallets stay on c4 so two services
  never watch one address set.
  Logins: `/opt/24goods-demo/deploy/secrets/demo-credentials.txt`.
  Demo config set 2026-11-07: rate limit 120/60 s, Telegram on (owner chat), Alipay + 3 USDT channels on
  (USDT = simulator `mockusdt`; env in `deploy/env/{api,mockusdt}.env`), SEO indexing **off**.
- **Done 2026-11-07** (all with security-reviewer / payment-auditor / i18n-mobile-reviewer passes, findings fixed):
  - v5.1: §1 staff reprice (#11), §2 storefront clarity (#12), §6 product auto-fill + inline cards (#13).
  - v5.2 (`docs/review-v5.2.md`): §1 staff access — admin login Turnstile, staff IP allowlist, no 429 for
    staff (#14); §10 Telegram notifications (#15); bilingual README + Cloudflare plan (#16); §7 USDT via
    BEpusdt, ADR-023 (#17); IP/user blocking (#18); reseller subdomains + custom domains app side (#19);
    §2 manual stock default 1 + §3 Ctrl+V paste (#20); §5 agent API tokens + Claude skill (#21);
    §6 SEO crawler HTML, sitemap, robots, 404, ADR-024 (#22).
- **Owner decisions / actions open:**
  1. Cloudflare changes for reseller subdomains + custom domains: `docs/cloudflare-reseller-domains.md`
     (proposal, not applied). Then: Settings → Resellers → custom domains (zone id, token with
     "SSL and Certificates: Edit").
  2. Prod domain: apex `kesiv.com` vs `shop.kesiv.com` as the main host (the other 301s).
  3. Real USDT: start BEpusdt on prod (profile `usdt`), set the Arbitrum/X Layer/TRC20 addresses in its
     console, copy its token into api.env (docs/production.md). Independent pentest before real money (M1 gate).
  4. Staff IPs for Settings → Security → staff IP allowlist. Telegram bot token rotation is the owner's call.
  5. Cloudflare 5-second challenge / IP-list sync for blocked IPs: Cloudflare settings + token permission.
- **Next (code):** v5.2 §8 optional entry check (Turnstile on entry), category pages for SEO, Telegram for
  manual-delivery completion, persisting USDT trade ids on the order (cancel-time re-query without Redis).
- **Security/payment review 2026-11-08 UTC (analysis only, fixes pending; [issue #26](https://github.com/arifulcrypto/24goods-web/issues/26)):** see
  [source findings and acceptance criteria](research/security-payment-audit-2026-11-08.md) and
  [upstream research](research/security-payment-references-2026-11-08.md). Priority: BEpusdt native
  callback HTTP 200 failure acknowledgements suppress retries; sensitive order-input copies in chat
  escape retention; busy SSE streams defer session revocation checks. Also track OTP atomic consumption,
  challenge configuration/action binding, order-input editing, resource admission budgets and durable
  payment attempts. This review does not satisfy the independent pentest gate; no business code changed.
- **Working rules:** AGENTS.md §7 (2 GB box: full suite in CI only, ≤ 2 agents, dev stack down when idle).

### Original follow-up requirements (see implementation status below; 2026-11-08 UTC)

Tracking: [#27 payments](https://github.com/arifulcrypto/24goods-web/issues/27),
[#28 operations/recovery](https://github.com/arifulcrypto/24goods-web/issues/28),
[#29 service reminders](https://github.com/arifulcrypto/24goods-web/issues/29).

- [v6 payment/operations proposal](review-v6-payments-ops.md): API-direct QR with explicit provider
  capabilities and truthful domain/privacy limits; immutable provider/attempt configuration; active
  ownership/permission/settlement cross-checks; optional server-enforced payment challenge with bounded
  self-hosted difficulty; callbacks/recovery stay interactive-challenge-free.
- Lightweight server-admin overview, structured operation/login/system/task/payment events, trusted
  proxy IP and approximate location/browser metadata, bounded alerts, key/software review reminders
  and optional static canary detection; no root panel or Docker/LXD socket in the API.
- [New source observations B1–B5](research/payment-qr-ops-2026-11-08.md): backup script has no archive
  encryption/whole-set manifest/job lock, excludes BEpusdt state, and does not establish cross-store
  consistency/PITR/restore proof; edge query redaction also needs review. Actual remote setup is unverified.
- [GCSA/Web3/runtime research](research/web3-ops-risks-2026-11-08.md): original @GCSAHK reports,
  signed-intent/valid-credential abuse, token/chain/finality checks, and separate PHP2Shell/LXD/runc
  advisories. No current host/wallet compromise is claimed.
- Staff-managed monthly-service entitlements and email/TG expiry reminders, separate from unpaid-order
  expiry; no automatic recurring debit. Reminder scheduling is idempotent; external sends can repeat
  after an uncertain outcome, so use stable IDs and bounded retries.
- Documentation review caught and corrected the unsafe blanket restore restart and an exactly-once
  notification overclaim. Implementation and independent security review remain pending.

## Phase: **live MVP in production** (since 2026-11-06) → gate still open: **M1 independent security review** (#72 S1)

### Active owner-authorized implementation: issues #25–#30

- Feature branch `feat/issues-25-30-hardening`; PR must remain unmerged and no production deploy.
- #30 progress display (branch `feat/progress`): step model, supplier timeline and buyer/redemption progress, review-v12 §22, ADR-043 (migration 0034; no grant). Realtime: procurement publishes ids only on `rt:procprogress`, the API relays `order_progress`; **existing deployments must add `&rt:procprogress` and `+publish` to the `procurement` user in `users.acl` and reload Redis** (exact line in ADR-043).
- #30: owner-supplied Xiaodou v1.0.0 reference package reviewed/imported under
  `docs/vendor/xiaodou`; English index and integrity manifest; live merchant credentials excluded.
  Supplied credentials select the MD5 EPay compatibility contract, not the separate native RSA API.
- Core fixes implemented with targeted regressions: BEpusdt retry HTTP statuses, buyer-input chat
  references/legacy redaction, bounded SSE revocation/subscriptions, atomic OTP consumption, challenge
  fail-closed/action/host checks, optional input editing and upload admission. Order-field encryption
  remains separately tracked by #8; current input configuration is explicit, not snapshotted.
- EPay implementation: immutable encrypted gateway versions, fresh administrator authentication,
  explicit merchant-ownership acknowledgement, durable reservations, original-provider notify/query
  routing, bounded DNS-pinned HTTPS, typed local QR and reconciliation. Alipay is the enabled-method
  scope supplied by the owner; native RSA and unapproved payment methods are not inferred available.
- USDT: durable encrypted original-provider binding and address/amount/trade history, PostgreSQL
  recovery after Redis loss, fail-closed unknown creation/cancellation, receiver mismatch holds.
- Buyer/staff UX: backend-owned input capabilities, no synthetic input fallback, browser Auto locale,
  bounded sender-only 180-second recall, shared pins/copy/quoted draft, private low-data thumbnails,
  default upload compression and local quality preferences.
- Operations/services: platform-admin overview and sanitized events; staff service activation,
  versioned periods and verified once-only renewal, durable opt-in staff SMTP/TG reminders. No debit.
- Recovery: encrypted complete-set maintenance backup, separate vault recovery recipient, writer
  fencing, lock, manifest, atomic completion and verified offsite receipt; simulated failure tests.
  See [operations-v6.md](operations-v6.md). Operator tools include age (new operational dependency).
- Entry/payment gates are integrated. First security/payment/mobile review found concrete blockers;
  follow-up patches and regressions are recorded in [review record](reviews/v6-implementation.md).
  Final-revision CI and re-review are pending.
  No deployment, live provider credential use, real payment or production backup/restore was performed.
  See [implementation matrix](implementation-v6.md) for concrete completion evidence and limits.

## Done

- v8b (#58 §3-§5, `docs/review-v8b-cs.md`): every order attaches/creates the buyer's CS conversation (order card + system messages for all orders), staff alerts for order created/paid/cancelled/expired with per-agent toggles, payment-method tag in the order drawer, user and staff avatars (`PUT/DELETE /me/avatar`, `GET /avatars/{id}`, migration `0016_user_avatars`).
- v9 (#63, `docs/review-v9-payments-ux.md`): a gateway that is provably unreachable (DNS/connect error) fails the attempt cleanly (`channel_unreachable`, payable stays payable) while read timeouts stay `unknown`; admin `POST /admin/payment-attempts/{id}/resolve` (not_paid) for stuck attempts, `POST /admin/payment-gateways/{id}|bepusdt/test` self-test + `GET /admin/payment-gateways-health`, reconciler backoff (2 min first hour, then hourly) and a 24 h critical alert, checkout member orders carry the chosen channel, urgent desk/Telegram notice for paid manual orders + buyer `POST /orders/{ref}/expedite` (30 min, max 3), USDT confirmation tip, site-wide visit gate, announcement `display`/`require_ack` with per-user acknowledgement (`/me/announcement-ack`, migration `0017_payments_v9`). Declined: random Alipay tail (§4). Note: the tenant's manual delivery note says rush orders are not accepted; tenant data was not changed.
- v5 product import backend: `core/safefetch.py` (SSRF-safe, IP-pinned), `catalog/importer/` parsers + gmailbuy/maitg/ka8 adapters, `admin/importer.py` endpoints, offline fixture tests.

### 2026-11-05: M0 bootstrap
- Research by four parallel agents; evaluation in `docs/analysis.md`.
- Card vault, EPay verifier, CI security gates, AGENTS.md, project review agents.

### 2026-11-05: v2 review + MVP-0 build
- **Decisions** (`docs/review-v2.md`, ADR-009…014):
  - Static Vite SPAs instead of Nuxt SSR.
  - SSE instead of Centrifugo.
  - Built-in CS Inbox instead of Chatwoot (for now).
  - Voice calls dropped.
  - ZPay Alipay v1 first.
  - One domain.
  - Pull-based deployment.
- **Backend** (agent-built, orchestrator-verified):
  - FastAPI modular monolith with all MVP-0 endpoints from `docs/api-contract.md`.
  - Alembic schema: FORCE RLS, `app_api` / `app_delivery` roles with column grants, ledger Σ=0 trigger.
  - Separate delivery service: outbox, `SKIP LOCKED` card claim, internal reveal with circuit breaker.
  - Full ZPay notify pipeline.
  - Gated mock ZPay, seed data, keygen.
- **Frontend:**
  - `web` (Vant 4, mobile-first, EN/zh-CN): home, search, product, chat with product/quote/order cards, image and voice clips, orders, reveal, me.
  - `admin` (Element Plus): dashboard, products, inventory import, orders (price change, manual delivery), CS Inbox, ledger, audit.
  - 77 KB gzip initial JS.
- **Reviews run, findings fixed:**
  - *i18n-mobile-reviewer.* 4 Medium fixed: safe asset/pay URLs, contrast, focus ring.
  - *payment-auditor.*
    - FAIL #12 (timeout budget) fixed.
    - FAIL #13 (replay guard could lose a payment on crash) fixed.
    - Re-query trade_no/out_trade_no matching added.
    - Very late payments are now recorded.
    - Mock gated to dev/test.
    - https required for the query base in prod.
  - *security-reviewer.*
    - H1 (secret sprawl) fixed: per-service env files and Redis ACL users.
    - M2 (proxy IP) fixed: fixed edge IP set as the trusted proxy.
    - M6 (edge part) fixed: Caddy headers are defaults only.
    - App-side fixes M1/M3/M4/M5/M6/L1/L5/L8/L9: see the commit log.
- **Dependencies:**
  - Pillow pinned to 13.0.0 on Python ≥3.11 (GHSA-78g4-xqwv-q3g8 and 3 CVEs).
  - Uploads restrict decoders to the sniffed format.
- **Deploy:**
  - Compose stack sized for a 2 GB host.
  - Non-superuser schema owner; internal backend network with no egress.
  - `bootstrap.sh` generates all secrets.
  - `demo-update.sh` with a systemd timer.
- **CI:** backend tests against real PG and Redis; frontend checks; Semgrep; gitleaks (scoped allowlist); images + Trivy; **full-stack E2E smoke test**; GHCR publish only after E2E passes.
- **E2E smoke (v3):** also covers site/articles/recommendations, instant account via PoW, multi-field delivery, order lookup, after-sales (replace + refund), staff card find/void/replace, `file` messages and `/me` self-service; the frontends were reconciled against the real API (see `docs/api-contract.md`).

### 2026-11-06: v3 storefront
- **Built** (`docs/review-v3.md`, ADR-015…019; API in `docs/api-contract.md`):
  - list storefront with generated covers and the Kesiv brand config;
  - announcement modal, recently viewed, recommendations;
  - instant accounts with self-hosted PoW;
  - order/card lookup by access code;
  - multi-field delivery with redeem URL and usage notes;
  - articles CMS and fixed pages;
  - chat `.txt` file messages;
  - after-sales (replace / refund record / reject / resolve) with auto-confirm;
  - staff card management (fingerprint find, void, replace, batches, expiry);
  - `/me` self-service including account deletion.
- **Reviews and fixes:** a payment audit and a security review of the above were done; all findings are fixed with tests:
  - replacement card ids are validated, and the staff actor is recorded on replacement;
  - a duplicate notify after a refund is acknowledged quietly;
  - delivered-order windows are backfilled in migration 0002;
  - refund is admin-only inside the service, and opening a ticket bumps the order version (auto-confirm race);
  - instant accounts have no email, and the per-network cap is 200/day with a PoW ramp;
  - lookup lockout is per `order_no:ip` plus a global per-order cap, and a correct code is never blocked;
  - markdown images are same-origin only;
  - card find is audited and limited to 30/h;
  - the 3rd replacement needs an admin;
  - account deletion redacts chat messages, deletes uploads and clears ticket text;
  - `APP_LOOKUP_KEY` is required in prod;
  - `test_message_rate_limit` is now deterministic (clock pinned).

### 2026-11-06: local dev environment
- `scripts/dev.sh` runs the whole stack in one command: Python 3.12 venv via uv, dev PG + Redis containers, migrate + seed, then API, delivery and mockpay with reload, and both Vite apps.
- Everything binds to 127.0.0.1. You open it through an SSH tunnel, see `docs/dev-setup.md`.
- `scripts/dev.sh test` is a shortcut for the backend checks plus the frontend lint, typecheck and tests.
- `e2e/smoke.py --dev` runs the full E2E against the dev stack; it passes.

### 2026-11-06: production deployment support
- Same images and base compose as the demo; `deploy/docker-compose.prod.yml` + `deploy/Caddyfile.prod` add the production edge: Cloudflare (proxied) -> `:8088` HTTPS with an Origin CA cert, Authenticated Origin Pulls required, real visitor IP from `CF-Connecting-IP` (Cloudflare ranges only), `/admin` and `/api/v1/admin/*` limited to `ADMIN_ALLOW_IPS`, no mockpay. ADR-020.
- `deploy/bootstrap.sh` has `MODE=prod` (real ZPay from an env file, `APP_ENV=prod`, secure cookies, admin-only credentials file).
- Seed production mode (`APP_SEED_DEMO=false`): tenant, one admin (`APP_SEED_ADMIN_EMAIL`), pages, tutorials, site settings and a disabled announcement; no demo users, products, cards or orders. Idempotent, never overwrites admin edits.
- `scripts/prod.sh`: sync, bootstrap, deploy, status, logs, backup (+ nightly cron, 14 generations) and read-only smoke checks. See `docs/production.md`.

### 2026-11-06: commerce v4 backend (branch `feat/v4-be`)
- Spec: [review-v4.md](review-v4.md); ADR-021; API in `api-contract.md` ("Commerce v4 additions").
- **Done (server side):**
  - Buyer-paid channel surcharge (ceil, default 30 permille for Alipay), order `subtotal/fee/fee_rate`, ledger `surcharge_revenue` and refund reversal.
  - Cart quote, combined checkout, checkout pay/cancel, checkout notify path sharing one settlement helper, checkout expiry, payables cap.
  - Buyer/staff cancel with gateway re-query first; staff close needs a reason.
  - Product "order information" popup config, `orders.buyer_input` (never audited), PATCH input, buyer chat message after payment.
  - Support welcome/quick questions in site settings, `GET /site/payment-channels`.
  - Staff `product_card` messages built by the server.
  - Markdown product descriptions (`description_html`), idempotent seed backfill, `POST /admin/content/images`.
  - Global per-IP rate limit middleware (default OFF, admin switch, fail open).
  - Tests: `backend/tests/test_commerce_v4.py` (27 tests). Legacy tests run with a 0 permille surcharge configured in the `env` fixture.
- **Follow-ups:** file a GitHub issue to encrypt `orders.buyer_input` at rest; payment-auditor and security-reviewer passes on `payments/settle.py`, `orders/cancel.py`, `orders/checkout.py`; reconcile ledger vs gateway for surcharge.

### 2026-11-06: v5 commerce backend (branch `feat/v5-be-com`)
- Promo codes (percent/fixed, limits under row lock, reserved/used/released lifecycle, largest-remainder allocation), reseller storefronts (host/header resolution in `app/core/storefront.py`, markup pricing, sign-up order, payouts, admin), ledger lines for discount/markup/sign-up/payout. Tests: `backend/tests/test_commerce_v5.py`; E2E `v5_commerce`.
- **Follow-ups:** payment-auditor pass; reseller custom domains slot into `storefront.candidate_slug`; refund after payout makes `reseller_payable` negative (clawback, no automation).

## Next

### v3 follow-up
1. [ ] Owner click-through of the v3 storefront on the demo; collect UX feedback.
2. [ ] Refund API integration (ZPay) so a refund moves money instead of only recording it; reconciliation flags refunded orders without a gateway refund.
3. [ ] Email verification before an address can be trusted (see Known issues).

### MVP-0 wrap-up
1. [ ] Owner click-through on the demo host, then collect UX feedback.

### M1: production MVP (6–8 weeks; exit gate = independent security review + restore drill)
1. [ ] Infra: measure SoftBank↔IIJ and CN→edge latency; WireGuard mesh; nftables; SSH over WireGuard only.
2. [ ] Real ZPay merchant account (¥88). Configure `APP_ZPAY_*` via SOPS. Reconciliation job. External alerting on `manual_review`, `payment.*` critical audits and breaker trips.
3. [ ] Staff TOTP + step-up for card import; admin served on an admin-only path (VPN or Cloudflare Access); email verification; canned replies.
4. [ ] OG share endpoint `/s/{id}` + `sitemap.xml`.
5. [ ] Private R2 bucket for uploads (proxied via the edge); separate media origin; server-side voice transcoding.
6. [ ] pgBackRest → US + R2; restic; automated monthly restore drill; key-compromise runbook.
7. [ ] Security review follow-ups:
   - L2: SSE re-auth on heartbeat.
   - L4: per-domain ask buckets + negative-cache invalidation.
   - L7: SCRAM verifiers in the migration.
   - Frontend Low items: touch targets, aria-labels, image dimensions, plural forms, `console.warn` lint.
8. [ ] Stock reservation at order creation, so the last card can't be sold twice into `manual_review`.
9. [ ] Independent pentest. **No real money before it passes.**

### Scheduled
- [ ] **2026-11-12:** raise `minimumReleaseAge` in `frontend/pnpm-workspace.yaml` to 10080 (7 days) and drop its `nosemgrep`.
- [ ] When an upstream `caddy:2.11-alpine` ships go-jose ≥ v4.1.6: remove the xcaddy stage in `deploy/web.Dockerfile`.

## Open questions for the owner
- [ ] **Legal name for `LICENSE`** (#40). It currently says `Kesiv`, taken from the repo's own
      branding, and `printCopyrightNotice({ owner: 'Kesiv' })` passes the same. Needs the exact
      legal name of the owning person or company.
- [ ] **Governing law and selling entity** (#40), blocking the ToS draft. The host is in Japan
      (IIJ), buyers are international, the owner's jurisdiction is unstated. This determines the
      Mainland China restriction, statutory withdrawal rights for digital goods, and refund terms.
      Anthropic's ToS text will **not** be copied; original text in a comparable structure instead.
      Needs a qualified lawyer before it governs real transactions.
- [x] ~~Approval to deploy `main` to production~~ — done; production is deployed per release with a
      pre-deploy backup and rollback images (see "Current state").
- [ ] Legal review of payments for mainland users (aggregator + later USDT).
- [ ] Which hostname of your domain to use for production. For HTTPS on the demo, point `demo.<domain>` at the demo host's IP.
- [ ] Chatwoot re-evaluation at M2: only if there are ≥3 agents, on a ≥4 GB server.

## Known issues
- Local dev Python is 3.10: Pillow there is capped at 12.3 (advisories fixed only in 13.0.0, which needs ≥3.11). CI and the images use 3.12 + Pillow 13.
- `filelock` (dev-tool transitive) advisories are advisory-only in CI.
- **Email ownership is unverified** until email verification lands (M1): anyone can set an unverified address on their account via `/me/credentials` or register. Conflicts use a generic message so addresses are not enumerable. Do not use email for account recovery or notifications of secrets yet.
- **Anonymization retains audit-log IPs** (and the anonymised order/ledger rows): account deletion redacts chat messages, deletes uploads and clears ticket text, but security audit rows keep IP addresses. The seeded privacy page says so.
- **No refund API:** refunds are recorded (order `refunded` + reversal ledger entries + audit) but the money is returned manually in the Alipay console.
- **runc 1.1 inside c4 (EOL):** the c4 LXD container runs Docker with runc 1.1 because host LXD 4.0 has an AppArmor limitation with newer runc. Upgrade host LXD to 5.21 and return to the default runc (`docs/production.md`).
- **No independent pentest/security review yet** (M1 exit gate, invariant 11). Production is live with real ZPay only under the owner's acceptance of that risk; keep order volume low until the review is done.

### v4 integration notes (2026-11-06)
- Migration 0003 backfill runs with `NO FORCE ROW LEVEL SECURITY` lifted on `orders` for the UPDATE only. With FORCE RLS even the table owner saw no rows, so the backfill silently updated nothing, and the later `SET NOT NULL` failed on existing data. The 0002 backfill had the same blind spot; it was harmless because production launched on v3.
- `scripts/dev.sh up` re-asserts the dev role passwords (`app_owner`, `app_api`, `app_delivery`) before migrating. Backend tests share the dev PG cluster and reset these cluster-wide roles to their test passwords.
- `e2e/smoke.py` gained a v4 section:
  - channel fee
  - cart quote
  - checkout paid in one payment
  - `pay_via_checkout`
  - buyer cancel and staff close
  - staff product card
  - global limiter, checking the exact 429 body

### v5 backend core (2026-11-06)
- Done: product archive/hard delete/restore/bulk; DB-backed categories with admin CRUD; settings sections + encrypted secrets (`APP_SETTINGS_KEY`, added to dev.sh and bootstrap.sh; prod.sh does not generate api.env); feature toggles; Turnstile; SMTP mailer, email codes, password reset, configurable email templates, order emails; Google sign-in; audit filters/CSV/retention; manual delivery ETA + overdue filter; tenant `defaults` applied to pending-order cap and timeout.
- Migration 0005 (`0005_v5_core_grants`): API may update its outbox rows; bounded `purge_audit_log()` function. Rebase note: the commerce agent may add its own 0005; renumber on merge.
- Next: frontend settings UI/consumers; production DNS/Turnstile hostnames; independent review (M1 gate) still open.
