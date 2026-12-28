# ADR-001: dbt Transformation Engine Selection

- **Status:** Accepted -- Day-1 Architect Sign-Off
- **Date:** 2026-12-28
- **Decision Scope:** SQL transformation runtime, pre-dbt ingestion boundary, and client warehouse isolation for `project-exodus`

---

## Context

Project Exodus transforms exported E-Commerce / DTC agency CSVs (Shopify Orders, Meta Ads, Google Ads, and a campaign-to-UTM mapping seed) into reconciled blended KPIs (`MER`, `ROAS`, `AOV`, `CAC`/`nCAC`, `Overlap Ratio`, and order-date cohort `Refund Rate`) inside an embedded DuckDB warehouse.

The repository must satisfy three practical constraints during its 7-day MVP build:
1. Run deterministically and at `$0` cost on Linux (WSL2 Ubuntu and GitHub Actions `ubuntu-latest`) using Python 3.12+ managed by `uv`.
2. Enforce strict tenant isolation across multiple agency clients without hitting DuckDB's single-writer file lock.
3. Preserve a clean migration seam to future engines (`dbt v2 / dbt-oss` and BigQuery) without rewriting business logic or accumulating adapter-specific lock-in.

As of late 2026, two viable open-source dbt runtimes target DuckDB: the mature `dbt-core` 1.x ecosystem with `dbt-duckdb`, and the emerging `dbt v2 / dbt-oss` runtime. Public GitHub tracking issues confirm that `dbt-oss` still carries active DuckDB parity gaps around extensions (`dbt-labs/dbt#14393`) and `read_csv()` ingestion semantics (`dbt-labs/dbt#14513`).

---

## Decision Drivers

- **Zero-surprise MVP reliability:** Deterministic, well-documented builds across local WSL2 Ubuntu and CI within a 7-day build budget.
- **CSV wart resilience:** Real Shopify, Meta Ads, and Google Ads exports contain dynamic headers, currency prefixes, preamble metadata lines, trailing totals, and blank order-level columns on multi-item rows.
- **Portability to Phase 2:** Minimal friction when adopting `dbt-oss` after DuckDB parity stabilizes, or adding a BigQuery warehouse adapter (dataset-per-client).
- **Strict multi-tenant isolation:** Safe concurrent or sequential runs for different `client_slug` workspaces with zero cross-client table exposure.
- **Pure SQL auditability:** Readable, ANSI-oriented SQL models that analysts and agency stakeholders can inspect, fork, and verify without opaque Python transformations.

---

## Options Evaluated

### Option A: `dbt-core` 1.x + `dbt-duckdb` (Pure SQL + Pre-dbt Python Ingest)

- **Pros:**
  - Mature, battle-tested adapter with predictable `dbt build`, `dbt test`, `store_failures: true`, macro dispatch, and artifact generation (`manifest.json`, `run_results.json`).
  - Clean separation of concerns: `src/exodus/ingest/` handles fragile dynamic CSV parsing and emits canonical raw Parquet before dbt runs.
  - Supports thin macro abstraction (`client_parquet_source()` and `sql_compat.sql`) so models remain portable across DuckDB and BigQuery.
- **Cons:**
  - Does not yet benefit from `dbt v2 / dbt-oss` performance or parser advances.
  - Requires disciplined linting/review to avoid creeping DuckDB-only syntax or `dbt-duckdb` Python model usage.

### Option B: `dbt v2 / dbt-oss` (Day-1 Adoption)

- **Pros:**
  - Forward-looking runtime aligned with dbt Labs' next-generation direction.
  - Potential long-term speed and static analysis improvements once adapter parity completes.
- **Cons:**
  - Verified late-2026 DuckDB tracking gaps prevent reliable Day-1 MVP adoption:
    - `dbt-labs/dbt#14393`: incomplete DuckDB extension support parity.
    - `dbt-labs/dbt#14513`: incomplete `read_csv()` parity and CSV ingestion edge cases.
  - Higher debugging risk during a tight 7-day MVP sprint, diverting time from KPI reconciliation and deck rendering fidelity.

---

## Decision

