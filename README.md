# Project Exodus

Self-owned, editable, white-label monthly `.pptx` reporting pipeline for E-Commerce / DTC Growth Agencies.

Agency reporting SaaS platforms typically charge `$20-$25/client/mo` in recurring seat fees (`~$5,000/yr` at 20 clients) while locking teams into non-editable portals. Project Exodus unifies **Shopify Orders + Meta Ads + Google Ads CSVs** into reconciled blended KPIs (`MER`, `ROAS`, `AOV`, `CAC`/`nCAC`, `Overlap Ratio`, and cohort `Refund Rate`) rendered into an **editable 8-slide PowerPoint deck** you own outright -- zero per-client seat fee.

> **Repository Status (MVP Complete -- Ready for Custom Domain Deploy):** Full pipeline (`generate-demo` -> `ingest` -> `run` -> `render --strict-fonts` -> `qa-png --require-carlito`), polished 8-slide `.pptx`, Node-24 GitHub Actions CI, and pure static Astro 7.x showcase (`site/` with SVG favicon, OG/Twitter metadata, and `wrangler.jsonc`) are complete and verified (`136` pytest tests passing). Only plugging in the production `.me` custom domain route and booking URLs remains for live launch.

---

## Why Project Exodus

- **Zero per-client seat fee:** One-time setup, unlimited client workspaces partitioned by `client_slug`.
- **`$0` local and CI stack:** Python 3.12+ (`uv`), embedded DuckDB, `dbt-core` 1.x + `dbt-duckdb`, `python-pptx` + Matplotlib, isolated LibreOffice visual QA, and static Astro 7.x hosting.
- **Truly editable native slides:** KPI cards, comparison tables, callouts, footnotes, and Slide 6's bar chart remain native PowerPoint objects; complex dual-axis combo charts (Slides 3 & 5) render at 300 DPI via Matplotlib for consistent cross-viewer fidelity.
- **Built-in reconciliation & executive callouts:** Mandatory dbt tests catch Shopify line-item fan-out and platform over-attribution before a deck renders. Deterministic executive commentary ships as the `$0`, zero-hallucination default, with optional BYOK LLM prose guarded by numeric fidelity verification.

---

## Pipeline Overview

```text
  Shopify / Meta / Google CSVs + campaign_utm_map.csv
                         |
                         v
  +-------------------------------------------------+
  | src/exodus/ingest/ (pre-dbt CSV normalizer)     |
  | - Shopify _source_row_num preservation          |
  | - Meta dynamic currency header extraction       |
  | - Google dynamic "Campaign" header detection    |
  +-------------------------------------------------+
                         |
                         v
        parquet/raw/ + _ingest_manifest.json
                         |
                         v
  +-------------------------------------------------+
  | DuckDB (1 file per client) + dbt Medallion SQL  |
  | raw -> staging -> intermediate -> marts         |
  | (reconciliation tests, store_failures: true)    |
  +-------------------------------------------------+
                         |
                         v
              parquet/marts/ (MartSnapshot)
                         |
                         v
  +-------------------------------------------------+
  | NarrativeEngine (--narrative rules|llm)         |
  | default: DeterministicRuleEngine ($0, 0-halluc) |
  | optional: ByokLlmNarrativeAdapter (+ fallback)  |
  +-------------------------------------------------+
                         |
                         v
          DeckPayload (schema_version: "1.0.0")
          deck_payload_<YYYY-MM>.json
                         |
                         v
  +-------------------------------------------------+
  | DeckRenderer -> PptxRenderer (MVP)              |
  | python-pptx native + 300-DPI Matplotlib combos  |
  +-------------------------------------------------+
                         |
                         v
        <client_slug>_<YYYY-MM>.pptx
                         |
                         v
  +-------------------------------------------------+
  | Visual QA (optional PDF / PNG only)             |
  | Isolated LibreOffice -> pdftoppm -png -r 150    |
  +-------------------------------------------------+
                         |
                         v
   output/slides/*.png -> site/ (Astro 7.x static)
      Cloudflare Workers Static Assets
             exodus.<domain>.me
```

