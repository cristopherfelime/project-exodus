# Project Exodus - System Design

| Field | Value |
| :--- | :--- |
| Document | `docs/SYSTEM_DESIGN.md` (Slice A of the Day-1 design pack) |
| Status | Accepted -- Day-1 Architect Sign-Off (2026-12-28) |
| Scope | 7-day MVP: CSV-only, local/CI, `$0` runtime, synthetic demo client |
| Companion docs | [DATA_CONTRACTS.md](DATA_CONTRACTS.md), [ADR-001 dbt engine](adr/001-dbt-engine.md), [ADR-002 PPTX engine](adr/002-pptx-engine.md), [ADR-003 narrative BYOK interface](adr/003-narrative-byok-interface.md), [README](../README.md) |

> No implementation code under `src/`, `dbt/`, or `site/` is written until this document,
> `DATA_CONTRACTS.md`, and ADR-001..003 are approved. Every name, path, KPI formula, and
> threshold in this document is a contract that the implementation and tests must honor.

---

## 1. Executive Overview & Architectural Principles

### 1.1 What Exodus does

Project Exodus turns three messy CSV exports that every DTC growth agency already has -
**Shopify Orders**, **Meta Ads**, and **Google Ads** - into a reconciled, tested DuckDB
warehouse and then into an **editable, white-label, 8-slide monthly `.pptx` client deck**.
The deck reports blended, Shopify-truth KPIs (Net Sales, Blended MER, Platform ROAS,
Overlap Ratio, AOV, Blended CAC / nCAC, Refund Rate) alongside platform-reported numbers,
and closes with a data-quality scorecard so the agency can defend every number it shows.

A static **Astro 7.x** showcase at `exodus.<domain>.me` publishes the exact slide PNGs and
the downloadable demo deck produced by CI, so the portfolio proof is always the real output
of the pipeline, never a hand-made mockup.

### 1.2 Demo client (public, fully synthetic)

| Attribute | Value |
| :--- | :--- |
| `client_slug` | `demo` |
| Brand (fictional DTC) | `Solstice Botanics` |
| White-label agency (fictional) | `Northstar Growth Studio` |
| Currency | `USD` |
| Reporting timezone | `America/New_York` |
| Data window | 12 months, `2025-12` .. `2026-11` |
| Default flagship month | `2026-11` (MoM comparison vs `2026-10`) |
| Deterministic PRNG seed | `20261101` |

### 1.3 Architectural principles

1. **Spec-driven.** Design docs, data contracts, and ADRs are written and signed off before
   code. Tests are derived from the contracts (column names, grains, KPI formulas,
   thresholds), not from the implementation.
2. **`$0` local/CI MVP.** Everything runs on WSL2 Ubuntu / GitHub Actions `ubuntu-24.04`
   with open-source tooling: Python 3.12+ via `uv`, DuckDB, `dbt-core` 1.x + `dbt-duckdb`,
   `python-pptx`, Matplotlib, LibreOffice, Poppler, Astro, and Cloudflare Workers Static
   Assets (free tier). No paid SaaS, no cloud warehouse, no mandatory LLM spend.
3. **Privacy / synthetic-only boundary.** Git contains only synthetic demo config, seed,
   and compact wart samples (`clients/demo/brand.yaml`, `clients/demo/seeds/`,
   `clients/demo/samples/`); full 12-month `clients/demo/raw/*.csv` files are gitignored
   and regenerated deterministically by `exodus generate-demo`. Real client inputs live
   outside the repository or under the gitignored `clients_local/`. Customer identity is
   reduced to a salted SHA-256 `customer_key` during pre-dbt ingest; raw emails never enter
   Parquet, DuckDB, or marts.
4. **Per-client isolation.** Each `client_slug` owns its own config, raw files, Parquet
   snapshots, DuckDB file, and output folder. There is no shared multi-tenant database.
5. **Pure SQL transforms.** dbt models are ANSI/DuckDB SQL only (no `dbt-duckdb` Python
   models); adapter-specific syntax is confined to two thin macro files so a future
   BigQuery or `dbt-oss` migration is a `profiles.yml` + macro swap (see ADR-001).
6. **Decoupled presentation.** Marts produce a `MartSnapshot`; a narrative layer produces a
   versioned `DeckPayload` (`schema_version: "1.0.0"`); renderers consume only the payload.
   Upstream SQL and narrative logic never know which renderer is used (see ADR-002).
7. **Deterministic by default.** The default narrative engine is rule-based. An optional
   bring-your-own-key LLM adapter is gated by a numeric fidelity check with automatic
   fallback to the rules output (see ADR-003).
8. **Fail loudly on data quality.** Reconciliation failures with `error` severity stop the
   run before rendering; `warn` results are surfaced on Slide 8 and in the Executive
   Summary risk bullets.
9. **LibreOffice is QA only.** Headless LibreOffice is used exclusively for visual QA and
   optional PDF export, always with an isolated profile. It is never required to build the
   `.pptx`.

---

## 2. End-to-End Architecture Diagram

```mermaid
flowchart TD
    GEN["exodus generate-demo (seed 20261101)"]

    subgraph INPUTS["Client inputs: clients_root / client_slug"]
        CSV1["raw/shopify_orders.csv"]
        CSV2["raw/meta_ads.csv"]
        CSV3["raw/google_ads.csv"]
        SEED["seeds/campaign_utm_map.csv"]
        BRAND["brand.yaml"]
    end

    GEN --> CSV1
    GEN --> CSV2
    GEN --> CSV3
    GEN --> SEED
    GEN --> BRAND

    ING["src/exodus/ingest (exodus ingest)"]
    CSV1 --> ING
    CSV2 --> ING
    CSV3 --> ING
    SEED --> ING

    PRAW["parquet/raw: canonical Parquet + _ingest_manifest.json"]
    ING --> PRAW

    subgraph WH["DuckDB warehouse/client_slug.duckdb via dbt-core 1.x + dbt-duckdb"]
        RAWV["raw views"]
        STGV["stg views"]
        INTM["int models"]
        MARTT["mart tables"]
        DQT["dbt tests + store_failures audit"]
        RAWV --> STGV
        STGV --> INTM
        INTM --> MARTT
        MARTT -.-> DQT
    end

    PRAW --> RAWV
    PMART["parquet/marts: exported mart Parquet"]
    MARTT --> PMART

    SNAP["MartSnapshot (Pydantic v2)"]
    PMART --> SNAP
    DQT --> SNAP
    BRAND --> SNAP

    NE["NarrativeEngine: rules (default) or llm (BYOK)"]
    SNAP --> NE

    DP["DeckPayload v1.0.0: output/deck_payload_YYYY-MM.json"]
    NE --> DP

    PPTXR["PptxRenderer: python-pptx native + Matplotlib 300-DPI"]
    DP --> PPTXR
    P2R["GoogleSlidesRenderer / PptxGenJsRenderer (Phase 2)"]
    DP -.-> P2R

    DECK["output/client_slug_YYYY-MM.pptx"]
    PPTXR --> DECK

    LO["Headless LibreOffice, isolated profile /tmp/lo-UUID"]
    DECK --> LO
    PNG["pdftoppm -png -r 150: output/slides"]
    LO --> PNG

    SITE["site/ Astro 7.x static build"]
    PNG --> SITE
    DECK --> SITE
    CF["Cloudflare Workers Static Assets: exodus.domain.me"]
    SITE --> CF
```