Adopt **`dbt-core` 1.x + `dbt-duckdb`** for the Project Exodus MVP, paired with:
1. A **pre-dbt Python ingest layer** (`src/exodus/ingest/`) that normalizes raw CSV warts into canonical raw Parquet plus `_ingest_manifest.json`.
2. A **strict pure ANSI/DuckDB SQL guardrail** inside `dbt/` with **zero `dbt-duckdb` Python models** permitted in MVP.
3. **Database-per-client isolation** keyed by `client_slug`, storing each client's DuckDB file at:
   `<clients_root>/<client_slug>/warehouse/<client_slug>.duckdb`.

Root resolution uses `--clients-root` or `EXODUS_CLIENTS_ROOT` (default `./clients`; any real client data should reside outside Git or inside gitignored `./clients_local/`).

---

## Pure ANSI/DuckDB SQL Guardrail & Pre-dbt Ingest Separation

### 1. Pre-dbt Ingest Layer (`src/exodus/ingest/`)

Rather than pushing messy CSV parsing into dbt `read_csv()` calls (which also increases exposure to SQL dialect quirks and `dbt-labs/dbt#14513`), `exodus ingest` normalizes source files before dbt runs:

- **Shopify Orders (`shopify_orders.csv`):** Preserves `_source_row_num` ordering so blank order-level financial columns on continuation line items can be forward-filled deterministically per `order_id`, and hashes `Email` into salted SHA-256 `customer_key` before writing Parquet so raw PII never enters Parquet or DuckDB.
- **Meta Ads (`meta_ads.csv`):** Detects dynamic currency spend headers matching `^Amount spent \(([A-Z]{3})\)$`, extracts the ISO code into `account_currency`, and renames the numeric spend field to canonical `amount_spent_raw`.
- **Google Ads (`google_ads.csv`):** Performs dynamic header-row detection by scanning past the 2 metadata preamble lines to locate the header row containing `"Campaign"`, strips trailing summary rows, and normalizes formatted currency/percentage strings.
- **Outputs:** Lands typed canonical raw Parquet files and `_ingest_manifest.json` (checksums, row counts, detected currency, header offsets) under `<clients_root>/<client_slug>/parquet/raw/`.

### 2. Pure SQL dbt Medallion Architecture

All dbt models consume canonical raw Parquet via thin macros (`client_parquet_source()` and `sql_compat.sql`) and contain pure SQL only:

| Layer | Materialization | Models | Responsibility |
| :--- | :--- | :--- | :--- |
| `raw` | view | `raw_shopify_orders`, `raw_meta_ads`, `raw_google_ads`, `raw_campaign_utm_map` | Bind client-scoped Parquet files and seed via `client_parquet_source()` |
| `staging` | view | `stg_shopify_orders`, `stg_shopify_order_items`, `stg_meta_ads`, `stg_google_ads` | Cast types, forward-fill order fields (including ingest-hashed `customer_key`), normalize UTMs/sentinels, exclude voided/pending orders |
| `intermediate` | view / ephemeral-eligible SQL | `int_daily_channel_spend`, `int_orders_attributed`, `int_daily_blended_metrics`, `int_product_performance` | Align daily grains, apply campaign-to-UTM mapping, allocate order-level `Discount Amount` proportionally to line items |
| `marts` | table (exported to `parquet/marts/`) | `mart_monthly_kpis`, `mart_channel_matrix`, `mart_meta_campaigns`, `mart_google_campaigns`, `mart_product_refund_health`, `mart_dq_scorecard` | Power KPI reconciliation, executive narrative rules, and `DeckPayload` generation |

### 3. Forbidden in MVP

- **`dbt-duckdb` Python models are explicitly forbidden** in the MVP. Any procedural CSV parsing, hashing helpers, or post-mart rendering belongs strictly in `src/exodus/` (pre-dbt `ingest/` or post-dbt `narrative/` and `render/`).
- **No shared multi-tenant DuckDB file.** One `.duckdb` file per `client_slug` prevents DuckDB single-writer lock contention during parallel client builds and structurally blocks cross-tenant queries.
- **No raw PII in marts.** Customer uniqueness (`Blended CAC`, `Blended nCAC`) operates strictly on SHA-256 `customer_key`.

