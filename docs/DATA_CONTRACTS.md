# Project Exodus - Data Contracts

**Status:** Accepted -- Day-1 Architect Sign-Off (2026-12-28); build contract for Days 2-5.
**Contract version:** `1.0.0` (tracks `DeckPayload.schema_version` and `_ingest_manifest.json` `schema_version`).
**Scope:** Input CSV contracts and wart handling, the deterministic `demo` dataset, the canonical KPI dictionary, the `brand.yaml` schema, the versioned `DeckPayload`, and the 8-slide deck wireframe.

Related documents:

- [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) - end-to-end architecture, CLI flow, medallion layers, CI.
- [adr/001-dbt-engine.md](adr/001-dbt-engine.md) - `dbt-core` 1.x + `dbt-duckdb`, pure SQL, no Python models.
- [adr/002-pptx-engine.md](adr/002-pptx-engine.md) - `python-pptx` native objects + 300-DPI Matplotlib combo charts.
- [adr/003-narrative-byok-interface.md](adr/003-narrative-byok-interface.md) - `NarrativeEngine`, rules default, BYOK LLM adapter.
- [../README.md](../README.md) - quickstart and project overview.

Conventions used below:

- `<clients_root>` resolves from `--clients-root`, then `EXODUS_CLIENTS_ROOT`, then the default `./clients`. Real clients belong in an external path or a gitignored `./clients_local/`; only the synthetic `demo` client may live in Git.
- "Ingest" means the pre-dbt Python layer in `src/exodus/ingest/`. "Staging", "intermediate", and "marts" mean dbt models (pure SQL, `dbt-core` 1.x + `dbt-duckdb`).
- Monetary values are in the client `currency` (no FX conversion in the MVP). Ratios are stored as decimals (`0.098`) and formatted as percentages only at render time.
- Severity words follow dbt: `warn` keeps the build green and surfaces on Slide 8; `error` fails `dbt build` and blocks rendering.

---

## Table of Contents