**Stage-to-command mapping**

| Stage | CLI command | Reads | Writes |
| :--- | :--- | :--- | :--- |
| Synthetic generation | `exodus generate-demo` | seed `20261101` | `clients/demo/{brand.yaml,raw/,seeds/}` |
| Pre-dbt ingest | `exodus ingest` | `raw/*.csv`, `seeds/*.csv` | `parquet/raw/*.parquet`, `parquet/raw/_ingest_manifest.json` |
| Transform + test + payload | `exodus run` | `parquet/raw/` | `warehouse/<client_slug>.duckdb`, `parquet/marts/`, `output/deck_payload_<YYYY-MM>.json` |
| Render | `exodus render` | `output/deck_payload_<YYYY-MM>.json` | `output/<client_slug>_<YYYY-MM>.pptx` |
| Visual QA | `exodus qa-png` | `output/<client_slug>_<YYYY-MM>.pptx` | `output/slides/slide-1.png` .. `slide-8.png` (+ optional PDF) |

All commands accept `--client <client_slug>` (default `demo`), `--clients-root <path>`
(or `EXODUS_CLIENTS_ROOT`, default `./clients`), and `--month <YYYY-MM>` where relevant
(default `2026-11` for the demo). `exodus run` accepts `--narrative rules|llm`
(default `rules`).

---

## 3. Repository & Module Layout

```text
project-exodus/
  README.md                         # quickstart, demo screenshots, offer summary
  pyproject.toml                    # uv-managed; console script `exodus = exodus.cli:app`
  uv.lock
  .gitignore                        # AGENTS/, clients_local/, runtime outputs, secrets
  .env.example                      # documents EXODUS_* variables only, no values
  docs/
    SYSTEM_DESIGN.md                # this document
    DATA_CONTRACTS.md               # CSV, Parquet, mart, and DeckPayload contracts
    adr/
      001-dbt-engine.md
      002-pptx-engine.md
      003-narrative-byok-interface.md
  clients/                          # committed: synthetic demo config, seed & samples only
    demo/
      brand.yaml
      seeds/campaign_utm_map.csv
      samples/{shopify_orders_sample.csv,meta_ads_sample.csv,google_ads_sample.csv}
      raw/                          # gitignored: regenerated via `exodus generate-demo`
      warehouse/                    # gitignored runtime: demo.duckdb, dbt_target/
      parquet/{raw,marts}/          # gitignored runtime
      output/                       # gitignored runtime: payload JSON, .pptx, slides/
  src/exodus/
    __init__.py
    cli.py                          # Typer app: generate-demo, ingest, run, render, qa-png
    config/
      brand.py                      # BrandConfig (Pydantic v2) loaded from brand.yaml
      workspace.py                  # ClientWorkspace: slug validation + path resolution
    demo/
      generator.py                  # seeded 12-month synthetic generator with CSV warts
    ingest/
      shopify.py                    # _source_row_num preservation, line-item rows
      meta.py                       # Amount spent (CUR) header -> amount_spent_raw + account_currency
      google.py                     # dynamic header-row detection ("Campaign")
      manifest.py                   # _ingest_manifest.json (row counts, hashes, schema)
    warehouse/
      dbt_runner.py                 # programmatic dbtRunner invocation per client
      run_results.py                # parses run_results.json into DQ results
    marts/
      reader.py                     # MartReader: Parquet marts -> MartSnapshot
      snapshot.py                   # MartSnapshot models
    narrative/
      base.py                       # NarrativeEngine protocol
      rules.py                      # DeterministicRuleEngine
      llm.py                        # ByokLlmNarrativeAdapter + numeric fidelity check
    payload/
      models.py                     # DeckPayload v1.0.0 (Pydantic v2)
      builder.py                    # MartSnapshot + narrative + brand -> DeckPayload
      formatting.py                 # single source of number/currency/percent formatting
    render/
      base.py                       # DeckRenderer protocol
      pptx_renderer.py              # PptxRenderer (python-pptx)
      pptx_xml.py                   # explicit table borders, chart cache helpers
      charts.py                     # Matplotlib 300-DPI combo charts (Slides 3 and 5)
      fonts.py                      # font stack resolution and checks
    qa/
      libreoffice.py                # isolated headless conversion
      png_checks.py                 # page count and non-blank assertions
  dbt/
    dbt_project.yml                 # vars: client slug, month, DQ thresholds
    profiles.yml                    # env-var-driven per-client DuckDB path
    macros/
      sql_compat.sql                # adapter-neutral helpers (safe_divide, try_cast, ...)
      client_parquet_source.sql     # client-scoped Parquet source resolution
      export_mart_parquet.sql       # mart post-hook: COPY to parquet/marts
    models/
      raw/                          # raw_* views
      staging/                      # stg_* views
      intermediate/                 # int_* models
      marts/                        # mart_* tables
    tests/
      generic/                      # in-repo generic tests (no package dependency)
      singular/                     # reconciliation and anomaly tests
  tests/                            # pytest
    unit/                           # ingest parsers, slug validation, formatting, narrative
    contract/                       # DeckPayload schema, mart column contracts
    golden/                         # byte-stable deck_payload_2026-11.json snapshot
    integration/                    # generate-demo -> ingest -> run -> render smoke test
  site/                             # Astro 7.x static showcase (Node isolated here only)
    astro.config.mjs                # output: "static"
    wrangler.jsonc                  # Workers Static Assets, custom domain route
    package.json
    src/
    public/
      slides/                       # CI-copied PNGs (gitignored)
      downloads/                    # CI-copied demo .pptx (gitignored)
  .github/workflows/
    ci.yml                          # lint/test -> pipeline -> visual QA -> site build -> deploy
  AGENTS/                           # GITIGNORED: local agent coordination and logs
  clients_local/                    # GITIGNORED: optional in-repo home for real clients
```