---

## Documentation Index

| Document | Purpose |
| :--- | :--- |
| [docs/SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md) | End-to-end architecture, component boundaries, CI/CD, and showcase deployment design |
| [docs/DATA_CONTRACTS.md](docs/DATA_CONTRACTS.md) | Source CSV contracts, canonical Parquet schemas, KPI formulas, and dbt test specifications |
| [docs/adr/001-dbt-engine.md](docs/adr/001-dbt-engine.md) | ADR-001: `dbt-core` 1.x + `dbt-duckdb` vs. `dbt v2 / dbt-oss`, pure SQL guardrail, pre-dbt ingest separation |
| [docs/adr/002-pptx-engine.md](docs/adr/002-pptx-engine.md) | ADR-002: `python-pptx` + 300-DPI Matplotlib hybrid, font stack, isolated LibreOffice visual QA |
| [docs/adr/003-narrative-byok-interface.md](docs/adr/003-narrative-byok-interface.md) | ADR-003: Deterministic-first narrative engine, RAG/anomaly rules, BYOK LLM isolation & numeric fidelity check |

---

## 8-Slide Monthly Agency Deck

| # | Exact Slide Title | Contents & Rendering Mode |
| :--- | :--- | :--- |
| 1 | Title & Reporting Period | White-label agency mark, client name, reporting month (native editable) |
| 2 | Executive Summary | RAG status vs. target, 3 impact bullets, wins vs. risks (native editable) |
| 3 | Financial & Efficiency Health | Net Sales, Total Ad Spend, Blended MER, Blended CAC, Blended nCAC KPI cards (native) + Revenue/MER combo chart (300-DPI Matplotlib) + order-date cohort footnote |
| 4 | Paid Channel Matrix | Meta vs. Google table with Spend, Platform Rev, Platform ROAS, Spend Share, Break-Even ROAS + Overlap Ratio footnote (native editable) |
| 5 | Meta Ads Deep Dive | Spend & ROAS trend combo chart (300-DPI Matplotlib) + top campaigns table (native editable) |
| 6 | Google Ads Deep Dive | Brand / Non-Brand / Shopping / PMax table + single-series bar chart (native editable `python-pptx` with populated chart caches) |
| 7 | Product, Promo & Refund Health | Top SKUs, Discounted vs. Full-Price AOV, refund anomaly callout with order-date cohort footnote (native editable) |
| 8 | Next-Month Action Plan & Data-Quality Scorecard | dbt reconciliation/test summary (`mart_dq_scorecard`) + next-month action table (native editable) |

### Canonical KPI Basis

- `Gross Sales = Subtotal + Discount Amount` (valid non-voided, non-pending orders).
- `Net Sales (Order-Date Cohort) = Subtotal - Refunded Amount` (excludes Shipping & Taxes; footnoted vs. Shopify Analytics refund-processed-date).
- `Blended MER = safe_divide(Net Sales, Total Ad Spend)`.
- `Platform ROAS = safe_divide(Platform Conversion Value, Channel Ad Spend)`.
- `Overlap Ratio = safe_divide(Meta Platform Revenue + Google Platform Revenue, Shopify Net Sales)` (warn outside `0.8-2.0` or `> 1.5`; hard error `< 0` or `> 5.0`).
- `AOV = safe_divide(Subtotal, Valid Orders)` (plus `Net AOV = safe_divide(Net Sales, Valid Orders)` and Discounted vs. Full-Price AOV).
- `Blended CAC = safe_divide(Total Ad Spend, Unique Valid Ordering Customers)`; `Blended nCAC = safe_divide(Total Ad Spend, New Customers)` (first valid order per SHA-256 `customer_key`; zero raw PII in marts).
- `Refund Rate (Cohort) = safe_divide(Refunded Amount, Subtotal)` (plus `Refunded Order Rate`).
- `Break-Even ROAS`: explicit `brand.yaml` value (default derived `1 / gross_margin_pct`, e.g., `1.67x` at `60%` margin).
- Line-item reconciliation: `sum(line_item_net) == sum(order_subtotal)` within `+-0.5%` (proportional order-level discount allocation catches multi-line-item fan-out double-counting).