1. [Input CSV Contracts and Wart Handling](#1-input-csv-contracts-and-wart-handling)
2. [Deterministic 12-Month Synthetic Dataset (`demo`)](#2-deterministic-12-month-synthetic-dataset-demo)
3. [Canonical KPI Dictionary and Reconciliation Math](#3-canonical-kpi-dictionary-and-reconciliation-math)
4. [`brand.yaml` Schema Contract](#4-brandyaml-schema-contract)
5. [Versioned `DeckPayload` Contract (`1.0.0`)](#5-versioned-deckpayload-contract-100)
6. [8-Slide Monthly Agency Deck Wireframe Contract](#6-8-slide-monthly-agency-deck-wireframe-contract)

---

## 1. Input CSV Contracts and Wart Handling

### 1.0 Per-Client Workspace and Layer Responsibilities

```text
<clients_root>/<client_slug>/
  brand.yaml
  raw/shopify_orders.csv
  raw/meta_ads.csv
  raw/google_ads.csv
  seeds/campaign_utm_map.csv
  warehouse/<client_slug>.duckdb        # exactly one DuckDB file per client
  parquet/raw/                          # canonical raw Parquet + _ingest_manifest.json
  parquet/marts/                        # exported mart tables
  output/deck_payload_<YYYY-MM>.json
  output/<client_slug>_<YYYY-MM>.pptx
  output/slides/                        # QA PNGs (LibreOffice -> pdftoppm -png -r 150)
```

| Concern | Layer | Rationale |
| :--- | :--- | :--- |
| Header-row detection, dynamic currency header, summary-row stripping, `_source_row_num`, email hashing, column allowlisting | Ingest (Python) | Structural warts that SQL `read_csv` cannot handle portably; PII must never reach Parquet. |
| Lossless landing | Ingest writes `parquet/raw/<source>.parquet` with all contract values as `VARCHAR` plus typed metadata columns | Raw layer stays faithful to the file; every typed coercion is visible and testable in SQL. |
| Typed coercion (`--` sentinel, money, percent, integer, timestamp, timezone) | Staging SQL via `sql_compat.sql` macros (`parse_money`, `parse_pct`, `parse_int`, `to_reporting_tz`, `url_decode_compat`, `safe_divide`) | Single portable seam for a Phase-2 BigQuery adapter. |
| Forward-fill, exclusion rules, UTM canonicalization, attribution, allocation | Staging / intermediate SQL | Business logic belongs in dbt with tests. |

Raw views (`raw_shopify_orders`, `raw_meta_ads`, `raw_google_ads`, `raw_campaign_utm_map`) are thin `select *` wrappers over `{{ client_parquet_source('<name>') }}`, which resolves to `<clients_root>/<client_slug>/parquet/raw/<name>.parquet` using the dbt vars `exodus_clients_root` and `exodus_client_slug`.

Ingest uses a strict **column allowlist**: only the columns in the contracts below are retained. Any other column (for example `Billing Name`, `Shipping Address1`, `Phone`, `Notes`) is dropped before Parquet is written and listed by header name in `_ingest_manifest.json` `dropped_columns`.

Global parsing rules (all sources):

- Encoding: UTF-8 with or without BOM. The BOM is stripped before header matching. Google Ads UTF-16LE tab-separated exports are detected by BOM and decoded; any other encoding fails with `EXO-ING-ENCODING`.
- Header names are matched after trimming whitespace; matching is case-sensitive against the contract except where a regex is specified.
- Locale: `.` decimal separator and `,` thousands separator. A money cell matching `^\d{1,3}(\.\d{3})+,\d{2}$` (European style) fails with `EXO-ING-LOCALE`.
- Missing required column: fail with `EXO-ING-MISSING-COLUMN` naming the column. Extra columns: dropped and logged, never fatal.

### 1.1 Shopify Orders CSV (`raw/shopify_orders.csv`)

**Shape:** one row per line item. Order-level fields (financials, status, timestamps) are populated **only on the first row of each order** and blank on subsequent line-item rows. Email is present on every row in native Shopify exports but the contract tolerates row-1-only email.

| Source header | Canonical raw column | Staged type | Required | Row scope | Rule |
| :--- | :--- | :--- | :--- | :--- | :--- |
| *(none - generated)* | `_source_row_num` | `BIGINT` | Yes | Every row | 1-based index of the data row after the header, assigned by ingest before any filtering. Sole ordering key for forward-fill. |
| `Name` | `order_name` | `VARCHAR` | Yes | Every row | Display order number, e.g. `#SB1042`. |
| `Id` | `order_id` | `VARCHAR` | No | Every row | Numeric Shopify order id. If the column is absent, ingest sets `order_id = order_name` and records `order_id_fallback: true` in the manifest. |
| `Email` | `customer_key` | `VARCHAR(64)` | Yes | Row 1 (min) | Hashed **in ingest**: `sha256_hex(salt + lower(trim(email)))`. Raw email is never written to Parquet, DuckDB, marts, payloads, or logs. Blank email yields `NULL`. Salt comes from the env var named in `brand.yaml` `privacy.customer_salt_env`; empty salt for `demo`. |
| `Financial Status` | `financial_status` | `VARCHAR` | Yes | Row 1 only | Lowercased. Accepted values: `paid`, `partially_paid`, `partially_refunded`, `refunded`, `pending`, `voided`. Any other value is an `accepted_values` test **error**. |
| `Created at` | `created_at_raw` | `TIMESTAMPTZ` -> local `TIMESTAMP` | Yes | Row 1 only | Format `YYYY-MM-DD HH:MM:SS +/-HHMM` (e.g. `2026-11-27 09:14:03 -0500`). Parsed with offset, converted to `reporting_timezone`; yields `order_ts_local`, `order_date`, `report_month` (`YYYY-MM`). |
| `Currency` | `order_currency` | `VARCHAR(3)` | No | Row 1 only | If present, must equal `brand.yaml` `currency` (test **error**). |
| `Subtotal` | `subtotal` | `DECIMAL(18,2)` | Yes | Row 1 only | Line items after all discounts, before shipping and taxes. |
| `Shipping` | `shipping` | `DECIMAL(18,2)` | Yes | Row 1 only | Excluded from every sales KPI. |
| `Taxes` | `taxes` | `DECIMAL(18,2)` | Yes | Row 1 only | Excluded from every sales KPI. |
| `Total` | `total` | `DECIMAL(18,2)` | Yes | Row 1 only | `subtotal + shipping + taxes` (+-0.01 tolerance, test **warn**). |
| `Discount Code` | `discount_code` | `VARCHAR` | No | Row 1 only | Uppercased, trimmed; blank -> `NULL`. Drives Discounted vs Full-Price AOV. |
| `Discount Amount` | `discount_amount` | `DECIMAL(18,2)` | Yes | Row 1 only | Total order discount (line-specific + order-level). Blank on row 1 -> `0.00`. |
| `Refunded Amount` | `refunded_amount` | `DECIMAL(18,2)` | Yes | Row 1 only | Cumulative refunds as of export time. Blank -> `0.00`. Must satisfy `refunded_amount <= total` (test **error**). |
| `Lineitem quantity` | `lineitem_quantity` | `INTEGER` | Yes | Every row | `>= 1` (test **error**). |
| `Lineitem name` | `lineitem_name` | `VARCHAR` | Yes | Every row | Product title. |
| `Lineitem price` | `lineitem_price` | `DECIMAL(18,2)` | Yes | Every row | Unit price before discounts. |
| `Lineitem discount` | `lineitem_discount` | `DECIMAL(18,2)` | No | Every row | Line-specific discount for the whole line (not per unit). Blank -> `0.00`. |
| `Lineitem sku` | `lineitem_sku` | `VARCHAR` | Yes | Every row | Uppercased, trimmed; blank -> `UNKNOWN-SKU` (test **warn** if any). |
| `Landing Site` | `landing_site_raw` | `VARCHAR` | No | Row 1 only | Raw landing path or URL with UTM query string. Parsed in staging (see 1.1.3). |
| `Cancelled at` | `cancelled_at_raw` | `TIMESTAMPTZ` | No | Row 1 only | Informational only; exclusion is driven by `financial_status`. |

Ingest also appends `_source_file_sha256` and `_ingested_at` (UTC ISO-8601) to every row.

#### 1.1.1 Forward-Fill of Row-1-Only Financials

`stg_shopify_order_items` (one row per line item) forward-fills order-level fields within `order_id`, ordered strictly by `_source_row_num`:

```sql
select
    r._source_row_num,
    r.order_id,
    r.order_name,
    first_value(r.customer_key     ignore nulls) over w as customer_key,
    first_value(r.financial_status ignore nulls) over w as financial_status,
    first_value(r.created_at_raw   ignore nulls) over w as created_at_raw,
    first_value(r.subtotal         ignore nulls) over w as subtotal_raw,
    first_value(r.discount_amount  ignore nulls) over w as discount_amount_raw,
    first_value(r.refunded_amount  ignore nulls) over w as refunded_amount_raw,
    first_value(r.landing_site_raw ignore nulls) over w as landing_site_raw,
    r.lineitem_sku, r.lineitem_quantity, r.lineitem_price, r.lineitem_discount
from {{ ref('raw_shopify_orders') }} as r
window w as (
    partition by r.order_id
    order by r._source_row_num
    rows between unbounded preceding and unbounded following
)
```

Blank strings are converted to `NULL` (`nullif(trim(x), '')`) before the window so `ignore nulls` works. `stg_shopify_orders` (one row per order) selects the row with `min(_source_row_num)` per `order_id`.

Contract tests on the forward-fill:

- `unique` + `not_null` on `stg_shopify_orders.order_id` (**error**).
- **Row-1 contract:** order-level fields are non-null on the first row of each order (**warn**; forward-fill tolerates late population).
- **Conflict check:** count of distinct non-null `subtotal` values per `order_id` must be `<= 1` (**error**; detects two orders sharing an id or a corrupted export).

#### 1.1.2 Valid-Order and Exclusion Rules

| `financial_status` | `is_valid_order` | Counted in sales KPIs | Notes |
| :--- | :--- | :--- | :--- |
| `paid` | true | Yes | |
| `partially_paid` | true | Yes | |
| `partially_refunded` | true | Yes | Refund flows into `refunded_amount`. |
| `refunded` | true | Yes | Fully refunded orders stay in the cohort; Net Sales nets them to zero. |
| `pending` | false | No | Not yet captured; excluded everywhere including CAC and new-customer logic. |
| `voided` | false | No | Authorization voided; excluded everywhere. |

Excluded orders are retained in staging with `is_valid_order = false` so Slide 8 can report exclusion counts.

#### 1.1.3 `Landing Site` UTM Parsing and Canonicalization

Observed messy inputs (all planted in the demo dataset):

| Example `Landing Site` value | Wart |
| :--- | :--- |
| `/products/vitamin-c-glow-serum?utm_source=facebook&utm_medium=paid_social&utm_campaign=bfcm_serum_launch` | Clean |
| `/?UTM_Source=Google&UTM_Medium=CPC&utm_campaign=SB_NonBrand_Search_Serum` | Mixed-case keys and values |
| `/collections/all?utm_source=ig&utm_medium=Paid%20Social&utm_campaign=BFCM%20Serum%20Launch` | URL-encoded spaces, alias source |
| `https://solsticebotanics.example/?utm_source=fb&utm_campaign=Holiday+2025+%7C+Gift+Kits` | Absolute URL, `+` spaces, encoded pipe, missing medium |
| `/?utm_campaign=sb_pmax_allproducts%2520` | Double-encoded (`%2520`), trailing space |
| `/pages/about` | No query string |
| *(blank)* | Null |

Canonicalization algorithm (staging, macro `parse_utm(landing_site_raw, key)`):

1. Take the substring after the first `?`; drop any `#fragment`.
2. Split on `&`, then on the first `=`; lowercase and trim **keys**.
3. Decode values with `url_decode_compat` (treat `+` as space). If the decoded value still contains `%25` or `%2` followed by a hex digit, decode once more (max two passes).
4. Normalize values: `lower(trim(v))`, then `regexp_replace(v, '[^a-z0-9]+', '_', 'g')`, then strip leading/trailing `_`. Empty -> `NULL`.
5. Apply alias maps:
   - `utm_source_norm`: `facebook`, `fb`, `ig`, `instagram`, `meta` -> `meta`; `google`, `adwords`, `gads`, `youtube` -> `google`; otherwise the normalized value.
   - `utm_medium_norm`: `cpc`, `ppc`, `paid_search`, `paidsearch`, `sem` -> `cpc`; `paid_social`, `paidsocial`, `social_paid`, `cpm` -> `paid_social`; otherwise the normalized value.
   - `utm_campaign_norm`: no alias map; resolved through `campaign_utm_map.csv` (section 1.4).
6. Emit `utm_source_norm`, `utm_medium_norm`, `utm_campaign_norm`, and `has_utm` (any of the three non-null).

#### 1.1.4 Order-Date Cohort Refund Basis

`Refunded Amount` is a cumulative snapshot on the order row. Exodus attributes refunds to the **order's `report_month` (order-date cohort)**, not to the refund-processed date (Shopify Analytics basis). Consequences, all footnoted on Slides 3 and 7 (text in section 3.2):

- A prior month can restate upward when late refunds arrive in a later export.
- Net Sales will not match Shopify Analytics "Net sales" for the same month.
- Line-level refunds are not exposed by the export; `int_product_performance` allocates order `refunded_amount` to line items in proportion to `line_item_net` (section 3.3). The SKU refund view is therefore an allocation, stated in the Slide 7 footnote.

### 1.2 Meta Ads CSV (`raw/meta_ads.csv`)

**Shape:** one row per campaign per day (MVP requires daily breakdown: `Reporting starts == Reporting ends`).

| Source header | Canonical raw column | Staged type | Required | Rule |
| :--- | :--- | :--- | :--- | :--- |
| *(generated)* | `_source_row_num` | `BIGINT` | Yes | As Shopify. |
| `Reporting starts` | `reporting_starts` | `DATE` | Yes | ISO `YYYY-MM-DD` only. |
| `Reporting ends` | `reporting_ends` | `DATE` | Yes | Must equal `reporting_starts` (see multi-day handling). |
| `Campaign name` | `campaign_name` | `VARCHAR` | Yes | Trimmed; display only, never a join key. |
| `Campaign ID` | `campaign_id` | `VARCHAR` | Yes | Digits only after trim; blank rows are summary rows and are filtered. |
| `Attribution setting` | `attribution_setting` | `VARCHAR` | No | Expected `7-day click or 1-day view`; any other value is recorded in the manifest and surfaced as a Slide 4 footnote variant. |
| Regex `^Amount spent \(([A-Z]{3})\)$` | `amount_spent_raw` + `account_currency` | `DECIMAL(18,2)` + `VARCHAR(3)` | Yes | See dynamic currency header below. |
| `Impressions` | `impressions` | `BIGINT` | Yes | `--` -> `NULL`; commas stripped. |
| `Reach` | `reach` | `BIGINT` | No | `--` -> `NULL`. |
| `Link clicks` | `link_clicks` | `BIGINT` | Yes | `--` -> `NULL`. |
| `Purchases` | `purchases` | `DECIMAL(18,2)` | Yes | `--` -> `NULL`; fractional allowed (modeled conversions). |
| `Purchase conversion value` | `purchase_conversion_value` | `DECIMAL(18,2)` | Yes | Platform-attributed revenue; `--` -> `NULL`. |
| `Purchase ROAS (return on ad spend)` | *(dropped)* | - | No | Recomputed from canonical fields; never trusted from the export. |
| `CTR (link click-through rate)`, `CPC (cost per link click) (<CUR>)` | *(dropped)* | - | No | Recomputed in marts. |

**Dynamic currency header.** Ingest scans headers with `^Amount spent \(([A-Z]{3})\)$`:

- Exactly one match is required (`EXO-ING-META-CURRENCY` on zero or multiple).
- The column is renamed to `amount_spent_raw`; capture group 1 is written to a constant column `account_currency` and to the manifest `meta.detected_currency`.
- `account_currency` must equal `brand.yaml` `currency` (ingest **error**; no FX in the MVP).

**Sentinel and numeric coercion** (staging macros):

| Raw cell | Result |
| :--- | :--- |
| `--`, `-`, blank | `NULL` |
| `1,234` | `1234` |
| `$1,234.56`, `1234.56 USD` | `1234.56` (strip `[^0-9.\-]` after sentinel check) |
| Negative spend | Test **error** (`< 0`) |

Metric semantics: `NULL` spend on a delivered row is a test **error**; `NULL` impressions/clicks/purchases on a zero-spend row is treated as `0` in marts (`coalesce` documented per column) and counted in the DQ scorecard as `meta_sentinel_cells`.

**Defensive summary-row filtering** (ingest, counted in manifest `rows_filtered.summary`):

- `Campaign ID` blank after trim, **or**
- `Campaign name` matches `^(Total|Results from)\b` (case-insensitive), **or**
- `Reporting starts` blank.

A dbt backstop test asserts zero rows in `stg_meta_ads` with blank `campaign_id` (**error**).

**Multi-day ranges.** If any retained row has `reporting_starts <> reporting_ends`, ingest fails with `EXO-ING-META-RANGE` and instructs the operator to re-export with the Day breakdown. Proration is a Phase-2 option, deliberately not implemented because it fabricates daily variance that the DoD spend tests would then judge.

**Over-attribution note.** Meta's default `7-day click or 1-day view` window credits purchases also credited by Google and by organic traffic. `purchase_conversion_value` is therefore reported as **Platform Revenue** and is never summed into Net Sales. The cross-channel excess is measured by the Overlap Ratio (section 3) and footnoted on Slide 4.

**Grain test:** `unique` on `(channel, date, campaign_id)` in `stg_meta_ads` (**error**).

### 1.3 Google Ads CSV (`raw/google_ads.csv`)

**Shape:** two metadata preamble lines, then the header row, then one row per campaign per day, then one or more `Total:` summary rows.

Exact preamble example (demo full-window export):

```text
Campaign performance report
"December 1, 2025 - November 30, 2026"
Day,Campaign ID,Campaign,Campaign type,Currency code,Cost,Impressions,Clicks,CTR,Conversions,Conv. value,Conv. rate
2026-11-27,21000000002,SB_NonBrand_Search_Serum,Search,USD,"$1,284.17","48,212","2,031",4.21%,96.40,"$7,912.55",4.75%
...
Total: Campaigns,--,--,--,USD,"$406,118.20","9,812,004","301,447",3.07%,"14,906.10","$1,871,330.42",4.94%
Total: Account,--,--,--,USD,"$406,118.20","9,812,004","301,447",3.07%,"14,906.10","$1,871,330.42",4.94%
```

**Header-row scanner algorithm** (ingest, `src/exodus/ingest/google.py`):

1. Decode the file (UTF-8/UTF-8-BOM, or UTF-16LE TSV by BOM); sniff the delimiter from `,` and `\t`.
2. Parse the first `max_scan_lines = 20` lines with the `csv` module (quote-aware).
3. The header row is the **first** line whose trimmed cells contain an exact `"Campaign"` cell **and** an exact `"Day"` cell. Record its 0-based index as `header_row_index` (demo: `2`).
4. Lines before the header are preamble: line 0 is stored as `report_title`; any line matching a date range `^"?[A-Z][a-z]+ \d{1,2}, \d{4} - [A-Z][a-z]+ \d{1,2}, \d{4}"?$` is parsed into `preamble_date_range`.
5. If no header is found within 20 lines, fail with `EXO-ING-GOOGLE-HEADER`.
6. `_source_row_num` counts data rows after the header (1-based).

**Column contract:**

| Source header | Canonical raw column | Staged type | Required | Rule |
| :--- | :--- | :--- | :--- | :--- |
| `Day` | `day` | `DATE` | Yes | ISO `YYYY-MM-DD`; `%b %d, %Y` (e.g. `Nov 27, 2026`) also accepted. |
| `Campaign ID` | `campaign_id` | `VARCHAR` | Yes | Digits only. |
| `Campaign` | `campaign_name` | `VARCHAR` | Yes | Display only, never a join key. |
| `Campaign type` | `campaign_type` | `VARCHAR` | Yes | `Search`, `Shopping`, `Performance Max` (others -> segment `Other`, test **warn**). |
| `Currency code` | `currency_code` | `VARCHAR(3)` | No | Must equal `brand.yaml` `currency` if present (ingest **error**). |
| `Cost` | `cost` | `DECIMAL(18,2)` | Yes | Strip currency symbols (`$`, `US$`), ISO codes, and thousands commas. |
| `Impressions` | `impressions` | `BIGINT` | Yes | Strip commas. |
| `Clicks` | `clicks` | `BIGINT` | Yes | Strip commas. |
| `CTR` | *(dropped)* | - | No | Recomputed; parsed only for a +-0.1 pp consistency test (**warn**). |
| `Conversions` | `conversions` | `DECIMAL(18,2)` | Yes | Fractional allowed; strip commas. |
| `Conv. value` | `conv_value` | `DECIMAL(18,2)` | Yes | Platform-attributed revenue; strip currency and commas. |
| `Conv. rate` | *(dropped)* | - | No | Recomputed. |

**Value stripping rules** (`parse_money`, `parse_pct`, `parse_int`): `--` or blank -> `NULL`; remove `$`, `US$`, `USD`, whitespace, and `,`; percentages `"4.21%"` -> `0.0421`; any residue that is not a valid number fails the staging `not_null`-after-cast test (**error**).

**`Total:` summary-row stripping** (ingest, counted in manifest `rows_filtered.summary`): drop any row whose first or second cell matches `^\s*Total:` case-insensitively. This covers `Total:`, `Total: Campaigns`, `Total: Account`, and localized variants such as `Total: Search campaigns`. A dbt backstop asserts no staged row has a non-numeric `campaign_id` (**error**).

**Segmentation into `Brand`, `Non-Brand`, `Shopping`, `PMax`** (`stg_google_ads.segment`):

1. If `campaign_utm_map.csv` has a row for `(google, campaign_id)` with non-blank `segment`, use it (explicit override wins).
2. Else `Campaign type = Performance Max` -> `PMax`.
3. Else `Campaign type = Shopping` -> `Shopping`.
4. Else `Campaign type = Search` and normalized campaign name contains any `brand.yaml` `attribution.brand_terms` token -> `Brand`; otherwise `Non-Brand`.
5. Else `Other`.

**Grain test:** `unique` on `(channel, date, campaign_id)` in `stg_google_ads` (**error**).

### 1.4 Campaign-to-UTM Mapping Seed (`seeds/campaign_utm_map.csv`)

Per-client file (not a global dbt seed); ingest lands it as `parquet/raw/campaign_utm_map.parquet` so it flows through `raw_campaign_utm_map` like every other client source.

| Column | Type | Required | Rule |
| :--- | :--- | :--- | :--- |
| `channel` | `VARCHAR` | Yes | `meta` or `google`. |
| `platform_campaign_id` | `VARCHAR` | Yes | Must exist in the matching staged platform table (relationship test **warn**: mapped-but-inactive campaigns are allowed). |
| `platform_campaign_name` | `VARCHAR` | Yes | Human reference only; never a join key. |
| `utm_source_norm` | `VARCHAR` | Yes | Already canonical (`meta`, `google`). |
| `utm_medium_norm` | `VARCHAR` | Yes | Already canonical (`paid_social`, `cpc`). |
| `utm_campaign_norm` | `VARCHAR` | Yes | Canonical per 1.1.3 step 4. `unique` on `(channel, utm_campaign_norm)` (**error**). |
| `segment` | `VARCHAR` | No | Google: `Brand`, `Non-Brand`, `Shopping`, `PMax`; Meta: `Prospecting`, `Retargeting`, `Seasonal`. |
| `notes` | `VARCHAR` | No | Free text (e.g. "UTM renamed mid-flight"). |

Matching rules (`int_orders_attributed`):

- Both sides are compared after `lower(trim(url_decode_compat(x)))` and the step-4 normalization, so a seed authored with spaces or capitals still matches.
- Join key: `(utm_source_norm, utm_campaign_norm)`; `utm_medium_norm` is validated but not required for the match (medium is the most frequently missing UTM).
- Fallbacks, in order:

| Condition | `attributed_channel` | `platform_campaign_id` |
| :--- | :--- | :--- |
| Seed match | seed `channel` | seed `platform_campaign_id` |
| `utm_source_norm in ('meta','google')` but no seed match | that channel | `unmapped` |
| `has_utm` but other source (e.g. `klaviyo`) | `other_utm` | `unmapped` |
| No UTM at all (`has_utm = false`, including null `Landing Site`) | `direct_or_organic` | `NULL` |

`unmapped_revenue_share = safe_divide(net sales with platform_campaign_id = 'unmapped', net_sales)` is a DQ check (**warn** above `dq_unmapped_share_warn`, default `0.15`).

Note: UTM attribution is last-click Shopify truth used only for campaign-level diagnostics on Slides 5 and 6. Channel-level efficiency on Slides 3 and 4 uses Blended MER (Shopify Net Sales over total spend) and Platform ROAS, never UTM-attributed revenue.

### 1.5 `_ingest_manifest.json` Contract

Written atomically (temp file + rename) to `parquet/raw/_ingest_manifest.json` after all sources land. Its SHA-256 is carried into `DeckPayload.source_manifest_ref`.

```json
{
  "schema_version": "1.0.0",
  "client_slug": "demo",
  "ingested_at": "2026-12-01T14:00:00Z",
  "exodus_version": "0.1.0",
  "reporting_timezone": "America/New_York",
  "brand_currency": "USD",
  "sources": {
    "shopify_orders": {
      "path": "raw/shopify_orders.csv",
      "sha256": "<64-hex>",
      "encoding": "utf-8",
      "header_row_index": 0,
      "rows_read": 118904,
      "rows_filtered": { "summary": 0, "blank": 0 },
      "rows_emitted": 118904,
      "order_id_fallback": false,
      "dropped_columns": ["Billing Name", "Shipping Address1", "Phone"],
      "output": "parquet/raw/shopify_orders.parquet"
    },
    "meta_ads": {
      "path": "raw/meta_ads.csv",
      "sha256": "<64-hex>",
      "encoding": "utf-8",
      "header_row_index": 0,
      "detected_currency": "USD",
      "attribution_settings": ["7-day click or 1-day view"],
      "rows_read": 1704,
      "rows_filtered": { "summary": 1, "blank": 0 },
      "rows_emitted": 1703,
      "dropped_columns": ["Purchase ROAS (return on ad spend)"],
      "output": "parquet/raw/meta_ads.parquet"
    },
    "google_ads": {
      "path": "raw/google_ads.csv",
      "sha256": "<64-hex>",
      "encoding": "utf-8-sig",
      "header_row_index": 2,
      "report_title": "Campaign performance report",
      "preamble_date_range": { "start": "2025-12-01", "end": "2026-11-30" },
      "rows_read": 1827,
      "rows_filtered": { "summary": 2, "blank": 0 },
      "rows_emitted": 1825,
      "dropped_columns": ["CTR", "Conv. rate"],
      "output": "parquet/raw/google_ads.parquet"
    },
    "campaign_utm_map": {
      "path": "seeds/campaign_utm_map.csv",
      "sha256": "<64-hex>",
      "rows_read": 10,
      "rows_emitted": 10,
      "output": "parquet/raw/campaign_utm_map.parquet"
    }
  },
  "warnings": []
}
```

Validation (Pydantic v2 `IngestManifest`): `schema_version` semver; `client_slug` matches `^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$`; every `sha256` matches `^[0-9a-f]{64}$`; `rows_emitted == rows_read - sum(rows_filtered)`; `header_row_index >= 0`; `detected_currency` matches `^[A-Z]{3}$`. Row counts above are illustrative.

Ingest error codes:

| Code | Trigger |
| :--- | :--- |
| `EXO-ING-ENCODING` | Unsupported encoding. |
| `EXO-ING-LOCALE` | Comma-decimal money values detected. |
| `EXO-ING-MISSING-COLUMN` | Required contract column absent. |
| `EXO-ING-META-CURRENCY` | Zero or multiple `Amount spent (XXX)` headers, or currency differs from `brand.yaml`. |
| `EXO-ING-META-RANGE` | Non-daily Meta rows. |
| `EXO-ING-GOOGLE-HEADER` | No `Campaign` + `Day` header within 20 lines. |
| `EXO-ING-CURRENCY` | Shopify or Google currency differs from `brand.yaml`. |

---

## 2. Deterministic 12-Month Synthetic Dataset (`demo`)

### 2.1 Identity and Determinism

| Parameter | Value |
| :--- | :--- |
| `client_slug` | `demo` |
| Brand (fictional DTC skincare) | `Solstice Botanics` |
| White-label agency (fictional) | `Northstar Growth Studio` |
| Currency | `USD` |
| Reporting timezone | `America/New_York` |
| Window | `2025-12` .. `2026-11` (2025-12-01 to 2026-11-30 local) |
| Flagship month | `2026-11` (MoM comparison `2026-10`) |
| PRNG seed | `20261101` |

Command: `exodus generate-demo --clients-root ./clients` (seed fixed at `20261101`; `--seed` exists for experiments only). Output: `clients/demo/{brand.yaml, raw/*.csv, seeds/campaign_utm_map.csv}`.

Determinism rules:

- `numpy.random.Generator(PCG64)` with `SeedSequence(20261101).spawn(4)` giving independent streams for `customers`, `orders`, `meta`, `google`, so changing one source never perturbs another.
- No wall-clock reads; all timestamps derive from the window. CSVs are written with LF endings and fixed column order.
- A golden test asserts SHA-256 checksums of the three generated CSVs; NumPy is pinned through `uv.lock` so stream drift is caught as a test failure, not a silent data change.
- Synthetic customer emails use the reserved `example.com` domain (`customer_<6-digit>@example.com`) and are hashed at ingest like real data. No names, addresses, or phone numbers are generated.

### 2.2 SKU Catalog

Gross margin is modeled at a blended `60%` (`brand.yaml` `targets.gross_margin_pct: 0.60`).

| SKU | Product | Unit price (USD) | Mix weight | Notes |
| :--- | :--- | ---: | ---: | :--- |
| `SB-SERUM-01` | Vitamin C Glow Serum | 48.00 | 0.24 | Hero SKU; batch-defect anomaly in 2026-11. |
| `SB-CLNSR-01` | Gentle Botanical Cleanser | 26.00 | 0.16 | |
| `SB-MOIST-01` | Daily Barrier Moisturizer | 38.00 | 0.15 | |
| `SB-SPF-01` | Mineral Sunscreen SPF 30 | 32.00 | 0.11 | Summer weight x1.6 (Jun-Aug). |
| `SB-EYE-01` | Peptide Eye Cream | 42.00 | 0.09 | |
| `SB-OIL-01` | Rosehip Facial Oil | 36.00 | 0.08 | |
| `SB-MASK-01` | Clay Detox Mask | 29.00 | 0.07 | |
| `SB-KIT-01` | Ritual Starter Kit | 89.00 | 0.06 | Holiday weight x2.5 (Dec, Nov). |
| `SB-LIP-01` | Botanical Lip Balm Trio | 18.00 | 0.04 | Common add-on line item. |

Basket model: 1 line item (62%), 2 (27%), 3+ (11%); quantity 1 (88%), 2 (10%), 3 (2%).

### 2.3 Campaign Rosters

Meta (attribution setting `7-day click or 1-day view`):

| Campaign ID | Campaign name | Active | Seed `utm_campaign_norm` | Segment |
| :--- | :--- | :--- | :--- | :--- |
| `120210000000000101` | `SB - Prospecting - Advantage+ Shopping` | Full window | `sb_meta_asc_prospecting` | Prospecting |
| `120210000000000102` | `SB - Prospecting - UGC Serum` | Full window | `sb_meta_ugc_serum` | Prospecting |
| `120210000000000103` | `SB - Retargeting - DPA 30d` | Full window | `sb_meta_dpa_30d` | Retargeting |
| `120210000000000104` | `Holiday 2025 - Gift Kits` | 2025-12 only | `holiday_2025_gift_kits` | Seasonal |
| `120210000000000105` | `BFCM 2026 - Serum Launch` | 2026-11-13 .. 2026-11-30 | `bfcm_serum_launch` | Seasonal |

Google:

| Campaign ID | Campaign | Campaign type | Seed `utm_campaign_norm` | Segment |
| :--- | :--- | :--- | :--- | :--- |
| `21000000001` | `SB_Brand_Search_Exact` | Search | `sb_brand_search_exact` | Brand |
| `21000000002` | `SB_NonBrand_Search_Serum` | Search | `sb_nonbrand_search_serum` | Non-Brand |
| `21000000003` | `SB_NonBrand_Search_Skincare` | Search | `sb_nonbrand_skincare` | Non-Brand |
| `21000000004` | `SB_Shopping_Standard` | Shopping | `sb_shopping_standard` | Shopping |
| `21000000005` | `SB_PMax_AllProducts` | Performance Max | `sb_pmax_allproducts` | PMax |

### 2.4 Seasonal Cadence and Calibration Bands

Index `1.00` = `2026-10`. Values are generator **targets**; `tests/test_generator.py` asserts each month lands within the stated tolerance after the full ingest + dbt pipeline.

| Month | Order index | Valid orders (+-5%) | Total ad spend (+-3%) | Overlap Ratio band | Narrative driver |
| :--- | ---: | ---: | ---: | :--- | :--- |
| `2025-12` | 1.38 | ~3,610 | ~$78,000 | 1.30-1.45 | Holiday gifting; Cyber Monday 2025 lands on 2025-12-01; Gift Kits campaign. |
| `2026-01` | 0.92 | ~2,410 | ~$50,000 | 1.20-1.40 | New-year routine reset. |
| `2026-02` | 0.88 | ~2,300 | ~$48,000 | 1.20-1.40 | Valentine's mini-promo (`GLOW15`). |
| `2026-03` | 0.95 | ~2,490 | ~$50,500 | 1.20-1.40 | |
| `2026-04` | 0.97 | ~2,540 | ~$51,000 | 1.20-1.40 | |
| `2026-05` | 0.98 | ~2,570 | ~$51,500 | 1.20-1.40 | Mother's Day promo (`MOM20`). |
| `2026-06` | 0.78 | ~2,040 | ~$44,000 | 1.20-1.40 | Summer dip begins; SPF weight up. |
| `2026-07` | 0.70 | ~1,830 | ~$40,000 | 1.20-1.40 | Summer trough. |
| `2026-08` | 0.74 | ~1,940 | ~$42,000 | 1.20-1.40 | |
| `2026-09` | 0.90 | ~2,360 | ~$48,000 | 1.20-1.40 | Back-to-routine. |
| `2026-10` | 1.00 | ~2,618 | ~$52,600 | 1.28-1.34 | Comparison month (refund ~4.2%). |
| `2026-11` | 1.57 | ~4,112 | ~$92,400 | 1.58-1.66 | BFCM (Thanksgiving 2026-11-26, Black Friday 2026-11-27, Cyber Monday 2026-11-30) + serum refund spike. |

Daily spend ramps over 2026-11-20 .. 2026-11-27 in steps below +40% day-over-day so the `+-50%` DoD spend test does **not** fire; the only planted `warn` findings in the flagship month are the two listed in 2.6.

### 2.5 Planted Real-World CSV Warts

| ID | Source | Wart | Planted volume / location | Handled by | Verified by |
| :--- | :--- | :--- | :--- | :--- | :--- |
| W01 | Shopify | Row-1-only order financials on multi-line-item orders | ~38% of orders have 2+ line items | Staging forward-fill (1.1.1) | Row-1 contract + line-item reconciliation test |
| W02 | Shopify | `voided` orders | ~0.8% of orders per month | `is_valid_order = false` | Exclusion count on Slide 8 |
| W03 | Shopify | `pending` orders | ~0.5% of orders, concentrated in the last 3 days of each month | `is_valid_order = false` | Exclusion count on Slide 8 |
| W04 | Shopify | `Created at` with offsets `-0500` and `-0400` (DST) plus ~2% in `+0000` | DST transitions 2026-03-08 and 2026-11-01; UTC rows near midnight | `to_reporting_tz` | Unit test: UTC `2026-12-01 03:30 +0000` lands in `2026-11` local |
| W05 | Shopify | Mixed-case UTM keys and values | ~10% of UTM-bearing rows | `parse_utm` step 2-4 | Attribution coverage test |
| W06 | Shopify | URL-encoded and `+`-encoded UTM values | ~15% of UTM-bearing rows | `url_decode_compat` | Attribution coverage test |
| W07 | Shopify | Double-encoded `%2520` values | ~1% of UTM-bearing rows | Second decode pass | Unit test on macro |
| W08 | Shopify | Null / no-query `Landing Site` | ~22% of orders | `direct_or_organic` fallback | Share reported on Slide 8 |
| W09 | Shopify | Alias sources (`fb`, `ig`, `adwords`) | ~12% of paid UTMs | Alias map | Attribution coverage test |
| W10 | Shopify | Extra PII-bearing columns (`Billing Name`, `Shipping Address1`, `Phone`) filled with placeholder tokens | All rows | Ingest allowlist drop | Test: no dropped column name appears in Parquet schema |
| W11 | Shopify | Fully refunded order with `Cancelled at` set | ~0.3% of orders | Stays valid; nets to zero | Refund rate test |
| W12 | Meta | `Amount spent (USD)` dynamic header | Header | Currency regex | Manifest `detected_currency = USD` |
| W13 | Meta | `--` cells in `Impressions`, `Link clicks`, `Purchases`, `Purchase conversion value` | ~2% of rows (zero-delivery days) | Sentinel coercion | `meta_sentinel_cells` DQ metric |
| W14 | Meta | Trailing summary row with blank `Campaign ID` | 1 row, last line | Ingest summary filter | `rows_filtered.summary = 1` |
| W15 | Meta | Campaign name differs from UTM (`BFCM 2026 - Serum Launch` vs `utm_campaign=BFCM%20Serum%20Launch` -> `bfcm_serum_launch`) | 2 campaigns | `campaign_utm_map.csv` | Unmapped share below warn |
| W16 | Google | 2-line preamble (title + quoted date range) | Lines 0-1 | Header scanner | Manifest `header_row_index = 2` |
| W17 | Google | UTF-8 BOM | File start | BOM strip | Manifest `encoding = utf-8-sig` |
| W18 | Google | `"$1,284.17"`, `"48,212"`, `4.21%` strings | All numeric cells | `parse_money` / `parse_int` / `parse_pct` | Cast `not_null` tests |
| W19 | Google | `Total: Campaigns` and `Total: Account` trailing rows | 2 rows | Ingest `^\s*Total:` filter | `rows_filtered.summary = 2` |
| W20 | Google | Campaign name vs UTM mismatch (`SB_NonBrand_Search_Skincare` vs `utm_campaign=nonbrand-skincare`) | 1 campaign | Seed row `sb_nonbrand_skincare` with matching override | Attribution coverage test |
| W21 | Cross | Unmapped paid UTMs (`utm_campaign=test_creative_v2`) | ~6% of paid-UTM net sales | `unmapped` fallback | `unmapped_revenue_share` below `0.15` |

### 2.6 Calibrated `2026-11` Executive Anomalies

| ID | Anomaly | Calibration | Expected detection | Deck surface |
| :--- | :--- | :--- | :--- | :--- |
| A1 | `SB-SERUM-01` batch refund spike | Store-wide cohort refund rate rises from ~4.2% (`2026-10`) to ~9.8% (`2026-11`, band 9.4-10.2%). Refunds are planted on orders containing `SB-SERUM-01` placed 2026-11-14 .. 2026-11-22; ~70% of those orders are single-line serum orders so proportional allocation attributes the spike to the SKU (allocated SKU refund rate ~22%, other SKUs ~4.2%). | KPI RAG red vs `max_refund_rate: 0.06`; `AnomalyAlert` `refund_rate_sku_spike` | Slides 2, 3, 7 |
| A2 | Single-day refund spike | Order-date `2026-11-18` daily cohort refund rate ~31% (band 27-35%); no other day in the window exceeds 20%. | dbt test `refund_rate_daily > 0.25` -> **warn** | Slides 7, 8 |
| A3 | Cross-channel over-attribution | Meta 7d-click/1d-view Platform Revenue ~$250.7k + Google `Conv. value` ~$157.2k against Shopify Net Sales ~$252.2k gives Overlap Ratio ~1.62x (band 1.58-1.66). `2026-10` sits at ~1.31x. | dbt test `overlap_ratio > 1.5` -> **warn** (hard error bounds `0.0-5.0` not breached) | Slide 4 footnote, Slide 8 |
| A4 | MER compression from BFCM spend | Blended MER ~2.73x vs ~3.15x in `2026-10` (target 3.00x) | KPI RAG amber (within 10% of target) | Slides 2, 3 |

Expected flagship DQ result: **0 error, exactly 2 warn** (A2, A3) among dbt tests; A1 and A4 are KPI RAG outcomes produced by the narrative layer, not test failures.

---

## 3. Canonical KPI Dictionary and Reconciliation Math

### 3.1 KPI Dictionary

All divisions use the `safe_divide(n, d)` macro: `case when {{ d }} is null or {{ d }} = 0 then null else {{ n }} / {{ d }} end`. All sales KPIs restrict to `is_valid_order = true` and use the order-date cohort (`report_month` of `order_ts_local`). "Grain M" = `report_month`; "M x C" = month by channel; "M x Camp" = month by campaign; "M x SKU" = month by SKU.

| KPI | Formula | SQL expression (mart column) | Unit / format | Grain | Source mart | Threshold var (`dbt_project.yml`) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Valid Orders | Count of valid orders | `count(distinct order_id) filter (where is_valid_order)` | Integer, `#,##0` | M | `mart_monthly_kpis` | - |
| Gross Sales | Subtotal + Discount Amount | `sum(subtotal) + sum(discount_amount)` | Currency, `$#,##0` | M | `mart_monthly_kpis` | - |
| Discount Amount | Sum of order discounts | `sum(discount_amount)` | Currency | M | `mart_monthly_kpis` | - |
| Discount Rate | Discount / Gross Sales | `{{ safe_divide('discount_amount', 'gross_sales') }}` | Percent, `0.0%` | M | `mart_monthly_kpis` | - |
| Refunded Amount | Cohort refunds | `sum(refunded_amount)` | Currency | M | `mart_monthly_kpis` | - |
| Net Sales (Order-Date Cohort) | Subtotal - Refunded Amount (excl. shipping, taxes) | `sum(subtotal) - sum(refunded_amount)` | Currency | M | `mart_monthly_kpis` | - |
| Total Ad Spend | Meta spend + Google spend | `sum(spend)` over `int_daily_channel_spend` | Currency | M, M x C | `mart_monthly_kpis`, `mart_channel_matrix` | `dq_spend_dod_swing_pct: 0.50`, `dq_spend_zscore_warn: 3.0`, `dq_spend_spike_error_multiple: 10` |
| Blended MER | Net Sales / Total Ad Spend | `{{ safe_divide('net_sales', 'total_ad_spend') }}` | Ratio, `0.00x` | M, daily in int | `mart_monthly_kpis` | `dq_mer_warn_min: 0.5`, `dq_mer_warn_max: 10.0` |
| Platform Revenue | Platform conversion value | Meta `sum(purchase_conversion_value)`; Google `sum(conv_value)` | Currency | M x C | `mart_channel_matrix` | - |
| Platform ROAS | Platform Conversion Value / Channel Ad Spend | `{{ safe_divide('platform_revenue', 'channel_spend') }}` | Ratio, `0.00x` | M x C, M x Camp | `mart_channel_matrix`, `mart_meta_campaigns`, `mart_google_campaigns` | - |
| Spend Share | Channel spend / Total spend | `{{ safe_divide('channel_spend', 'total_ad_spend') }}` | Percent | M x C | `mart_channel_matrix` | - |
| Overlap Ratio | (Meta Platform Revenue + Google Platform Revenue) / Shopify Net Sales | `{{ safe_divide('meta_platform_revenue + google_platform_revenue', 'net_sales') }}` | Ratio, `0.00x` | M | `mart_monthly_kpis`, `mart_channel_matrix` | `dq_overlap_ratio_error_min: 0.0`, `dq_overlap_ratio_error_max: 5.0` (error), `dq_overlap_ratio_warn_min: 0.8`, `dq_overlap_ratio_warn_max: 2.0`, `dq_overlap_ratio_warn: 1.5` (warn) |
| AOV | Subtotal / Valid Orders | `{{ safe_divide('sum(subtotal)', 'valid_orders') }}` | Currency, `$#,##0.00` | M | `mart_monthly_kpis` | `dq_aov_deviation_pct: 0.40` (vs trailing 28-day median, daily) |
| Net AOV | Net Sales / Valid Orders | `{{ safe_divide('net_sales', 'valid_orders') }}` | Currency | M | `mart_monthly_kpis` | - |
| Discounted AOV | Subtotal / orders with a discount | `{{ safe_divide('sum(subtotal) filter (where discount_amount > 0)', 'count(*) filter (where discount_amount > 0)') }}` | Currency | M | `mart_monthly_kpis` | - |
| Full-Price AOV | Subtotal / orders without a discount | `{{ safe_divide('sum(subtotal) filter (where discount_amount = 0)', 'count(*) filter (where discount_amount = 0)') }}` | Currency | M | `mart_monthly_kpis` | - |
| Unique Ordering Customers | Distinct valid `customer_key` | `count(distinct customer_key) filter (where is_valid_order)` | Integer | M | `mart_monthly_kpis` | - |
| New Customers | Customers whose first valid order falls in the month | `count(distinct customer_key) filter (where is_first_valid_order)` | Integer | M | `mart_monthly_kpis` | - |
| Blended CAC | Total Ad Spend / Unique Valid Ordering Customers | `{{ safe_divide('total_ad_spend', 'unique_customers') }}` | Currency | M | `mart_monthly_kpis` | - |
| Blended nCAC | Total Ad Spend / New Customers | `{{ safe_divide('total_ad_spend', 'new_customers') }}` | Currency | M | `mart_monthly_kpis` | RAG vs `brand.yaml` `target_ncac` |
| Refund Rate (Cohort) | Refunded Amount / Subtotal | `{{ safe_divide('refunded_amount', 'subtotal') }}` | Percent | M, daily, M x SKU | `mart_monthly_kpis`, `mart_product_refund_health` | `dq_refund_rate_warn: 0.25`; RAG vs `max_refund_rate` |
| Refunded Order Rate | Orders with refund / Valid Orders | `{{ safe_divide('count(*) filter (where refunded_amount > 0)', 'valid_orders') }}` | Percent | M | `mart_monthly_kpis` | - |
| Break-Even ROAS | `brand.yaml` value, else `1 / gross_margin_pct` | Injected var `exodus_break_even_roas` (resolved in Python before `dbt build`) | Ratio, `0.00x` (demo `1.67x`) | Constant | `mart_channel_matrix` | - |
| CTR | Clicks / Impressions | `{{ safe_divide('clicks', 'impressions') }}` (Meta uses `link_clicks`) | Percent, `0.00%` | M x Camp | campaign marts | - |
| CPC | Spend / Clicks | `{{ safe_divide('spend', 'clicks') }}` | Currency, `$0.00` | M x Camp | campaign marts | - |
| CPA (Platform) | Spend / Platform Conversions | `{{ safe_divide('spend', 'conversions') }}` | Currency | M x Camp | campaign marts | - |
| MoM Delta | (Current - Prior) / Prior | `{{ safe_divide('cur - prev', 'prev') }}` via `lag()` over `report_month` | Percent, signed | M | `mart_monthly_kpis` | - |
| Unmapped Revenue Share | Unmapped paid-UTM Net Sales / Net Sales | `{{ safe_divide('unmapped_net_sales', 'net_sales') }}` | Percent | M | `mart_dq_scorecard` | `dq_unmapped_share_warn: 0.15` |

Definitions that need precision:

- **`is_first_valid_order`:** `row_number() over (partition by customer_key order by order_ts_local, order_id) = 1` among valid orders with non-null `customer_key`. "New" means first seen within available history; the demo generator emits no pre-window history so the definition is exact for `demo`. Orders with `NULL` `customer_key` are excluded from both CAC denominators and counted on Slide 8.
- **Zero raw PII in marts:** marts expose only aggregate counts; `customer_key` itself does not appear in any `mart_*` table.
- **Break-Even ROAS resolution:** `brand.yaml` `targets.break_even_roas` if set; else `round(1 / gross_margin_pct, 2)` (`1 / 0.60 = 1.67x`).

Threshold vars as they will appear in `dbt_project.yml` (defaults; `exodus run` overrides brand-specific values from `brand.yaml` via `--vars`):

```yaml
vars:
  exodus_client_slug: "demo"
  exodus_clients_root: "./clients"
  exodus_reporting_tz: "America/New_York"
  exodus_report_month: "2026-11"
  exodus_break_even_roas: 1.67
  dq_line_item_recon_tolerance_pct: 0.005   # line-item vs order subtotal, error
  dq_overlap_ratio_error_min: 0.0           # error below (impossible/broken negative ratio)
  dq_overlap_ratio_error_max: 5.0           # error above (impossible/broken runaway ratio)
  dq_overlap_ratio_warn_min: 0.8            # warn below
  dq_overlap_ratio_warn_max: 2.0            # warn above
  dq_overlap_ratio_warn: 1.5                # warn above
  dq_mer_warn_min: 0.5
  dq_mer_warn_max: 10.0
  dq_aov_deviation_pct: 0.40                # vs trailing 28-day median
  dq_aov_baseline_days: 28
  dq_spend_dod_swing_pct: 0.50
  dq_spend_zscore_warn: 3.0
  dq_spend_zscore_window_days: 28
  dq_spend_spike_error_multiple: 10         # error if spend >= 10x trailing median or < 0
  dq_refund_rate_warn: 0.25
  dq_unmapped_share_warn: 0.15
```

All data tests are configured with `store_failures: true` and `schema: dq_failures` so failing rows persist in `<client_slug>.duckdb`.

### 3.2 Order-Date Cohort Basis Footnote (verbatim, Slides 3 and 7)

> Net Sales and Refund Rate use an order-date cohort basis: refunds are assigned to the month in which the original order was placed, not the month in which the refund was processed. Net Sales equals Subtotal minus Refunded Amount and excludes shipping and taxes. Figures will differ from Shopify Analytics, which records refunds on the refund-processed date, and prior months may restate as late refunds arrive.

Slide 7 appends one sentence:

> SKU-level refunds are allocated from order-level refunds in proportion to each line item's net value.

### 3.3 Line-Item Proportional Discount Allocation and Reconciliation

Notation for order `o` with line items `i = 1..n` (ordered by `_source_row_num`):

```text
line_gross_i       = lineitem_price_i * lineitem_quantity_i
line_specific_i    = lineitem_discount_i
order_level_disc_o = discount_amount_o - sum_i(line_specific_i)        # residual order-level discount
weight_i           = line_gross_i - line_specific_i
W_o                = sum_i(weight_i)

alloc_i  = round(order_level_disc_o * weight_i / W_o, 2)               for i = 1..n-1
alloc_n  = order_level_disc_o - sum_{i<n}(alloc_i)                     # last line absorbs rounding

line_item_net_i = line_gross_i - line_specific_i - alloc_i
```

If `W_o = 0` (all free items), weights fall back to `lineitem_quantity_i`.

Proof of exact reconciliation per order:

```text
sum_i(line_item_net_i) = sum_i(line_gross_i) - sum_i(line_specific_i) - order_level_disc_o
                       = sum_i(line_gross_i) - discount_amount_o
                       = subtotal_o            (Shopify definition: line items after all discounts)
```

So the identity holds to the cent whenever the export is internally consistent; residual drift can only come from source inconsistencies, which the `+-0.5%` tolerance absorbs. The same weights allocate `refunded_amount` to line items for `int_product_performance`.

Why it fails loudly on fan-out: if any model joins order-level `subtotal` onto line-item rows and then sums, the order total is multiplied by `n`. With ~38% multi-line orders and a mean of ~1.5 lines per order, the inflated sum is roughly `+45-55%`, about 100 times the tolerance.

Singular test `tests/assert_line_item_reconciliation.sql` (**error**):

```sql
with li as (
    select report_month, sum(line_item_net) as li_net
    from {{ ref('stg_shopify_order_items') }}
    where is_valid_order
    group by 1
),
o as (
    select report_month, sum(subtotal) as order_subtotal
    from {{ ref('stg_shopify_orders') }}
    where is_valid_order
    group by 1
)
select li.report_month, li.li_net, o.order_subtotal
from li
join o using (report_month)
where abs(li.li_net - o.order_subtotal)
      > {{ var('dq_line_item_recon_tolerance_pct') }} * abs(o.order_subtotal)
```

Companion fan-out canary (**error**): `int_orders_attributed` must satisfy `count(*) = count(distinct order_id)`.

Other mandatory cross-source tests: `refunded_amount <= total` per order (**error**); `unique` + `not_null` on deduped `order_id` and on `(channel, date, campaign_id)` (**error**); Overlap Ratio bounds per 3.1.

`mart_dq_scorecard` is a pure-SQL model computing each check's observed value, threshold, and status per `report_month` (`check_id`, `category`, `severity_configured`, `status`, `observed_value`, `threshold_value`, `failing_rows`, `description`). dbt test outcomes from `warehouse/dbt_target/run_results.json` are merged into the `DqScorecard` by the Python `MartSnapshot` loader, because a SQL model cannot read test results produced later in the same `dbt build`.

---

## 4. `brand.yaml` Schema Contract

### 4.1 Annotated Example (`clients/demo/brand.yaml`)

```yaml
# Contract version for this file; validated by exodus.config.BrandConfig (Pydantic v2).
schema_version: "1.0.0"

# Must equal the parent directory name under <clients_root>.
client_slug: demo

client:
  display_name: "Solstice Botanics"           # shown on Slide 1 and footers
  website: "https://solsticebotanics.example" # optional, display only
  logo_path: null                             # optional, relative to <clients_root>/<client_slug>/; null -> text wordmark

agency:
  display_name: "Northstar Growth Studio"     # white-label owner of the deck
  logo_path: null                             # optional; null -> text wordmark
  footer_text: "Prepared by Northstar Growth Studio | Confidential"
  contact_label: "Your Northstar account team" # role label only; never a personal email

currency: USD                                 # ISO-4217; must match all source exports
reporting_timezone: America/New_York          # IANA name; Shopify timestamps convert to this

reporting:
  window_start: "2025-12"                     # first month loaded into marts
  window_end: "2026-11"                       # last month loaded into marts
  default_report_month: "2026-11"             # flagship month when --month is omitted
  comparison: mom                             # mom only in MVP

theme:
  font_stack: ["Carlito", "Liberation Sans", "Inter"]  # first entry written into the .pptx
  colors:
    primary: "#1F3A5F"       # header band, KPI card accents
    secondary: "#E8A33D"     # secondary series, highlights
    accent: "#3C8D7A"        # positive deltas
    background: "#FFFFFF"
    text: "#1A1A1A"
    muted: "#6B7280"         # footnotes, gridlines
    rag_green: "#2E7D32"
    rag_amber: "#F9A825"
    rag_red: "#C62828"
  chart_palette: ["#1F3A5F", "#E8A33D", "#3C8D7A", "#8E6C8A"]

targets:
  target_mer: 3.00           # Blended MER goal
  gross_margin_pct: 0.60     # blended product margin, 0 < x < 1
  break_even_roas: null      # null -> derived 1 / gross_margin_pct = 1.67
  max_refund_rate: 0.06      # cohort refund-rate ceiling
  max_overlap_ratio: 1.50    # RAG ceiling; dbt warn threshold stays in dbt_project.yml
  target_ncac: 38.00         # new-customer CAC goal
  target_aov: 65.00          # optional AOV goal
  rag_tolerance_pct: 0.10    # within 10% of target -> amber

attribution:
  brand_terms: ["solstice", "solstice_botanics", "solsticebotanics"]  # Google Brand segment detection
  meta_attribution_setting: "7-day click or 1-day view"              # expected; mismatch -> manifest warning

privacy:
  customer_salt_env: EXODUS_CUSTOMER_SALT    # env var NAME only; value never stored in this file

narrative:
  mode: rules                                # rules | llm (CLI --narrative overrides)
  llm:
    provider: null                           # e.g. "openai_compatible"; BYOK
    model: null
    api_key_env: EXODUS_LLM_API_KEY          # env var NAME only
    timeout_s: 30
    max_retries: 1

output:
  deck_filename: "{client_slug}_{report_month}.pptx"
  qa_png: true                               # LibreOffice -> pdftoppm QA after render
```

### 4.2 Field Validation Constraints (Pydantic v2 `BrandConfig`, `extra="forbid"`)

| Field | Type | Required | Constraint / default |
| :--- | :--- | :--- | :--- |
| `schema_version` | `str` | Yes | Semver `^\d+\.\d+\.\d+$`; major must equal `1`. |
| `client_slug` | `str` | Yes | `^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$` (1-40 chars, lowercase alphanumeric + inner hyphens, no reserved names); must equal the directory name. |
| `client.display_name` | `str` | Yes | 1-80 chars. |
| `client.website` | `HttpUrl \| None` | No | Display only. |
| `client.logo_path`, `agency.logo_path` | `str \| None` | No | Relative path; resolved under the client directory; must not contain `..`; extension `.png` or `.svg`; file must exist if set. |
| `agency.display_name` | `str` | Yes | 1-80 chars. |
| `agency.footer_text` | `str` | No | Max 120 chars; default `"Prepared by <agency.display_name>"`. |
| `agency.contact_label` | `str \| None` | No | Max 80 chars; validator rejects any `@` character (no emails in decks). |
| `currency` | `str` | Yes | `^[A-Z]{3}$` and member of the ISO-4217 active list. |
| `reporting_timezone` | `str` | Yes | Valid IANA key via `zoneinfo.ZoneInfo`. |
| `reporting.window_start`, `reporting.window_end` | `str` | Yes | `^\d{4}-(0[1-9]\|1[0-2])$`; start <= end; span <= 24 months. |
| `reporting.default_report_month` | `str` | Yes | Same pattern; within the window. |
| `reporting.comparison` | `Literal["mom"]` | No | Default `mom`. |
| `theme.font_stack` | `list[str]` | No | 1-5 entries; default `["Carlito", "Liberation Sans", "Inter"]`. |
| `theme.colors.*` | `str` | Yes (all 9 keys) | `^#[0-9A-Fa-f]{6}$`. |
| `theme.chart_palette` | `list[str]` | No | 2-8 hex colors, same regex. |
| `targets.target_mer` | `float` | Yes | `> 0`, `<= 20`. |
| `targets.gross_margin_pct` | `float` | Yes | `0 < x < 1`. |
| `targets.break_even_roas` | `float \| None` | No | `> 0`; `None` -> `round(1 / gross_margin_pct, 2)` (model validator). |
| `targets.max_refund_rate` | `float` | Yes | `0 < x < 1`. |
| `targets.max_overlap_ratio` | `float` | No | `1.0 <= x <= 3.0`; default `1.5`. |
| `targets.target_ncac` | `float` | Yes | `> 0`. |
| `targets.target_aov` | `float \| None` | No | `> 0`. |
| `targets.rag_tolerance_pct` | `float` | No | `0 < x <= 0.5`; default `0.10`. |
| `attribution.brand_terms` | `list[str]` | Yes | 1-10 entries; normalized to `[a-z0-9_]+`. |
| `attribution.meta_attribution_setting` | `str` | No | Default `"7-day click or 1-day view"`. |
| `privacy.customer_salt_env` | `str \| None` | No | `^[A-Z][A-Z0-9_]{2,63}$`; names an env var, never a value. |
| `narrative.mode` | `Literal["rules", "llm"]` | No | Default `rules`. |
| `narrative.llm.api_key_env` | `str \| None` | No | Env var name regex as above; a validator rejects strings that look like literal keys (length > 64 or containing `-` followed by 20+ alphanumerics). |
| `narrative.llm.timeout_s` | `int` | No | `5-120`; default `30`. |
| `narrative.llm.max_retries` | `int` | No | `0-3`; default `1`. |
| `output.deck_filename` | `str` | No | Must contain `{client_slug}` and `{report_month}`; ends in `.pptx`. |
| `output.qa_png` | `bool` | No | Default `true`. |

RAG rule (narrative layer): for higher-is-better KPIs, green if `value >= target`, amber if `value >= target * (1 - rag_tolerance_pct)`, else red; inverted for lower-is-better KPIs (`refund rate`, `nCAC`, `overlap ratio`). Overall RAG: red if 2+ primary KPIs are red, else amber if any primary KPI is amber or red, else green. Primary KPIs: Blended MER, Blended nCAC, Refund Rate (Cohort), Overlap Ratio. Demo `2026-11`: MER amber, nCAC green, refund red, overlap amber -> overall **amber**.

---

## 5. Versioned `DeckPayload` Contract (`1.0.0`)

### 5.1 Boundary

```text
parquet/marts/ --> MartSnapshot --> NarrativeEngine --> DeckPayload (JSON) --> DeckRenderer
(exported by dbt)  (read-only)      rules | llm         schema 1.0.0          PptxRenderer (MVP)
                                                                              GoogleSlidesRenderer (Phase 2)
                                                                              PptxGenJsRenderer (Phase 2)
```

- `MartSnapshot` reads the exported `parquet/marts/*.parquet` files for the report month and the trailing window, plus `warehouse/dbt_target/run_results.json` and `parquet/raw/_ingest_manifest.json` -- it never opens `<client_slug>.duckdb`, avoiding single-writer lock contention with dbt.
- `NarrativeEngine` (`DeterministicRuleEngine` default, or `ByokLlmNarrativeAdapter`) produces `NarrativePayload` only. In `llm` mode every numeric token in generated text must match a `MartSnapshot` value within `+-0.1%` / `+-$1` tolerance (numeric fidelity check); any mismatch, schema violation, or timeout falls back to the rule engine and sets `narrative.fallback_used = true` (with `narrative.fallback_reason`). See [adr/003-narrative-byok-interface.md](adr/003-narrative-byok-interface.md).
- **Renderer decoupling (hard rule):** `PptxRenderer`, `GoogleSlidesRenderer`, and `PptxGenJsRenderer` consume **only** a validated `DeckPayload` plus `brand.yaml` assets (logo files, fonts). Renderer modules must not import `duckdb`, `dbt`, or any SQL client, and must not read Parquet. Enforced by an import-linter style test (`tests/test_renderer_isolation.py`) that fails if `exodus.render.*` imports `duckdb` or `exodus.warehouse`.
- Persisted as `output/deck_payload_<YYYY-MM>.json` (UTF-8, LF, sorted keys, 2-space indent). `generated_at` honours `SOURCE_DATE_EPOCH` so CI golden comparisons are byte-stable.
- Versioning: semver. Additive optional fields bump minor; removals, renames, or semantic changes bump major. Renderers declare a supported major and reject others.

### 5.2 Pydantic Model Outline

| Model | Key fields |
| :--- | :--- |
| `DeckPayload` | `schema_version: Literal["1.0.0"]`, `generated_at: AwareDatetime`, `client_slug`, `report_period: ReportPeriod`, `brand: BrandAssets`, `currency`, `reporting_timezone`, `narrative: NarrativePayload`, `slides: list[SlidePayload]` (exactly 8, `slide_number` 1..8 unique and ordered), `data_quality: DataQuality`, `footnotes: list[Footnote]`, `source_manifest_ref: SourceManifestRef` |
| `ReportPeriod` | `month` (`YYYY-MM`), `start_date`, `end_date`, `comparison_month`, `comparison_type: Literal["mom"]`, `label` |
| `BrandAssets` | `client_name`, `agency_name`, `client_logo_path`, `agency_logo_path`, `footer_text`, `colors: dict[str, HexColor]`, `chart_palette`, `font_stack` |
| `KpiValue` | `key`, `label`, `value: float \| None`, `unit: Literal["currency","ratio","percent","integer"]`, `format` (Excel-style number format), `prev_value`, `delta_pct`, `target`, `rag: Literal["green","amber","red","none"]`, `direction: Literal["higher_better","lower_better"]` |
| `TableBlock` | `block_id`, `columns: list[ColumnSpec]` (`key`, `label`, `unit`, `format`, `align`), `rows: list[dict[str, str \| float \| int \| None]]`, `highlight_row_keys` |
| `ChartBlock` | `block_id`, `engine: Literal["native_pptx","matplotlib_300dpi"]`, `chart_kind: Literal["bar","combo_bar_line"]`, `categories: list[str]`, `series: list[ChartSeries]` (`name`, `values`, `axis: Literal["primary","secondary"]`, `kind: Literal["bar","line"]`, `format`), `alt_text` |
| `CalloutBlock` | `block_id`, `severity: Literal["info","warn","error"]`, `text`, `metric_keys` |
| `SlidePayload` | Discriminated union on `slide_type`: `title`, `executive_summary`, `financial_health`, `channel_matrix`, `meta_deep_dive`, `google_deep_dive`, `product_refund_health`, `action_plan_dq`; each carries `slide_number`, `title` (exact text from section 6), `takeaway`, `footnote_ids`, and its typed blocks |
| `NarrativePayload` | `engine: Literal["rules","llm"]`, `engine_version`, `fallback_used: bool`, `fallback_reason: str \| None`, `overall_rag`, `headline`, `impact_bullets` (exactly 3), `wins`, `risks`, `slide_takeaways: dict[int, str]`, `next_month_actions` (3-5) |
| `DqScorecard` | `overall_status: Literal["pass","warn","error"]`, `counts` (`pass`, `warn`, `error`, `skipped`), `checks: list[DqCheck]` (`check_id`, `category`, `status`, `observed`, `threshold`, `failing_rows`, `failures_relation`), `exclusions` (voided, pending, null `customer_key`, `direct_or_organic` share) |
| `AnomalyAlert` | `alert_id`, `severity`, `metric_key`, `scope` (e.g. `{"sku": "SB-SERUM-01"}`), `observed`, `baseline`, `threshold`, `message`, `slide_refs: list[int]`, `source_check_id` |
| `Footnote` | `footnote_id`, `slide_numbers: list[int]`, `text` |
| `SourceManifestRef` | `path`, `sha256`, `dbt_invocation_id`, `marts_exported_at` |

### 5.3 Example (`output/deck_payload_2026-11.json`, illustrative values, rows abbreviated)

```json
{
  "schema_version": "1.0.0",
  "generated_at": "2026-12-01T09:00:00-05:00",
  "client_slug": "demo",
  "report_period": {
    "month": "2026-11",
    "start_date": "2026-11-01",
    "end_date": "2026-11-30",
    "comparison_month": "2026-10",
    "comparison_type": "mom",
    "label": "November 2026"
  },
  "brand": {
    "client_name": "Solstice Botanics",
    "agency_name": "Northstar Growth Studio",
    "client_logo_path": null,
    "agency_logo_path": null,
    "footer_text": "Prepared by Northstar Growth Studio | Confidential",
    "colors": {
      "primary": "#1F3A5F", "secondary": "#E8A33D", "accent": "#3C8D7A",
      "background": "#FFFFFF", "text": "#1A1A1A", "muted": "#6B7280",
      "rag_green": "#2E7D32", "rag_amber": "#F9A825", "rag_red": "#C62828"
    },
    "chart_palette": ["#1F3A5F", "#E8A33D", "#3C8D7A", "#8E6C8A"],
    "font_stack": ["Carlito", "Liberation Sans", "Inter"]
  },
  "currency": "USD",
  "reporting_timezone": "America/New_York",
  "narrative": {
    "engine": "rules",
    "engine_version": "rules-1.0.0",
    "fallback_used": false,
    "fallback_reason": null,
    "overall_rag": "amber",
    "headline": "BFCM lifted Net Sales 52.4% MoM, but a serum refund spike and heavier spend held Blended MER at 2.73x against a 3.00x target.",
    "impact_bullets": [
      { "text": "Net Sales reached $252,214 (+52.4% MoM) on 4,112 valid orders.", "metric_keys": ["net_sales", "valid_orders"], "rag": "green" },
      { "text": "Cohort refund rate rose to 9.8% from 4.2%, driven by SB-SERUM-01 orders placed Nov 14-22.", "metric_keys": ["refund_rate"], "rag": "red" },
      { "text": "Platforms claim 1.62x Shopify Net Sales; budget decisions should follow Blended MER, not Platform ROAS.", "metric_keys": ["overlap_ratio", "blended_mer"], "rag": "amber" }
    ],
    "wins": ["Blended nCAC of $34.10 beat the $38.00 target.", "Google Brand Search held 9.8x Platform ROAS through BFCM."],
    "risks": ["SB-SERUM-01 allocated refund rate of 22.3% signals a product or fulfillment issue.", "Overlap Ratio above 1.5x overstates channel contribution."],
    "slide_takeaways": {
      "3": "Spend scaled faster than Net Sales, compressing MER 13.3% MoM.",
      "4": "Both channels clear 1.67x break-even on platform data; Overlap Ratio flags 1.62x over-attribution.",
      "5": "BFCM Serum Launch drove 31% of Meta spend at 4.6x Platform ROAS.",
      "6": "Non-Brand Search is the lowest-ROAS segment at 2.9x.",
      "7": "SB-SERUM-01 refunds account for 70% of November refund dollars.",
      "8": "0 errors, 2 warnings; both warnings correspond to known November anomalies."
    },
    "next_month_actions": [
      { "priority": 1, "action": "Pause SB-SERUM-01 prospecting until batch QA clears; shift budget to Moisturizer and Kit creatives.", "owner": "Northstar paid social", "metric_key": "refund_rate", "target": "< 6.0%" },
      { "priority": 2, "action": "Trim Non-Brand Search bids 15% and reallocate to Shopping.", "owner": "Northstar search", "metric_key": "blended_mer", "target": ">= 3.00x" },
      { "priority": 3, "action": "Run a geo holdout on Meta retargeting to size true incremental revenue.", "owner": "Northstar analytics", "metric_key": "overlap_ratio", "target": "<= 1.50x" }
    ]
  },
  "slides": [
    {
      "slide_number": 1,
      "slide_type": "title",
      "title": "Title & Reporting Period",
      "takeaway": null,
      "footnote_ids": [],
      "client_name": "Solstice Botanics",
      "agency_name": "Northstar Growth Studio",
      "period_label": "November 2026",
      "subtitle": "Monthly Performance Review"
    },
    {
      "slide_number": 2,
      "slide_type": "executive_summary",
      "title": "Executive Summary",
      "takeaway": "BFCM lifted Net Sales 52.4% MoM, but a serum refund spike and heavier spend held Blended MER at 2.73x against a 3.00x target.",
      "footnote_ids": [],
      "overall_rag": "amber",
      "kpis": [
        { "key": "blended_mer", "label": "Blended MER", "value": 2.7296, "unit": "ratio", "format": "0.00\"x\"", "prev_value": 3.1470, "delta_pct": -0.1326, "target": 3.0, "rag": "amber", "direction": "higher_better" },
        { "key": "blended_ncac", "label": "Blended nCAC", "value": 34.10, "unit": "currency", "format": "$#,##0.00", "prev_value": 34.16, "delta_pct": -0.0018, "target": 38.0, "rag": "green", "direction": "lower_better" },
        { "key": "refund_rate", "label": "Refund Rate (Cohort)", "value": 0.098, "unit": "percent", "format": "0.0%", "prev_value": 0.042, "delta_pct": 1.3333, "target": 0.06, "rag": "red", "direction": "lower_better" },
        { "key": "overlap_ratio", "label": "Overlap Ratio", "value": 1.6172, "unit": "ratio", "format": "0.00\"x\"", "prev_value": 1.3109, "delta_pct": 0.2337, "target": 1.5, "rag": "amber", "direction": "lower_better" }
      ],
      "impact_bullet_refs": [0, 1, 2],
      "wins_ref": "narrative.wins",
      "risks_ref": "narrative.risks"
    },
    {
      "slide_number": 3,
      "slide_type": "financial_health",
      "title": "Financial & Efficiency Health",
      "takeaway": "Spend scaled faster than Net Sales, compressing MER 13.3% MoM.",
      "footnote_ids": ["fn_order_date_cohort"],
      "kpis": [
        { "key": "net_sales", "label": "Net Sales", "value": 252213.63, "unit": "currency", "format": "$#,##0", "prev_value": 165530.90, "delta_pct": 0.5237, "target": null, "rag": "none", "direction": "higher_better" },
        { "key": "total_ad_spend", "label": "Total Ad Spend", "value": 92400.00, "unit": "currency", "format": "$#,##0", "prev_value": 52600.00, "delta_pct": 0.7567, "target": null, "rag": "none", "direction": "lower_better" },
        { "key": "blended_mer", "label": "Blended MER", "value": 2.7296, "unit": "ratio", "format": "0.00\"x\"", "prev_value": 3.1470, "delta_pct": -0.1326, "target": 3.0, "rag": "amber", "direction": "higher_better" },
        { "key": "blended_cac", "label": "Blended CAC", "value": 23.66, "unit": "currency", "format": "$#,##0.00", "prev_value": 21.21, "delta_pct": 0.1155, "target": null, "rag": "none", "direction": "lower_better" },
        { "key": "blended_ncac", "label": "Blended nCAC", "value": 34.10, "unit": "currency", "format": "$#,##0.00", "prev_value": 34.16, "delta_pct": -0.0018, "target": 38.0, "rag": "green", "direction": "lower_better" }
      ],
      "chart": {
        "block_id": "s3_revenue_mer",
        "engine": "matplotlib_300dpi",
        "chart_kind": "combo_bar_line",
        "categories": ["2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"],
        "series": [
          { "name": "Net Sales", "kind": "bar", "axis": "primary", "format": "$#,##0", "values": [221400.0, 152100.0, 145300.0, 157800.0, 161200.0, 163400.0, 129600.0, 116300.0, 123100.0, 149900.0, 165530.9, 252213.63] },
          { "name": "Blended MER", "kind": "line", "axis": "secondary", "format": "0.00\"x\"", "values": [2.84, 3.04, 3.03, 3.12, 3.16, 3.17, 2.95, 2.91, 2.93, 3.12, 3.15, 2.73] }
        ],
        "alt_text": "Monthly Net Sales bars with Blended MER line, December 2025 to November 2026."
      }
    },
    {
      "slide_number": 4,
      "slide_type": "channel_matrix",
      "title": "Paid Channel Matrix",
      "takeaway": "Both channels clear 1.67x break-even on platform data; Overlap Ratio flags 1.62x over-attribution.",
      "footnote_ids": ["fn_overlap_ratio"],
      "table": {
        "block_id": "s4_matrix",
        "columns": [
          { "key": "channel", "label": "Channel", "unit": null, "format": null, "align": "left" },
          { "key": "spend", "label": "Spend", "unit": "currency", "format": "$#,##0", "align": "right" },
          { "key": "platform_revenue", "label": "Platform Revenue", "unit": "currency", "format": "$#,##0", "align": "right" },
          { "key": "platform_roas", "label": "Platform ROAS", "unit": "ratio", "format": "0.00\"x\"", "align": "right" },
          { "key": "spend_share", "label": "Spend Share", "unit": "percent", "format": "0.0%", "align": "right" },
          { "key": "break_even_roas", "label": "Break-Even ROAS", "unit": "ratio", "format": "0.00\"x\"", "align": "right" }
        ],
        "rows": [
          { "channel": "Meta", "spend": 58300.0, "platform_revenue": 250690.0, "platform_roas": 4.30, "spend_share": 0.631, "break_even_roas": 1.67 },
          { "channel": "Google", "spend": 34100.0, "platform_revenue": 157200.0, "platform_roas": 4.61, "spend_share": 0.369, "break_even_roas": 1.67 },
          { "channel": "Total", "spend": 92400.0, "platform_revenue": 407890.0, "platform_roas": 4.41, "spend_share": 1.0, "break_even_roas": 1.67 }
        ],
        "highlight_row_keys": ["Total"]
      },
      "overlap_kpi": { "key": "overlap_ratio", "label": "Overlap Ratio", "value": 1.6172, "unit": "ratio", "format": "0.00\"x\"", "prev_value": 1.3109, "delta_pct": 0.2337, "target": 1.5, "rag": "amber", "direction": "lower_better" },
      "mer_kpi_ref": "blended_mer"
    },
    {
      "slide_number": 5,
      "slide_type": "meta_deep_dive",
      "title": "Meta Ads Deep Dive",
      "takeaway": "BFCM Serum Launch drove 31% of Meta spend at 4.6x Platform ROAS.",
      "footnote_ids": ["fn_meta_attribution"],
      "chart": {
        "block_id": "s5_meta_spend_roas",
        "engine": "matplotlib_300dpi",
        "chart_kind": "combo_bar_line",
        "categories": ["2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"],
        "series": [
          { "name": "Meta Spend", "kind": "bar", "axis": "primary", "format": "$#,##0", "values": [49100.0, 31500.0, 30200.0, 31800.0, 32100.0, 32400.0, 27700.0, 25200.0, 26500.0, 30200.0, 33400.0, 58300.0] },
          { "name": "Meta Platform ROAS", "kind": "line", "axis": "secondary", "format": "0.00\"x\"", "values": [4.05, 3.71, 3.69, 3.80, 3.83, 3.85, 3.52, 3.44, 3.48, 3.79, 3.88, 4.30] }
        ],
        "alt_text": "Monthly Meta spend bars with Platform ROAS line."
      },
      "table": {
        "block_id": "s5_top_campaigns",
        "columns": [
          { "key": "campaign_name", "label": "Campaign", "unit": null, "format": null, "align": "left" },
          { "key": "spend", "label": "Spend", "unit": "currency", "format": "$#,##0", "align": "right" },
          { "key": "platform_roas", "label": "Platform ROAS", "unit": "ratio", "format": "0.00\"x\"", "align": "right" },
          { "key": "ctr", "label": "CTR", "unit": "percent", "format": "0.00%", "align": "right" },
          { "key": "cpa", "label": "CPA", "unit": "currency", "format": "$#,##0.00", "align": "right" }
        ],
        "rows": [
          { "campaign_name": "BFCM 2026 - Serum Launch", "spend": 18070.0, "platform_roas": 4.62, "ctr": 0.0141, "cpa": 14.85 },
          { "campaign_name": "SB - Prospecting - Advantage+ Shopping", "spend": 21400.0, "platform_roas": 4.11, "ctr": 0.0118, "cpa": 16.70 }
        ],
        "highlight_row_keys": []
      }
    },
    {
      "slide_number": 6,
      "slide_type": "google_deep_dive",
      "title": "Google Ads Deep Dive",
      "takeaway": "Non-Brand Search is the lowest-ROAS segment at 2.9x.",
      "footnote_ids": [],
      "table": {
        "block_id": "s6_segments",
        "columns": [
          { "key": "segment", "label": "Segment", "unit": null, "format": null, "align": "left" },
          { "key": "spend", "label": "Spend", "unit": "currency", "format": "$#,##0", "align": "right" },
          { "key": "conv_value", "label": "Conv. Value", "unit": "currency", "format": "$#,##0", "align": "right" },
          { "key": "platform_roas", "label": "Platform ROAS", "unit": "ratio", "format": "0.00\"x\"", "align": "right" },
          { "key": "cpc", "label": "CPC", "unit": "currency", "format": "$0.00", "align": "right" }
        ],
        "rows": [
          { "segment": "Brand", "spend": 4200.0, "conv_value": 41160.0, "platform_roas": 9.80, "cpc": 0.62 },
          { "segment": "Non-Brand", "spend": 11900.0, "conv_value": 34510.0, "platform_roas": 2.90, "cpc": 1.84 },
          { "segment": "Shopping", "spend": 8600.0, "conv_value": 40420.0, "platform_roas": 4.70, "cpc": 0.91 },
          { "segment": "PMax", "spend": 9400.0, "conv_value": 41110.0, "platform_roas": 4.37, "cpc": 0.77 }
        ],
        "highlight_row_keys": []
      },
      "chart": {
        "block_id": "s6_roas_by_segment",
        "engine": "native_pptx",
        "chart_kind": "bar",
        "categories": ["Brand", "Non-Brand", "Shopping", "PMax"],
        "series": [
          { "name": "Platform ROAS", "kind": "bar", "axis": "primary", "format": "0.00\"x\"", "values": [9.80, 2.90, 4.70, 4.37] }
        ],
        "alt_text": "Google Ads Platform ROAS by segment."
      }
    },
    {
      "slide_number": 7,
      "slide_type": "product_refund_health",
      "title": "Product, Promo & Refund Health",
      "takeaway": "SB-SERUM-01 refunds account for 70% of November refund dollars.",
      "footnote_ids": ["fn_order_date_cohort", "fn_sku_refund_allocation"],
      "sku_table": {
        "block_id": "s7_top_skus",
        "columns": [
          { "key": "sku", "label": "SKU", "unit": null, "format": null, "align": "left" },
          { "key": "units", "label": "Units", "unit": "integer", "format": "#,##0", "align": "right" },
          { "key": "line_item_net", "label": "Net Line Sales", "unit": "currency", "format": "$#,##0", "align": "right" },
          { "key": "refund_rate", "label": "Refund Rate", "unit": "percent", "format": "0.0%", "align": "right" }
        ],
        "rows": [
          { "sku": "SB-SERUM-01", "units": 2010, "line_item_net": 86400.0, "refund_rate": 0.2234 },
          { "sku": "SB-KIT-01", "units": 610, "line_item_net": 45200.0, "refund_rate": 0.0410 },
          { "sku": "SB-MOIST-01", "units": 1040, "line_item_net": 33600.0, "refund_rate": 0.0425 }
        ],
        "highlight_row_keys": ["SB-SERUM-01"]
      },
      "promo_kpis": [
        { "key": "discounted_aov", "label": "Discounted AOV", "value": 63.20, "unit": "currency", "format": "$#,##0.00", "prev_value": 61.90, "delta_pct": 0.0210, "target": null, "rag": "none", "direction": "higher_better" },
        { "key": "full_price_aov", "label": "Full-Price AOV", "value": 74.10, "unit": "currency", "format": "$#,##0.00", "prev_value": 68.40, "delta_pct": 0.0833, "target": null, "rag": "none", "direction": "higher_better" },
        { "key": "discount_rate", "label": "Discount Rate", "value": 0.1304, "unit": "percent", "format": "0.0%", "prev_value": 0.0610, "delta_pct": 1.1377, "target": null, "rag": "none", "direction": "lower_better" }
      ],
      "callout": { "block_id": "s7_refund_callout", "severity": "warn", "text": "SB-SERUM-01 orders placed Nov 14-22 refunded at 22.3%; peak order-date refund rate 31.2% on Nov 18.", "metric_keys": ["refund_rate"] }
    },
    {
      "slide_number": 8,
      "slide_type": "action_plan_dq",
      "title": "Next-Month Action Plan & Data-Quality Scorecard",
      "takeaway": "0 errors, 2 warnings; both warnings correspond to known November anomalies.",
      "footnote_ids": ["fn_dq_persistence"],
      "action_table_ref": "narrative.next_month_actions",
      "dq_table_ref": "data_quality.scorecard"
    }
  ],
  "data_quality": {
    "scorecard": {
      "overall_status": "warn",
      "counts": { "pass": 41, "warn": 2, "error": 0, "skipped": 0 },
      "checks": [
        { "check_id": "assert_line_item_reconciliation", "category": "reconciliation", "status": "pass", "observed": 0.0002, "threshold": 0.005, "failing_rows": 0, "failures_relation": null },
        { "check_id": "overlap_ratio_warn", "category": "attribution", "status": "warn", "observed": 1.6172, "threshold": 1.5, "failing_rows": 1, "failures_relation": "dq_failures.overlap_ratio_warn" },
        { "check_id": "refund_rate_daily_warn", "category": "anomaly", "status": "warn", "observed": 0.312, "threshold": 0.25, "failing_rows": 1, "failures_relation": "dq_failures.refund_rate_daily_warn" }
      ],
      "exclusions": { "voided_orders": 33, "pending_orders": 21, "null_customer_key_orders": 4, "direct_or_organic_share": 0.214, "unmapped_revenue_share": 0.061 }
    },
    "alerts": [
      { "alert_id": "refund_rate_sku_spike", "severity": "warn", "metric_key": "refund_rate", "scope": { "sku": "SB-SERUM-01" }, "observed": 0.2234, "baseline": 0.042, "threshold": 0.06, "message": "SB-SERUM-01 cohort refund rate is 5.3x its baseline.", "slide_refs": [2, 7], "source_check_id": null },
      { "alert_id": "refund_rate_daily_spike", "severity": "warn", "metric_key": "refund_rate", "scope": { "date": "2026-11-18" }, "observed": 0.312, "baseline": 0.042, "threshold": 0.25, "message": "Orders placed 2026-11-18 refunded at 31.2%.", "slide_refs": [7, 8], "source_check_id": "refund_rate_daily_warn" },
      { "alert_id": "overlap_ratio_high", "severity": "warn", "metric_key": "overlap_ratio", "scope": { "month": "2026-11" }, "observed": 1.6172, "baseline": 1.3109, "threshold": 1.5, "message": "Platform-reported revenue is 1.62x Shopify Net Sales.", "slide_refs": [4, 8], "source_check_id": "overlap_ratio_warn" }
    ]
  },
  "footnotes": [
    { "footnote_id": "fn_order_date_cohort", "slide_numbers": [3, 7], "text": "Net Sales and Refund Rate use an order-date cohort basis: refunds are assigned to the month in which the original order was placed, not the month in which the refund was processed. Net Sales equals Subtotal minus Refunded Amount and excludes shipping and taxes. Figures will differ from Shopify Analytics, which records refunds on the refund-processed date, and prior months may restate as late refunds arrive." },
    { "footnote_id": "fn_sku_refund_allocation", "slide_numbers": [7], "text": "SKU-level refunds are allocated from order-level refunds in proportion to each line item's net value." },
    { "footnote_id": "fn_overlap_ratio", "slide_numbers": [4], "text": "Overlap Ratio = (Meta Platform Revenue + Google Platform Revenue) / Shopify Net Sales = 1.62x for November 2026. Meta uses a 7-day click or 1-day view window and Google reports its own conversion value, so both platforms claim the same orders. Ratios above 1.5x indicate material over-attribution; Blended MER (2.73x), calculated on Shopify Net Sales, is the source of truth for budget decisions." },
    { "footnote_id": "fn_meta_attribution", "slide_numbers": [5], "text": "Meta Platform ROAS uses Meta-reported purchase conversion value (7-day click or 1-day view) and is not deduplicated against Google or organic orders." },
    { "footnote_id": "fn_dq_persistence", "slide_numbers": [8], "text": "Data-quality checks run in dbt build: 41 passed, 2 warnings, 0 errors. Failing rows for every test are persisted (store_failures: true) in the dq_failures schema of demo.duckdb for audit. Warnings do not block the report; any error blocks rendering." }
  ],
  "source_manifest_ref": {
    "path": "parquet/raw/_ingest_manifest.json",
    "sha256": "<64-hex>",
    "dbt_invocation_id": "<uuid>",
    "marts_exported_at": "2026-12-01T13:58:41Z"
  }
}
```

Payload invariants (model validators):

- `slides` has exactly 8 entries; `slide_number` equals list position + 1; `title` equals the exact section 6 title for that number.
- Every `footnote_ids` entry resolves to a `footnotes[].footnote_id`; Slides 4, 7, and 8 must carry `fn_overlap_ratio`, `fn_order_date_cohort`, and `fn_dq_persistence` respectively (Slide 3 also carries `fn_order_date_cohort`).
- `narrative.impact_bullets` has exactly 3 items; `next_month_actions` has 3-5.
- All chart `series[].values` lengths equal `len(categories)`; `engine` must be `matplotlib_300dpi` for Slides 3 and 5 and `native_pptx` for Slide 6.
- No string field may contain `@` followed by a domain (PII guard), checked recursively.

---

## 6. 8-Slide Monthly Agency Deck Wireframe Contract

### 6.1 Canvas, Grid, and Typography

| Property | Specification |
| :--- | :--- |
| Canvas | 16:9 widescreen, `13.333 in x 7.5 in` (`12192000 x 6858000` EMU) |
| Safe margins | Left/right `0.5 in`; top `0.4 in`; bottom `0.3 in` |
| Grid | 12 columns across `12.333 in` content width, `0.2 in` gutters (column width ~`0.844 in`) |
| Header zone | `y 0.40-1.15 in`: slide title (left), period label + client name (right) |
| Takeaway line | `y 1.15-1.50 in`: one-sentence `takeaway` from the payload |
| Body zone | `y 1.60-6.45 in` |
| Footnote zone | `y 6.50-6.95 in`: footnotes for the slide, separated by a hairline rule |
| Footer zone | `y 7.00-7.20 in`: `footer_text` left, client name center, `n / 8` right |

| Text role | Size | Weight | Color key |
| :--- | ---: | :--- | :--- |
| Slide 1 client name | 40 pt | Bold | `primary` |
| Slide title | 26 pt | Bold | `primary` |
| Takeaway | 15 pt | Regular | `text` |
| KPI value | 28 pt | Bold | `text` |
| KPI label | 11 pt | Regular | `muted` |
| KPI delta / RAG pill | 11 pt | Bold | `rag_*` / `accent` |
| Body / bullets | 14 pt | Regular | `text` |
| Table header / cells | 11 pt | Bold / Regular | `background` on `primary` / `text` |
| Chart labels (native and Matplotlib) | 10 pt | Regular | `muted` |
| Footnote | 9 pt | Regular | `muted` |
| Footer | 8 pt | Regular | `muted` |

Font handling: the renderer writes `font_stack[0]` (`Carlito`) as the typeface for all text runs; Matplotlib uses the same list via `rcParams["font.family"]`. `Carlito` is metric-compatible with Calibri, so an agency that prefers Office-native delivery may set `font_stack[0]: "Calibri"` without changing layout; CI QA then renders it with Carlito substitution. `Liberation Sans` and `Inter` are fallbacks installed in CI (`fonts-crosextra-carlito fonts-liberation fonts-inter`).

Reusable components:

- **KPI card:** rounded rectangle `2.3 in x 1.35 in`, `primary` left accent bar, label / value / delta row, RAG pill when `rag != "none"`.
- **Native table:** `python-pptx` table with every cell border set via explicit `a:lnL`/`a:lnR`/`a:lnT`/`a:lnB` XML (`0.75 pt`, `muted`), because built-in table styles render inconsistently in LibreOffice and Google Slides import.
- **Native chart:** `python-pptx` `CategoryChartData` with populated `c:strCache`/`c:numCache`, so LibreOffice, Keynote, and Google Slides display values without recalculation; data remains editable in PowerPoint.
- **Matplotlib picture:** PNG at exactly 300 DPI rendered at the placeholder's physical size (e.g. `7.9 in x 4.6 in` -> `2370 x 1380 px`), inserted without scaling, with `alt_text` set as the picture description and the source series written to the slide notes so the numbers remain editable.

### 6.2 Per-Slide Contract

| # | Exact title | Layout zones (12-col grid) | Elements | Engine | Mart bindings | Mandatory footnote |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Title & Reporting Period | Full-bleed `primary` band left (cols 1-7); logos right (cols 9-12) | Client name, "Monthly Performance Review", period label, agency name/logo, client logo or wordmark | Native `python-pptx` (text, shapes, pictures) | `brand.yaml`, `report_period` | - |
| 2 | Executive Summary | Overall RAG banner (cols 1-12); 4 KPI cards (3 cols each); 3 impact bullets (cols 1-7); Wins vs Risks two-column box (cols 8-12) | RAG banner, 4 primary KPI cards (MER, nCAC, Refund Rate, Overlap Ratio), 3 bullets, wins/risks | Native `python-pptx` | `mart_monthly_kpis`, `NarrativePayload` | - |
| 3 | Financial & Efficiency Health | 5 KPI cards in a row (cols 1-12, `y 1.6-2.95`); combo chart (cols 1-12, `y 3.1-6.4`) | Net Sales, Total Ad Spend, Blended MER, Blended CAC, Blended nCAC cards; 12-month Net Sales bars + Blended MER line (secondary axis) | KPI cards native; combo chart **Matplotlib 300-DPI** | `mart_monthly_kpis` (12 rows) | Order-Date Cohort Basis (`fn_order_date_cohort`) |
| 4 | Paid Channel Matrix | Channel matrix table (cols 1-8); Overlap Ratio KPI card + Blended MER card stacked (cols 9-12) | Meta / Google / Total rows: Spend, Platform Revenue, Platform ROAS, Spend Share, Break-Even ROAS; Overlap Ratio card with RAG | Native `python-pptx` (table + cards) | `mart_channel_matrix`, `mart_monthly_kpis` | **Overlap Ratio** (`fn_overlap_ratio`) |
| 5 | Meta Ads Deep Dive | Combo chart (cols 1-7); top-campaigns table (cols 8-12) | 12-month Meta Spend bars + Platform ROAS line; top 5 campaigns by spend (Spend, Platform ROAS, CTR, CPA) | Combo chart **Matplotlib 300-DPI**; table native | `mart_channel_matrix` (`channel = 'meta'`), `mart_meta_campaigns` | Meta attribution window (`fn_meta_attribution`) |
| 6 | Google Ads Deep Dive | Segment table (cols 1-6); single-series bar chart (cols 7-12) | Brand / Non-Brand / Shopping / PMax rows: Spend, Conv. Value, Platform ROAS, CPC; bar chart of Platform ROAS by segment with data labels | Native `python-pptx` table + **native single-series bar chart** (explicit XML borders, populated chart caches) | `mart_google_campaigns` (aggregated by `segment`) | - |
| 7 | Product, Promo & Refund Health | Top-SKU table (cols 1-7); promo KPI cards (cols 8-12, top); refund anomaly callout (cols 8-12, bottom) | Top 8 SKUs by net line sales (Units, Net Line Sales, Refund Rate, highlighted anomaly row); Discounted vs Full-Price AOV, Discount Rate; refund callout from `AnomalyAlert` | Native `python-pptx` | `mart_product_refund_health`, `mart_monthly_kpis` | **Order-Date Cohort Basis** (`fn_order_date_cohort`) + SKU allocation (`fn_sku_refund_allocation`) |
| 8 | Next-Month Action Plan & Data-Quality Scorecard | Action-plan table (cols 1-7); DQ scorecard (cols 8-12): status pill, pass/warn/error counts, check table, exclusion stats | 3-5 actions (Priority, Action, Owner, Metric, Target); DQ check rows with status | Native `python-pptx` | `NarrativePayload.next_month_actions`, `mart_dq_scorecard`, `run_results.json` via `DqScorecard` | **DQ Scorecard & test-failure persistence** (`fn_dq_persistence`) |

### 6.3 Per-Slide Rendering Rules

1. **Title & Reporting Period** - Agency logo top-right (max `2.0 in x 0.8 in`, aspect preserved); text wordmark in `primary` when `logo_path` is null. No footnote zone; footer shows `footer_text` only.
2. **Executive Summary** - Banner color equals `overall_rag`. KPI cards ordered MER, nCAC, Refund Rate, Overlap Ratio. Bullets render `impact_bullets[].text` verbatim with a RAG dot per bullet. Wins and risks each capped at 3 lines; overflow is truncated by the narrative layer, never by the renderer.
3. **Financial & Efficiency Health** - Matplotlib combo: bars in `primary`, MER line in `secondary` with markers, dashed horizontal line at `target_mer` on the secondary axis, flagship month bar highlighted at full opacity (others 70%). Footnote zone prints `fn_order_date_cohort` verbatim.
4. **Paid Channel Matrix** - Platform ROAS cells below `break_even_roas` are tinted `rag_red`. Overlap card RAG uses `targets.max_overlap_ratio`. The Overlap Ratio footnote is mandatory and is printed even when the ratio is below 1.5x (text variant: "within expected range"), so the method is always disclosed.
5. **Meta Ads Deep Dive** - Matplotlib combo with spend bars (`primary`) and Platform ROAS line (`secondary`) plus a dashed break-even line. Table rows sorted by spend descending, max 5; campaigns with `platform_campaign_id = 'unmapped'` never appear (they are a Slide 8 DQ item).
6. **Google Ads Deep Dive** - Native bar chart: one series, 4 categories in fixed order Brand, Non-Brand, Shopping, PMax, bar fill `primary`, data labels `0.00"x"`, value axis starting at 0, gridlines `muted`. Chart caches populated and asserted by a renderer test that parses `ppt/charts/chart*.xml`.
7. **Product, Promo & Refund Health** - Anomaly SKU row highlighted with `rag_red` text when its `refund_rate > max_refund_rate`. Callout box uses `rag_amber` border for `warn`, `rag_red` for `error`. Footnote zone prints `fn_order_date_cohort` then `fn_sku_refund_allocation`.
8. **Next-Month Action Plan & Data-Quality Scorecard** - DQ status pill: `pass` green, `warn` amber, `error` red (an `error` status never reaches rendering because `exodus run` stops first; the pill state exists for forced `--allow-dq-errors` debug renders, which also stamp "DRAFT - DATA QUALITY ERRORS" in the header). Check table lists every `warn`/`error` check plus reconciliation and overlap checks even when passing. Footnote `fn_dq_persistence` is mandatory and states counts, `store_failures: true`, and the `dq_failures` schema location.

### 6.4 Visual QA Contract

- `exodus qa-png` converts the `.pptx` with headless LibreOffice using `-env:UserInstallation=file:///tmp/lo-<uuid>` (fresh profile per invocation, deleted afterwards), then `pdftoppm -png -r 150` into `output/slides/slide-<n>.png`.
- QA asserts: exactly 8 PNGs; each `2000 x 1125 px` (+-2 px) at 150 DPI; no slide is blank (non-background pixel ratio above a minimum); fonts reported by `pdffonts` include `Carlito` and contain no unexpected substitution.
- LibreOffice and Poppler are QA and optional PDF export only; `exodus render` builds the `.pptx` without them.