**Boundary rules**

- `src/exodus/render/` imports only `exodus.payload.models`; it must never import from
  `marts`, `warehouse`, or `narrative`.
- `src/exodus/narrative/` imports `marts.snapshot` and `payload.models`, never DuckDB.
- `src/exodus/marts/reader.py` reads exported Parquet marts, not the DuckDB file, so the
  presentation layer is independent of the warehouse adapter and never holds a DuckDB lock.
- Node/npm exists only under `site/`; the Python pipeline has zero Node dependency.

---

## 4. Multi-Tenant `client_slug` Isolation Model

### 4.1 Partitioning

Every artifact is partitioned by `client_slug` under a single resolved `clients_root`:

```text
<clients_root>/<client_slug>/
  brand.yaml
  raw/{shopify_orders.csv,meta_ads.csv,google_ads.csv}
  seeds/campaign_utm_map.csv
  warehouse/<client_slug>.duckdb
  warehouse/dbt_target/            # per-client dbt --target-path / --log-path
  parquet/raw/                     # canonical raw Parquet + _ingest_manifest.json
  parquet/marts/                   # exported mart Parquet
  output/deck_payload_<YYYY-MM>.json
  output/<client_slug>_<YYYY-MM>.pptx
  output/slides/                   # QA PNGs
```

| Dimension | Isolation mechanism |
| :--- | :--- |
| Config | One `brand.yaml` per client; its `client_slug` field must equal the directory name. |
| Raw files | CSVs and seeds live only inside the client folder; no shared seed directory. |
| Parquet | `client_parquet_source()` resolves paths from `exodus_clients_root` + `exodus_client_slug` vars; a model cannot reference another client's files. |
| Warehouse | One DuckDB file per client: `warehouse/<client_slug>.duckdb`. |
| dbt artifacts | `--target-path` and `--log-path` redirected to `warehouse/dbt_target/` so concurrent clients never overwrite each other's `run_results.json` or `manifest.json`. |
| Outputs | Payload, deck, and PNGs written only to the client's `output/`. |

### 4.2 DuckDB single-writer lock elimination

DuckDB permits a single read-write process per database file. A shared multi-tenant file
would serialize all client runs and risk cross-tenant reads. With one file per client:

- Runs for different clients are embarrassingly parallel (shell `xargs -P`, CI matrix, or
  a future job runner) with no lock contention.
- Two concurrent runs of the **same** client are prevented by an advisory lock file
  `warehouse/.exodus.lock` acquired by `exodus run` (fail fast with a clear message).
- The presentation layer reads Parquet marts, so rendering and QA never open the DuckDB
  file and cannot collide with a transform in progress.

### 4.3 External `--clients-root` guardrail

- Resolution order: `--clients-root` flag, then `EXODUS_CLIENTS_ROOT`, then `./clients`.
- `./clients` is intended for the synthetic `demo` client only. For any `client_slug` other
  than `demo`, the CLI requires the resolved client directory to be either **outside the
  repository** or **ignored by Git** (verified with `git check-ignore`); otherwise it exits
  non-zero with guidance to use an external path or the gitignored `./clients_local/`.
- `.gitignore` additionally ignores `clients/*` except the explicit demo input whitelist,
  plus all `*.duckdb`, `*.parquet`, `*.pptx`, and `*.pdf` files as defense in depth.

### 4.4 Slug validation and path-traversal protection

Implemented once in `exodus.config.workspace.ClientWorkspace` and used by every command:

1. `client_slug` must match `^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$` (lowercase, digits,
   inner hyphens, 1-40 chars). Rejects `..`, `/`, `\`, whitespace, dots, and uppercase.
2. Reserved names rejected: `con`, `nul`, `prn`, `aux`, `tmp`, `shared`, `all`.
3. Every derived path is built with `pathlib`, then `resolve(strict=False)` and asserted
   `is_relative_to(clients_root.resolve())`. Symlinks that escape the client root fail.
4. `brand.yaml` `client_slug` must equal the directory slug (prevents copy-paste configs
   rendering one client's branding with another client's data).
5. The same validated values are passed to dbt as `--vars` and environment variables; dbt
   never derives paths from untrusted strings.

---

## 5. Pre-dbt Ingestion & DuckDB/dbt Medallion DAG

### 5.1 Why a pre-dbt ingest step

Real exports have structural warts that are awkward or adapter-specific in SQL (dynamic
header rows, dynamic column names, positional row semantics). `src/exodus/ingest/` resolves
only these structural issues and lands **canonical, typed-as-text raw Parquet**; all
business logic (casting, cleaning, deduplication, KPI math) stays in dbt SQL.

| Source | Structural wart handled in ingest | Canonical output |
| :--- | :--- | :--- |
| Shopify Orders | One row per line item; order-level financials only on the first row of each order. Row order carries meaning. | `shopify_orders.parquet` with `_source_row_num` (1-based file order) preserved so staging can forward-fill order-level fields deterministically. |
| Meta Ads | Currency embedded in the header, e.g. `Amount spent (USD)`. | Header matched by `^Amount spent \(([A-Z]{3})\)$`; value column renamed `amount_spent_raw`, captured code written to `account_currency`. Exactly one match required, else fail. |
| Google Ads | Two metadata preamble lines (report title, date range) before the header. | Header row detected dynamically as the first row whose cells include `"Campaign"` (bounded scan of the first 10 lines); preamble preserved in the manifest. |
| Campaign UTM map | Seed CSV per client. | `campaign_utm_map.parquet`. |

Every ingest writes `parquet/raw/_ingest_manifest.json` containing, per file: source path
relative to the client root, SHA-256 of the source bytes, detected header row, detected
currency, row counts (`rows_read`, `rows_filtered`, `rows_emitted`), dropped non-allowlisted
columns, and ingest tool version. Ingest strips only structural summary rows (Meta blank
`Campaign ID` / `Total` footer rows and Google `Total:` rows, counted in
`rows_filtered.summary`) and hashes Shopify `Email` into `customer_key` (zero raw PII in
Parquet); `--` sentinels and formatted strings stay untouched for staging SQL casts, while
dbt test `DQ-06` backstops summary-row exclusion. A dbt singular test asserts raw view row
counts equal manifest `rows_emitted`.

### 5.2 dbt discipline

- `dbt-core` 1.x + `dbt-duckdb`; **pure ANSI/DuckDB SQL; no Python models**.
- Adapter-specific syntax is confined to:
  - `macros/sql_compat.sql`: `exodus_safe_divide(n, d)` (returns null on zero/null
    denominator), `exodus_try_cast(expr, type)`, `exodus_url_decode(expr)`,
    `exodus_regexp_extract(expr, pattern, group)`, `exodus_month_start(ts)`,
    `exodus_to_reporting_tz(ts)`, `exodus_sha256(expr)`.
  - `macros/client_parquet_source.sql`: `client_parquet_source(name)` expands to
    `read_parquet('<clients_root>/<client_slug>/parquet/raw/<name>.parquet')` from vars.
    In a BigQuery adapter it would instead resolve to a dataset-per-client source.
- `macros/export_mart_parquet.sql`: post-hook on every mart issuing
  `COPY (SELECT * FROM {{ this }}) TO '<client>/parquet/marts/<model>.parquet' (FORMAT PARQUET)`;
  isolated so another adapter can substitute its own export or a no-op.
- Materializations: `raw` and `staging` = `view`; `intermediate` = `view` (promoted to
  `table` only if profiling demands it); `marts` = `table`.
- `tests: +store_failures: true` with `+schema: dq_failures` project-wide; failing rows
  land in the per-client `dq_failures` schema inside the same DuckDB file for drill-down.
- `profiles.yml` resolves the DuckDB path from environment variables set by the CLI:
  `{{ env_var('EXODUS_CLIENTS_ROOT') }}/{{ env_var('EXODUS_CLIENT_SLUG') }}/warehouse/{{ env_var('EXODUS_CLIENT_SLUG') }}.duckdb`.
- `exodus run` invokes dbt via the programmatic `dbtRunner` API with
  `build --vars {...} --target-path <client>/warehouse/dbt_target --log-path <client>/warehouse/dbt_target/logs`.

### 5.3 Medallion layers

```mermaid
flowchart LR
    subgraph RAW["raw (views)"]
        R1["raw_shopify_orders"]
        R2["raw_meta_ads"]
        R3["raw_google_ads"]
        R4["raw_campaign_utm_map"]
    end
    subgraph STG["staging (views)"]
        S1["stg_shopify_orders"]
        S2["stg_shopify_order_items"]
        S3["stg_meta_ads"]
        S4["stg_google_ads"]
    end
    subgraph INT["intermediate"]
        I1["int_daily_channel_spend"]
        I2["int_orders_attributed"]
        I3["int_daily_blended_metrics"]
        I4["int_product_performance"]
    end
    subgraph MART["marts (tables, exported to Parquet)"]
        M1["mart_monthly_kpis"]
        M2["mart_channel_matrix"]
        M3["mart_meta_campaigns"]
        M4["mart_google_campaigns"]
        M5["mart_product_refund_health"]
        M6["mart_dq_scorecard"]
    end

    R1 --> S1
    R1 --> S2
    R2 --> S3
    R3 --> S4
    R4 --> S4
    R4 --> I2
    S3 --> I1
    S4 --> I1
    S1 --> I2
    S1 --> I3
    I1 --> I3
    S2 --> I4
    S1 --> I4
    I3 --> M1
    I1 --> M2
    I2 --> M2
    I3 --> M2
    S3 --> M3
    S4 --> M4
    I4 --> M5
    S1 --> M5
    M1 --> M6
    M2 --> M6
    S1 --> M6
    S2 --> M6