### 4. Portable SQL Conventions

- Isolate dialect-sensitive expressions (safe division, date truncation, regex extraction, Parquet source binding) inside `dbt/macros/sql_compat.sql` and `dbt/macros/client_parquet_source.sql`.
- Express reconciliation assertions as standard dbt tests with `store_failures: true`, including `sum(line_item_net) == sum(order_subtotal)` within `+-0.5%`, `refunded_amount <= total`, and `Overlap Ratio` guardrails (warn outside `0.8-2.0` or `> 1.5`; hard error only on impossible bounds `< 0` or `> 5.0`).

---

## Consequences

### Positive

- **Fast, reliable MVP delivery:** `dbt-core` 1.x + `dbt-duckdb` avoids unblocking issues in `dbt-oss` while keeping the entire pipeline `$0` and reproducible.
- **Resilient ingestion boundary:** Source CSV quirks are validated once in Python and recorded in `_ingest_manifest.json`, keeping SQL models clean and easy to audit.
- **Strong tenant isolation:** Per-client `<client_slug>.duckdb` files eliminate lock contention and cross-client leakage.
- **Zero Python-model lock-in:** Pure SQL marts translate cleanly to BigQuery or `dbt-oss`.

### Negative

- **Two-stage execution:** Users run `exodus ingest` prior to `exodus run` (though CLI ergonomics orchestrate cleanly).
- **Deferred `dbt-oss` features:** MVP does not use `dbt v2` parser/engine optimizations on Day 1.

### Risks & Mitigations

| Risk | Mitigation |
| :--- | :--- |
| DuckDB-specific SQL syntax creeps into `staging`/`intermediate`/`marts` | Route dialect-specific functions through `sql_compat.sql`; review new macros for ANSI/BigQuery compatibility. |
| Large multi-client runs accumulate disk artifacts | Partition cleanly under `<clients_root>/<client_slug>/` so obsolete client outputs can be pruned safely without touching other tenants. |
| Line-item fan-out silently inflates revenue | Mandatory dbt reconciliation test asserts `sum(line_item_net) == sum(order_subtotal)` within `+-0.5%` after proportional discount allocation. |

---

## Phase-2 Migration Path

1. **Migration to `dbt v2 / dbt-oss`:** Re-evaluate adoption once `dbt-labs/dbt#14393` (DuckDB extensions) and `dbt-labs/dbt#14513` (`read_csv()` parity) are resolved and verified against the Project Exodus test suite. Because ingestion already runs pre-dbt and models use pure SQL, migration should primarily affect runner invocation and project configuration rather than SQL semantics.
2. **BigQuery Warehouse Adapter (Dataset-per-Client):** Swap DuckDB target settings in `profiles.yml` for a BigQuery dataset-per-client target, provide BigQuery implementations inside `sql_compat.sql`, and map `client_parquet_source()` to external/loaded raw tables populated by `src/exodus/ingest/` or Phase-2 `dlt` API connectors.

---

## Verification / Optional Non-Blocking CI Check

- **Blocking MVP CI gate (planned Days 2-5):**
  `uv run dbt build --project-dir dbt --profiles-dir dbt` executes against the deterministic `demo` client (`Solstice Botanics`, seed `20261101`) after `exodus generate-demo` and `exodus ingest`, exporting verified marts to `clients/demo/parquet/marts/`.
- **Optional non-blocking compatibility smoke check (deferred):**
  A future `continue-on-error: true` CI job may run a `dbt-oss` parse/compile check against `dbt/` once installation artifacts stabilize, giving early visibility into when `#14393` and `#14513` stop blocking Project Exodus without gating MVP merges.

---

## Related Docs

- [SYSTEM_DESIGN.md](../SYSTEM_DESIGN.md)
- [DATA_CONTRACTS.md](../DATA_CONTRACTS.md)
- [ADR-002: Presentation Rendering Engine & Visual QA Stack](./002-pptx-engine.md)
- [ADR-003: Narrative Engine & BYOK LLM Interface](./003-narrative-byok-interface.md)