---

## Client-Slug Workspace Isolation

Root directory resolves via `--clients-root` or `EXODUS_CLIENTS_ROOT` (default `./clients`). Each tenant owns an isolated directory and single DuckDB database file to prevent writer lock contention and cross-client data leaks:

```text
<clients_root>/<client_slug>/
  brand.yaml
  raw/
    shopify_orders.csv
    meta_ads.csv
    google_ads.csv
  seeds/
    campaign_utm_map.csv
  warehouse/
    <client_slug>.duckdb
  parquet/
    raw/
    marts/
  output/
    deck_payload_<YYYY-MM>.json
    <client_slug>_<YYYY-MM>.pptx
    slides/
```

---

## Privacy & Synthetic-Only Data Guarantee

- **Only synthetic demo config, mapping seed, and compact wart samples are committed to Git** under `clients/demo/` ([brand.yaml](clients/demo/brand.yaml), [campaign_utm_map.csv](clients/demo/seeds/campaign_utm_map.csv), and readable samples under `clients/demo/samples/`: [shopify_orders_sample.csv](clients/demo/samples/shopify_orders_sample.csv), [meta_ads_sample.csv](clients/demo/samples/meta_ads_sample.csv), [google_ads_sample.csv](clients/demo/samples/google_ads_sample.csv)). Full 12-month `clients/demo/raw/*.csv` files are gitignored and regenerated deterministically via `exodus generate-demo`.
- The demo workspace models fictional DTC brand **Solstice Botanics** reported by fictional white-label agency **Northstar Growth Studio** (`client_slug: "demo"`, currency `USD`, reporting timezone `America/New_York`, 12-month window `2025-12`..`2026-11`, default flagship month `2026-11` vs. `2026-10`, deterministic PRNG seed `20261101`).
- **Real client data never enters Git.** Store real client workspaces outside the repository using `--clients-root` / `EXODUS_CLIENTS_ROOT`, or inside a gitignored `./clients_local/` directory.
- Internal local planning docs under `AGENTS/` are strictly gitignored and never published.
- No raw customer PII enters dbt marts or optional BYOK LLM prompts; customer-level acquisition metrics operate exclusively on SHA-256 `customer_key`.
- **Supported local platforms:** Linux, WSL2 Ubuntu, and macOS (per-client advisory locking uses POSIX `fcntl`).

---

## Day 1-7 Build Checklist

- [x] **Day 1 (Done -- Architect Sign-Off):** Architecture specs (`docs/SYSTEM_DESIGN.md`, `docs/DATA_CONTRACTS.md`), ADRs (`001`..`003`), `README.md`, and `.gitignore` hygiene.
- [x] **Day 2 (Done):** `pyproject.toml` (`uv`), `src/exodus/` CLI scaffold, `brand.yaml` schema, deterministic synthetic generator (`exodus generate-demo`), and pre-dbt normalizer (`exodus ingest`).
- [x] **Day 3 (Done):** `dbt/` medallion SQL models (`raw`, `staging`, `intermediate`, `marts`), macros (`client_parquet_source()`, `sql_compat.sql`, `export_mart_parquet()`), cross-source reconciliation & anomaly tests (`store_failures: true`), and `exodus run` + Parquet mart reader.
- [x] **Day 4 (Done):** `NarrativeEngine` (`DeterministicRuleEngine` + `ByokLlmNarrativeAdapter` with `+-0.1%` / `+-$1` numeric fidelity check & fallback) and versioned `DeckPayload` (`schema_version: "1.0.0"`, golden snapshot).
- [x] **Day 5 (Done):** `PptxRenderer` (native editable cards/tables/Slide-6 chart + 300-DPI Matplotlib combo charts for Slides 3 & 5), isolated LibreOffice visual QA (`exodus qa-png --require-carlito`, 8/8 PNGs verified), and `.github/workflows/ci.yml`.
- [x] **Day 6 (Done):** Polished 8-slide executive deck visuals, Node-24-native CI action tags, and pure static Astro 7.x showcase (`site/` + `wrangler.jsonc` ready for `exodus.<domain>.me`) with interactive 8-slide carousel/lightbox and sample `.pptx` download.
- [x] **Day 7 (Ready for Live Domain & Booking URLs):** Site favicon, OpenGraph/Twitter Card metadata, secured external links, and private Go-To-Market launch kit complete; awaiting final `.me` custom domain route + Cloudflare deploy secrets and live booking URLs.