```

| Layer | Model | Grain | Responsibility |
| :--- | :--- | :--- | :--- |
| raw | `raw_shopify_orders`, `raw_meta_ads`, `raw_google_ads`, `raw_campaign_utm_map` | source row | Thin `select *` over `client_parquet_source()`; no logic. |
| staging | `stg_shopify_orders` | `order_id` | Forward-fill order-level fields (including ingest-hashed `customer_key`) from the minimum `_source_row_num` row per order; parse `Created at` with offset and convert to `America/New_York` (`order_date`); flag `is_valid_order` (exclude voided and pending); decode and lower-case `Landing Site` UTMs. |
| staging | `stg_shopify_order_items` | `order_id`, `line_item_seq` | `line_item_gross = quantity * price`; allocate order `Discount Amount` proportionally by `line_item_gross`; `line_item_net = line_item_gross - allocated_discount`. |
| staging | `stg_meta_ads` | `date`, `campaign_id` | `--` to null, cast `amount_spent_raw`, carry `account_currency`, verify no summary rows remain (backstop to ingest), map `Reporting starts` / `Reporting ends`. |
| staging | `stg_google_ads` | `date`, `campaign_id` | Strip currency symbols, thousands commas, and `%`; verify no `Total:` rows remain (backstop to ingest); join `raw_campaign_utm_map` for canonical campaign key and segment (`Brand`, `Non-Brand`, `Shopping`, `PMax`). |
| intermediate | `int_daily_channel_spend` | `channel`, `date`, `campaign_id` | Union of Meta and Google spend, impressions, clicks, platform conversions, platform conversion value. |
| intermediate | `int_orders_attributed` | `order_id` | UTM-based channel label (meta, google, organic, direct, other) via the mapping seed; informational only, not used for MER. |
| intermediate | `int_daily_blended_metrics` | `date` | Daily Net Sales, Gross Sales, Total Ad Spend, valid orders, customers, new customers, MER. |
| intermediate | `int_product_performance` | `report_month`, `sku` | Units, `line_item_net`, allocated discounts, allocated refunds, discounted vs full-price flags. |
| marts | `mart_monthly_kpis` | `report_month` (12 rows) | All canonical KPIs plus MoM deltas. |
| marts | `mart_channel_matrix` | `report_month`, `channel` | Spend, platform revenue, Platform ROAS, spend share, Break-Even ROAS, monthly Overlap Ratio. |
| marts | `mart_meta_campaigns` | `report_month`, `campaign_id` | Meta campaign spend, ROAS, CTR, CPA ranking. |
| marts | `mart_google_campaigns` | `report_month`, `campaign_id` | Google campaign metrics with campaign type grouping. |
| marts | `mart_product_refund_health` | `report_month`, `sku` | Top SKUs, discounted vs full-price AOV, SKU refund rates. |
| marts | `mart_dq_scorecard` | `report_month`, `check_id` | SQL-computed observed values, thresholds, severity, and status for every reconciliation and anomaly check. |

### 5.4 Canonical KPIs (computed in SQL only)

| KPI | Definition |
| :--- | :--- |
| Gross Sales | `Subtotal + Discount Amount` over valid (non-voided, non-pending) orders |
| Net Sales (Order-Date Cohort) | `Subtotal - Refunded Amount`; excludes Shipping and Taxes; footnoted as order-date cohort basis vs Shopify Analytics refund-processed-date |
| Blended MER | `safe_divide(Net Sales, Total Ad Spend)` |
| Platform ROAS | `safe_divide(Platform Conversion Value, Channel Ad Spend)` |
| Overlap Ratio | `safe_divide(Meta Platform Revenue + Google Platform Revenue, Shopify Net Sales)` |
| AOV | `safe_divide(Subtotal, Valid Orders)`; plus `Net AOV = safe_divide(Net Sales, Valid Orders)` and Discounted vs Full-Price AOV |
| Blended CAC | `safe_divide(Total Ad Spend, Unique Valid Ordering Customers)` |
| Blended nCAC | `safe_divide(Total Ad Spend, New Customers)`; new = first valid order per `customer_key` |
| Refund Rate (Cohort) | `safe_divide(Refunded Amount, Subtotal)`; plus Refunded Order Rate |
| Break-Even ROAS | Explicit `brand.yaml` value; default derived `1 / gross_margin_pct` (e.g. `1.67x` at `60%`) |

Python never recomputes a KPI. The payload builder only selects, formats, and compares
mart values. Detailed column contracts live in [DATA_CONTRACTS.md](DATA_CONTRACTS.md).

---

## 6. Data-Quality, Cross-Source Reconciliation & Anomaly Gate Matrix

### 6.1 Configurable thresholds (`dbt/dbt_project.yml`)

```yaml
vars:
  exodus_clients_root: "./clients"
  exodus_client_slug: "demo"
  exodus_report_month: "2026-11"
  exodus_reporting_tz: "America/New_York"
  exodus_break_even_roas: 1.67

  dq_line_item_recon_tolerance_pct: 0.005   # sum(line_item_net) == sum(order_subtotal) +-0.5%
  dq_overlap_ratio_error_min: 0.0           # error below (impossible/broken negative ratio)
  dq_overlap_ratio_error_max: 5.0           # error above (impossible/broken runaway ratio)
  dq_overlap_ratio_warn_min: 0.8            # warn below (unusually low platform attribution)
  dq_overlap_ratio_warn_max: 2.0            # warn above (extreme cross-channel over-attribution)
  dq_overlap_ratio_warn: 1.5                # warn above (heavy platform over-attribution)
  dq_spend_dod_swing_pct: 0.50              # warn on +-50% day-over-day
  dq_spend_zscore_warn: 3.0                 # warn on > 3 sigma vs trailing window
  dq_spend_zscore_window_days: 28
  dq_spend_spike_error_multiple: 10         # error on >= 10x trailing median
  dq_mer_warn_min: 0.5
  dq_mer_warn_max: 10.0
  dq_aov_deviation_pct: 0.40                # warn on +-40% vs trailing median
  dq_aov_baseline_days: 28
  dq_refund_rate_warn: 0.25                 # warn above 25%
  dq_unmapped_share_warn: 0.15              # warn above 15% unmapped paid-UTM revenue share
```

MVP data-quality thresholds live centrally in `dbt/dbt_project.yml` vars so `BrandConfig`
in `brand.yaml` retains strict `extra="forbid"` validation (per-client `dq_overrides` in
`brand.yaml` are deferred to Phase 2).

### 6.2 Gate matrix

| ID | Test | Type | Model / scope | Severity | Rule |
| :--- | :--- | :--- | :--- | :--- | :--- |
| DQ-01 | `not_null` + `unique` `order_id` | generic | `stg_shopify_orders` | error | Deduplicated order grain. |
| DQ-02 | `unique_combination` (`channel`, `date`, `campaign_id`) | generic (in-repo) | `int_daily_channel_spend` | error | No duplicated spend rows after union. |
| DQ-03 | `relationships` `order_id` | generic | `stg_shopify_order_items` to `stg_shopify_orders` | error | No orphan line items. |
| DQ-04 | `accepted_values` `financial_status`, `channel`, `campaign_type` | generic | staging / intermediate | error | Closed vocabularies. |
| DQ-05 | `assert_ingest_row_counts_match_manifest` | singular | `raw_*` vs `_ingest_manifest.json` | error | Ingest dropped or duplicated nothing. |
| DQ-06 | `assert_no_summary_rows` | singular | `stg_meta_ads`, `stg_google_ads` | error | No `Total:` or blank-campaign summary rows survive staging. |
| DQ-07 | `assert_single_account_currency` | singular | `stg_meta_ads`, `stg_google_ads` | error | All spend currency equals `brand.yaml` currency (`USD`); MVP has no FX. |
| DQ-08 | `assert_line_item_reconciliation` | singular | `stg_shopify_order_items` vs `stg_shopify_orders` | error | `abs(sum(line_item_net) - sum(order_subtotal)) / sum(order_subtotal) <= dq_line_item_recon_tolerance_pct` per month; catches multi-line-item fan-out double counting. |
| DQ-09 | `assert_refund_not_exceeding_total` | singular | `stg_shopify_orders` | error | `refunded_amount <= total` per order. |
| DQ-10 | `assert_overlap_ratio_bounds` | singular | `mart_channel_matrix` | error | Overlap Ratio within impossible-value guardrail `0.0-5.0` (`< 0` or `> 5.0` fails build). |
| DQ-11 | `assert_overlap_ratio_warn` | singular | `mart_channel_matrix` | warn | Overlap Ratio outside `0.8-2.0` or `> 1.5` (unusual organic dominance or heavy platform over-attribution). |
| DQ-12 | `assert_daily_spend_non_negative_and_no_spike` | singular | `int_daily_channel_spend` | error | Daily channel spend `< 0` or `>= 10x` trailing median. |
| DQ-13 | `assert_daily_spend_dod_swing` | singular | `int_daily_channel_spend` | warn | Day-over-day change beyond `+-50%`. |
| DQ-14 | `assert_daily_spend_zscore` | singular | `int_daily_channel_spend` | warn | `> 3 sigma` vs trailing 28-day mean/stddev. |
| DQ-15 | `assert_mer_in_range` | singular | `mart_monthly_kpis` | warn | Blended MER outside `0.5-10`. |
| DQ-16 | `assert_aov_vs_trailing_median` | singular | `int_daily_blended_metrics` | warn | Daily AOV deviates `+-40%` from trailing 28-day median. |
| DQ-17 | `assert_refund_rate_warn` | singular | `mart_monthly_kpis`, `mart_product_refund_health` | warn | Refund Rate (Cohort) `> 25%`. |
| DQ-18 | `assert_no_raw_pii_in_marts` | singular | `information_schema.columns` for `mart_*` | error | No email, phone, name, or address columns in marts; only `customer_key`. |
| DQ-19 | `assert_utm_map_coverage` | singular | `stg_google_ads`, `stg_meta_ads` vs `raw_campaign_utm_map` | warn | Campaigns missing from the mapping seed. |
| DQ-20 | `assert_reporting_month_coverage` | singular | `int_daily_channel_spend`, `int_daily_blended_metrics` | warn | Every day of the reporting month present per channel. |

All tests run under `dbt build` with `store_failures: true`. Because `dbt build` runs tests
immediately after each model, an `error` failure skips downstream models and exports.

### 6.3 Gate policy and Slide 8 binding

1. `mart_dq_scorecard` materializes, in SQL, the observed value, threshold, and computed
   status for each quantitative check (DQ-08 to DQ-17, DQ-19, DQ-20) for the report month.
2. After `dbt build`, `exodus.warehouse.run_results` parses
   `warehouse/dbt_target/run_results.json` and merges each test's `status`
   (`pass` / `warn` / `fail` / `error`) and failure count with the scorecard rows by
   `check_id`.
3. Any `error`-severity failure makes `exodus run` exit non-zero **before** a `DeckPayload`
   is written. No deck is ever rendered from data that failed a hard gate.
4. `warn` results flow into `MartSnapshot.dq` and are rendered on Slide 8 as a scorecard
   table (check, observed, threshold, status in Green / Amber / Red) with a pass summary
   (`N of M checks passed`). The `DeterministicRuleEngine` also promotes the most material
   warnings into Executive Summary risk bullets (Slide 2).
5. Order-date cohort basis and the Overlap Ratio over-attribution explanation are emitted as
   payload footnotes for Slides 3, 4, and 7.

---

## 7. Decoupled `Mart -> DeckPayload -> DeckRenderer` Boundary & Narrative Layer

### 7.1 Interface protocols

```python
from pathlib import Path
from typing import ClassVar, Literal, Protocol

from pydantic import BaseModel


class MartSnapshot(BaseModel):
    """Read-only view of exported Parquet marts for one client and month."""
    client_slug: str
    report_month: str                 # "2026-11"
    prior_month: str                  # "2026-10"
    monthly_kpis: list[MonthlyKpiRow]  # 12-month series from mart_monthly_kpis
    channel_matrix: list[ChannelRow]
    meta_campaigns: list[CampaignRow]
    google_campaigns: list[CampaignRow]
    product_refund_health: list[ProductRow]
    dq: list[DqCheckResult]           # mart_dq_scorecard merged with run_results.json
    provenance: Provenance            # mart Parquet hashes, dbt invocation id, git sha


class MartReader(Protocol):
    def load(self, workspace: ClientWorkspace, month: str) -> MartSnapshot: ...


class NarrativeEngine(Protocol):
    name: ClassVar[Literal["rules", "llm"]]

    def compose(self, snapshot: MartSnapshot, brand: BrandConfig) -> NarrativePayload: ...


class DeterministicRuleEngine:          # default, --narrative rules
    name = "rules"
    def compose(self, snapshot: MartSnapshot, brand: BrandConfig) -> NarrativePayload: ...


class ByokLlmNarrativeAdapter:          # opt-in, --narrative llm
    name = "llm"
    def __init__(self, client: LlmClient, fallback: NarrativeEngine) -> None: ...
    def compose(self, snapshot: MartSnapshot, brand: BrandConfig) -> NarrativePayload: ...


def build_deck_payload(
    snapshot: MartSnapshot, narrative: NarrativePayload, brand: BrandConfig
) -> DeckPayload: ...


class DeckRenderer(Protocol):
    format: ClassVar[str]             # "pptx" (MVP); "gslides", "pptxgenjs" (Phase 2)

    def render(self, payload: DeckPayload, out_dir: Path) -> RenderResult: ...