---

## Quickstart CLI

### System Packages (Fonts & Optional Visual QA)

```bash
sudo apt-get install -y \
  fonts-crosextra-carlito fonts-liberation fonts-inter \
  libreoffice-impress poppler-utils
```

### CLI Workflow

```bash
# 1. Generate deterministic 12-month synthetic demo CSVs (Solstice Botanics)
uv run exodus generate-demo --clients-root ./clients --client demo --seed 20261101

# 2. Normalize dynamic CSV warts into canonical parquet/raw/ + _ingest_manifest.json
uv run exodus ingest --clients-root ./clients --client demo

# 3. Execute DuckDB + dbt medallion build, reconciliation tests, and DeckPayload v1.0.0 generation
#    --narrative defaults to `rules` ($0, deterministic); pass `llm` for optional BYOK mode
uv run exodus run --clients-root ./clients --client demo --month 2026-11 --narrative rules
# Equivalent direct dbt command:
uv run dbt build --project-dir dbt --profiles-dir dbt

# 4. Render editable 8-slide .pptx purely from DeckPayload v1.0.0 (zero DuckDB/SQL coupling)
uv run exodus render --clients-root ./clients --client demo --month 2026-11

# 5. Export 150-DPI slide PNGs for visual QA / Astro showcase
uv run exodus qa-png --clients-root ./clients --client demo --month 2026-11
# Underlying isolated LibreOffice invocation (always unique profile dir):
# /usr/bin/libreoffice --headless --norestore -env:UserInstallation=file:///tmp/lo-<uuid> \
#   --convert-to pdf --outdir clients/demo/output/slides clients/demo/output/demo_2026-11.pptx
# pdftoppm -png -r 150 clients/demo/output/slides/demo_2026-11.pdf clients/demo/output/slides/slide
```

### Lint & Test Checks

```bash
uv run ruff check .
uv run pytest -q
```

---

## Showcase & Hosting

The public showcase (`site/`) is planned as a pure static **Astro 7.x** (`output: "static"`) site deployed on **Cloudflare Workers with Static Assets** (`wrangler.jsonc`, `assets.directory: "./dist"`, `html_handling: "auto-trailing-slash"`, `not_found_handling: "404-page"`, no `main` worker script). It binds directly to `exodus.<domain>.me` via `routes: [{ "pattern": "exodus.<domain>.me", "custom_domain": true }]`, while the root `.me` domain uses a temporary Cloudflare 302 Single Redirect (`AAAA 100::` proxied placeholder).

---

## Phase-2 Roadmap (Deferred from 7-Day MVP)

- **BigQuery warehouse adapter:** Dataset-per-client target swapped via `profiles.yml` and `sql_compat.sql`.
- **`dbt v2 / dbt-oss` evaluation:** Revisit once DuckDB tracking gaps (`dbt-labs/dbt#14393`, `#14513`) reach parity.
- **API ingestion & orchestration:** `dlt` connectors (Shopify GraphQL, Meta Marketing API, Google Ads API) with a thin Activepieces trigger/delivery blueprint.
- **Additional renderers:** `GoogleSlidesRenderer` and `PptxGenJsRenderer` consuming the unchanged `DeckPayload v1.0.0` contract.
- **Incremental review-text NLP sidecar:** Unseen `review_id`s only via DuckDB/Polars + Parquet + ONNX/batch LLM.
- **Interactive web dashboard & self-serve paid checkout.**