```

### 7.2 `DeckPayload` v1.0.0

- Pydantic v2 model serialized to `output/deck_payload_<YYYY-MM>.json`; top-level
  `schema_version: "1.0.0"` (semver: additive optional fields = minor, breaking = major).
- Canonical contract is defined in [DATA_CONTRACTS.md](DATA_CONTRACTS.md) Sec 5.2-5.3.
  Top-level fields: `schema_version`, `generated_at`, `client_slug`, `report_period`
  (month, start/end dates, comparison month, label), `brand` (`BrandAssets`: client/agency
  names, logos, footer text, palette, font stack), `currency`, `reporting_timezone`,
  `narrative` (`NarrativePayload`: `engine`, `engine_version`, `fallback_used`,
  `fallback_reason`, `overall_rag`, `headline`, `impact_bullets`, `wins`, `risks`,
  `slide_takeaways`, `next_month_actions`), `slides` (exactly 8 discriminated-union slide
  payloads keyed by `slide_type` and ordered 1..8), `data_quality` (`DqScorecard` +
  `alerts`), `footnotes`, and `source_manifest_ref` (manifest path, SHA-256,
  `dbt_invocation_id`, `marts_exported_at`).
- Every KPI carries typed numeric `value`, `unit`, and an Excel-style `format` string;
  renderers and the narrative fidelity verifier share `exodus.payload.formatting` so
  displayed values match across outputs.
- Serialization is byte-deterministic (sorted keys, fixed decimal rounding, `generated_at`
  honoring `SOURCE_DATE_EPOCH`); `tests/golden/deck_payload_2026-11.json` is the snapshot
  test for the demo client.

### 7.3 Narrative layer (`--narrative rules|llm`, default `rules`)

**`DeterministicRuleEngine`** - pure functions over the snapshot and `brand.yaml` targets:
RAG status per headline KPI vs target (e.g. MER vs `target_mer`, nCAC vs `target_ncac`),
three impact bullets ranked by absolute MoM contribution, wins vs risks, channel and
campaign callouts, refund anomaly callout, and the Slide 8 next-month focus table from a
fixed rule catalog. Zero cost, zero network, fully reproducible.

**`ByokLlmNarrativeAdapter`** - optional, bring-your-own-key:

- Key supplied only via environment (`EXODUS_LLM_API_KEY`, provider/model/base URL via
  `EXODUS_LLM_PROVIDER`, `EXODUS_LLM_MODEL`, optional `EXODUS_LLM_BASE_URL`); never written
  to disk, payload, or logs.
- Input is the aggregated `MartSnapshot` only (marts contain no PII); prompt requests a
  structured JSON response validated against the `NarrativePayload` schema (bullet counts,
  max lengths).
- **Numeric fidelity check:** every numeric token in generated text (currency, percent,
  multiplier `x`, plain numbers, `k` / `M` suffixes) is normalized and must match a value
  in an allowlist derived from the snapshot and rendered through `formatting.py` (within
  `+-0.1%` / `+-$1` rounding tolerance). Any unmatched number, schema violation, timeout,
  or provider error causes fallback to the `DeterministicRuleEngine` output, setting
  `narrative.fallback_used = true` and recording `narrative.fallback_reason`.
- The LLM can never change KPI values, tables, charts, or DQ results; it only rewrites
  prose fields.

### 7.4 Hybrid rendering (`PptxRenderer`, MVP)

| Element | Technique | Rationale |
| :--- | :--- | :--- |
| KPI cards | Native `python-pptx` shapes and text frames | Fully editable by the agency. |
| Tables (Slides 4, 5, 6, 7, 8) | Native tables with **explicit cell borders** written via OOXML (`a:lnL`, `a:lnR`, `a:lnT`, `a:lnB`) | Default table styles render differently in PowerPoint vs LibreOffice; explicit borders make both identical. |
| Slide 6 bar chart | Native single-series bar chart with **populated `c:strCache` / `c:numCache`** plus embedded workbook | Renders correctly without recalculation in PowerPoint and LibreOffice; "Edit Data" remains available. |
| Slides 3 and 5 combo charts | Matplotlib bar + line dual-axis charts at **300 DPI** PNG, inserted as pictures; series values also written to speaker notes | Avoids LibreOffice `chart2` combo-chart XML breakage; numbers remain recoverable. |
| Branding | Agency name/logo, theme colors from `brand.yaml` | White-label per client. |

**Cross-platform font stack**

- Deck text runs default to `brand.yaml` `theme.font_stack[0]` (`Carlito`, metric-compatible
  with `Calibri`); agencies preferring Office-native delivery may set
  `theme.font_stack[0]: "Calibri"` and CI/LibreOffice substitutes `Carlito` identically.
- `Liberation Sans` is the metric-compatible substitute when a brand specifies `Arial`.
- Matplotlib charts are rasterized with `brand.yaml` `theme.font_stack` (`Carlito`,
  `Liberation Sans`, `Inter`, falling back to `DejaVu Sans`); `exodus.render.fonts` fails
  the render if neither `Carlito` nor `Liberation Sans` is installed.
- `Inter` is the showcase site font and an optional brand heading font (documented caveat:
  clients without Inter installed see a fallback).

### 7.5 8-slide deck (exact titles and data bindings)

| # | Title | Primary content | Source marts |
| :--- | :--- | :--- | :--- |
| 1 | Title & Reporting Period | Agency logo/name, client name, month and year, timezone and currency note | `brand.yaml`, period |
| 2 | Executive Summary | RAG status vs targets, 3 impact bullets, wins vs risks | `mart_monthly_kpis`, `mart_dq_scorecard`, narrative |
| 3 | Financial & Efficiency Health | KPI cards: Net Sales, Total Ad Spend, Blended MER, Blended CAC, Blended nCAC; 12-month Net Sales / MER combo chart (Matplotlib); cohort-basis footnote | `mart_monthly_kpis` |
| 4 | Paid Channel Matrix | Meta vs Google table: Spend, Platform Revenue, Platform ROAS, Spend Share, Break-Even ROAS; Overlap Ratio with over-attribution footnote | `mart_channel_matrix` |
| 5 | Meta Ads Deep Dive | 12-month Meta Spend / ROAS combo chart (Matplotlib); top campaigns table | `mart_channel_matrix`, `mart_meta_campaigns` |
| 6 | Google Ads Deep Dive | Brand / Non-Brand / Shopping / PMax table; native editable single-series bar chart | `mart_google_campaigns` |
| 7 | Product, Promo & Refund Health | Top SKUs, Discounted vs Full-Price AOV, refund anomaly callout | `mart_product_refund_health`, `mart_monthly_kpis` |
| 8 | Next-Month Action Plan & Data-Quality Scorecard | Next-month focus table; DQ scorecard with pass summary | `mart_dq_scorecard`, `run_results.json`, narrative |

---

## 8. Isolated Headless LibreOffice Visual QA & GitHub Actions CI/CD Pipeline

### 8.1 Visual QA (`exodus qa-png`)

```bash
PROFILE="/tmp/lo-$(uuidgen)"
/usr/bin/libreoffice --headless --norestore \
  "-env:UserInstallation=file://${PROFILE}" \
  --convert-to pdf --outdir "${QA_TMP}" "${CLIENT_DIR}/output/${SLUG}_${MONTH}.pptx"
pdftoppm -png -r 150 "${QA_TMP}/${SLUG}_${MONTH}.pdf" "${CLIENT_DIR}/output/slides/slide"
rm -rf "${PROFILE}"
```

- Implemented in `exodus.qa.libreoffice` with `subprocess` (argument list, no shell), a
  fresh `-env:UserInstallation=file:///tmp/lo-<uuid>` per invocation (prevents profile lock
  collisions between parallel runs and stale user settings), a timeout, and cleanup in
  `finally`.
- Assertions (`exodus.qa.png_checks`):
  - PDF page count (`pdfinfo`) `== 8` and exactly 8 PNGs produced.
  - Each PNG is non-blank: share of non-background pixels above a minimum and pixel
    standard deviation above a floor (Pillow).
  - PNG dimensions consistent with 16:9 at 150 DPI.
- The PDF is kept only when `--keep-pdf` is passed. LibreOffice is never required to build
  the `.pptx`; `exodus render` has no LibreOffice dependency.

### 8.2 CI runner provisioning (Ubuntu 24.04)

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  fonts-crosextra-carlito fonts-liberation fonts-inter \
  libreoffice-impress poppler-utils uuid-runtime
fc-cache -f
```

Python via `astral-sh/setup-uv` (Python 3.12), Node LTS via `actions/setup-node` scoped to
`site/`. Apt and uv caches are enabled.

### 8.3 CI job DAG (`.github/workflows/ci.yml`)

```mermaid
flowchart LR
    LINT["lint-test: ruff + pytest unit/contract"]
    PIPE["pipeline: generate-demo determinism, ingest, run, render"]
    QA["visual-qa: apt fonts, LibreOffice isolated, pdftoppm, 8-page checks"]
    SITE["site-build: copy PNGs and pptx, npm ci, astro build"]
    DEPLOY["deploy: wrangler deploy (main only)"]
    OSS["dbt-oss-compat (optional, non-blocking)"]

    LINT --> PIPE
    PIPE --> QA
    QA --> SITE
    SITE --> DEPLOY
    PIPE -.-> OSS
```

| Job | Trigger | Steps | Artifacts |
| :--- | :--- | :--- | :--- |
| `lint-test` | push, PR | `uv sync --frozen`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q tests/unit tests/contract` | - |
| `pipeline` | after `lint-test` | `exodus generate-demo` (determinism asserted via SHA-256 unit test + `git diff --exit-code clients/demo/brand.yaml clients/demo/seeds`), `exodus ingest`, `exodus run --narrative rules`, golden payload test, `exodus render` | `deck_payload_2026-11.json`, `demo_2026-11.pptx`, `dbt_target/run_results.json` |
| `visual-qa` | after `pipeline` | apt install, `exodus qa-png`, page-count and non-blank assertions | `slides/slide-1.png` .. `slide-8.png` |
| `site-build` | after `visual-qa` | copy PNGs to `site/public/slides/`, deck to `site/public/downloads/`, `npm ci --prefix site`, `npm --prefix site run build` | `site/dist/` |
| `deploy` | `main` only, after `site-build` | `npx wrangler deploy` in `site/` with `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` from repo secrets, protected `production` environment | - |
| `dbt-oss-compat` | optional, `continue-on-error: true` | `dbt build` under `dbt-oss` / dbt v2 against the demo client | report only |

Workflow `permissions: contents: read`; no secrets are available to pull requests from
forks; only synthetic demo data ever exists in CI.

### 8.4 Showcase hosting (Astro 7.x on Cloudflare Workers Static Assets)

- `site/astro.config.mjs`: `output: "static"`; pure SSG, so no Worker `main` script.
- `site/wrangler.jsonc`:

```jsonc
{
  "$schema": "./node_modules/wrangler/config-schema.json",
  "name": "exodus-showcase",
  "compatibility_date": "2026-12-01",
  "assets": {
    "directory": "./dist",
    "html_handling": "auto-trailing-slash",
    "not_found_handling": "404-page"
  },
  "routes": [
    { "pattern": "exodus.<domain>.me", "custom_domain": true }
  ]
}
```

- Custom domain `exodus.<domain>.me` is bound through the `routes` entry; Cloudflare
  provisions DNS and the certificate.
- Root apex `<domain>.me`: a proxied placeholder `AAAA` record `@ -> 100::` plus a
  Cloudflare **Single Redirect** rule returning **302** (temporary) to
  `https://exodus.<domain>.me/`, kept temporary until a separate portfolio repo claims `/`.
- The site shows the CI-generated slide PNGs, the downloadable demo `.pptx`, the
  architecture diagram, KPI dictionary, and DQ scorecard; no live data, no backend.

---

## 9. Explicit Phase-2 Extension Seams & Non-Goals

### 9.1 Seams preserved at zero MVP cost

| Seam | MVP mechanism | Phase-2 extension |
| :--- | :--- | :--- |
| Warehouse adapter | Pure SQL models; adapter syntax isolated in `sql_compat.sql`, `client_parquet_source()`, `export_mart_parquet()` | **BigQuery** adapter with **dataset-per-client** (`exodus_<client_slug>`) mirroring the file-per-client model; swap `profiles.yml` target and macro implementations; marts export to GCS Parquet or are read directly. |
| dbt engine | `dbt-core` 1.x + `dbt-duckdb`, no Python models | **`dbt-oss` / dbt v2 readiness:** keep an optional non-blocking CI job; track DuckDB gaps in `dbt-labs/dbt#14393` and `dbt-labs/dbt#14513` (extensions and `read_csv()` handling). Because ingest lands Parquet and models use `read_parquet` through one macro, migration is blocked only on those upstream items. |
| Extraction | CSV drop into `raw/` + pre-dbt ingest | **`dlt`** API pipelines (Shopify GraphQL, Meta Marketing API, Google Ads API) landing the same canonical raw Parquet contract; **Activepieces** used only as thin trigger and delivery glue (schedules, webhooks, emailing the deck), never for transformation. |
| Rendering | `DeckRenderer` protocol + `PptxRenderer` | **`GoogleSlidesRenderer`** (Google Slides API) and **`PptxGenJsRenderer`** consuming the same `DeckPayload` JSON; no upstream SQL or narrative changes. |
| Narrative | `NarrativeEngine` protocol | Additional BYOK providers behind the same fidelity check. |
| Review-text NLP | Not implemented | **Incremental `review_id` sidecar:** process only unseen `review_id`s (anti-join on a processed-ID Parquet ledger), DuckDB/Polars for batching, Parquet outputs, ONNX local sentiment/topic models or batch LLM; joins into marts as optional review KPIs. |
| Orchestration | CLI + CI | Per-client jobs (e.g. Cloud Run Jobs) parallelized safely by the existing slug isolation. |

### 9.2 MVP non-goals (explicitly out of scope for the 7-day build)

- Interactive web dashboard or any live-data web application (the showcase is static).
- Paid self-serve checkout, accounts, or multi-user SaaS features.
- Live API connectors, schedulers, or webhooks (`dlt`, Activepieces).
- Cloud warehouses (BigQuery) or any paid cloud compute.
- Multi-currency FX conversion (single account currency per client, gate DQ-07).
- Multi-touch or modeled attribution; Exodus reports blended Shopify truth plus platform-
  reported numbers and the Overlap Ratio, not a new attribution model.
- Google Slides or JavaScript renderers.
- Review-text NLP.
- Processing of any real client data inside this repository or its CI.
