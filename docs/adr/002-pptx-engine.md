# ADR-002: Presentation Rendering Engine & Visual QA Stack

- **Status:** Accepted -- Day-1 Architect Sign-Off
- **Date:** 2026-12-28
- **Decision Scope:** Deck rendering engine, chart modality boundary, font stack, and headless visual QA pipeline for the 8-slide monthly agency `.pptx` deliverable

---

## Context

E-Commerce / DTC growth agencies expect monthly client deliverables as **editable, white-label presentation decks** they can tweak before client calls, annotate with commentary, and re-brand per account. SaaS reporting portals lock agencies into `$20-$25/client/mo` seat fees and non-editable exports.

Project Exodus must generate an 8-slide monthly `.pptx` deck from reconciled dbt marts and structured executive narratives while meeting three core constraints:
1. Stay inside a **single Python 3.12+ runtime (`uv`)** during the MVP with zero Node IPC bridge required for deck generation (`site/` remains isolated to the static Astro 7.x showcase).
2. Render **cleanly and predictably in both Microsoft PowerPoint and headless LibreOffice** so automated Linux CI produces accurate PNG previews reused on the public showcase (`exodus.<domain>.me`).
3. Keep the rendering layer strictly decoupled behind a versioned data contract so Phase 2 can add Google Slides or JS-based renderers without touching SQL or narrative logic.

---

## Decision Drivers

- **True editability:** KPI cards, comparison tables, callout boxes, footnotes, and Slide 6's channel bar chart must remain native editable PowerPoint elements.
- **Visual fidelity across engines:** Dual-axis combo charts with bars + trend lines are notorious for inconsistent XML rendering between PowerPoint and LibreOffice Impress.
- **Runtime simplicity:** Avoid cross-runtime serialization bridges (Python -> Node) inside the core CLI (`exodus render`).
- **Deterministic `$0` CI QA:** Verify layout clipping, font fallback, margins, and table overflow automatically in GitHub Actions `ubuntu-latest`.
- **White-label extensibility:** All brand colors, typography tokens, agency name/logo, and Break-Even ROAS reference values flow from `<clients_root>/<client_slug>/brand.yaml` via `DeckPayload`.

---

## Options Evaluated

### Option A: `python-pptx` + 300-DPI Matplotlib Hybrid (with `DeckRenderer` Protocol)

- **Pros:**
  - Single Python runtime (`uv`); no Node process spawn during `exodus render` or pytest.
  - Native editable shapes, KPI cards, tables, titles, footnotes, and single-series bar chart via `python-pptx`.
  - High-DPI (`300 DPI`) Matplotlib PNGs guarantee pixel-identical dual-axis combo charts (bars + ROAS/MER trend lines) across PowerPoint, Google Slides import, and LibreOffice Impress without fighting raw OOXML `chart2` quirks.
  - Full Pydantic v2 contract validation via `DeckPayload` (`schema_version: "1.0.0"`).
- **Cons:**
  - Combo charts (Slides 3 and 5) are high-DPI raster images rather than editable Excel-backed PowerPoint chart objects.
  - Native `python-pptx` tables and charts still require explicit XML border styling and populated chart data caches so LibreOffice renders them accurately.

### Option B: `pptxgenjs-plus` (Node.js)

- **Pros:**
  - Strong JS/TS ergonomics and useful option if a future browser-based or serverless JS worker needs client-side deck generation.
  - Built-in conveniences for modern layouts and charts.
- **Cons:**
  - Breaks the single-Python-runtime MVP constraint by forcing a Node dependency or subprocess IPC bridge between `src/exodus/` and the renderer.
  - Duplicates schema validation across Python and JS/TS during a 7-day sprint.
  - Retained as a documented Phase-2 `PptxGenJsRenderer` candidate.

### Option C: Google Slides API (Direct Cloud Deck Generation)

- **Pros:**
  - Zero local `.pptx` file exchange for Google Workspace-native agencies.
  - Collaborative real-time editing and commenting.
- **Cons:**
  - Requires OAuth/service-account provisioning, network access, and Google Cloud API quotas -- violating the `$0` offline-capable deterministic MVP requirement.
  - Harder to snapshot deterministically in pull-request CI without live credentials.
  - Retained as a documented Phase-2 `GoogleSlidesRenderer` candidate.

---

## Decision

Adopt the **`python-pptx` + 300-DPI Matplotlib hybrid** behind a decoupled pipeline contract:

```text
MartSnapshot -> NarrativeEngine -> DeckPayload (schema_version: "1.0.0") -> DeckRenderer
```

- The MVP implements **`PptxRenderer`** inside `src/exodus/` consuming validated `DeckPayload` (Pydantic v2 + persisted JSON at `<clients_root>/<client_slug>/output/deck_payload_<YYYY-MM>.json`).
- Rendered decks write to `<clients_root>/<client_slug>/output/<client_slug>_<YYYY-MM>.pptx`.
- Visual QA (`exodus qa-png`) runs **isolated headless LibreOffice Impress** followed by Poppler `pdftoppm -png -r 150`, emitting slide PNGs to `<clients_root>/<client_slug>/output/slides/`.
- **LibreOffice is strictly for visual QA and optional PDF export** -- it is never required to build the `.pptx` artifact itself.

---

## Native-vs-Matplotlib Boundary

To maximize editability without risking broken combo-chart rendering in LibreOffice, each visual element follows an explicit boundary:

| Slide # | Exact Title | Element Strategy |
| :--- | :--- | :--- |
| 1 | Title & Reporting Period | Native `python-pptx` editable shapes, white-label agency mark (`Northstar Growth Studio` in demo), client name (`Solstice Botanics`), reporting month |
| 2 | Executive Summary | Native editable RAG badge, 3 deterministic/BYOK impact bullets, wins vs. risks callouts |
| 3 | Financial & Efficiency Health | Native editable KPI cards (Net Sales, Total Ad Spend, Blended MER, Blended CAC, Blended nCAC) + **300-DPI Matplotlib combo chart** (Revenue bars + MER line) + order-date cohort footnote |
| 4 | Paid Channel Matrix | Native editable Meta vs. Google table with explicit XML borders (Spend, Platform Rev, Platform ROAS, Spend Share, Break-Even ROAS) + **Overlap Ratio** footnote |
| 5 | Meta Ads Deep Dive | **300-DPI Matplotlib combo chart** (Spend bars + Platform ROAS line) + native editable top-campaigns table |
| 6 | Google Ads Deep Dive | Native editable Brand / Non-Brand / Shopping / PMax table + **native `python-pptx` single-series bar chart** with populated chart cache and explicit XML styling |
| 7 | Product, Promo & Refund Health | Native editable top SKUs table, Discounted vs. Full-Price AOV comparison, refund anomaly callout & order-date cohort footnote |
| 8 | Next-Month Action Plan & Data-Quality Scorecard | Native editable dbt reconciliation/test pass summary (`mart_dq_scorecard`) + next-month focus table |

### OOXML & LibreOffice Fidelity Rules

1. **Explicit XML borders on native tables:** LibreOffice does not always apply PowerPoint theme default table borders identically; `PptxRenderer` emits explicit cell border XML properties (`a:lnL`, `a:lnR`, `a:lnT`, `a:lnB`) and padding.
2. **Populated chart caches on Slide 6:** When generating the native `python-pptx` single-series bar chart, embed both the series data XML and cached formatted values so viewers that do not recalculate from the embedded workbook (including LibreOffice Impress and QuickLook) render exact bars and axis labels.
3. **High-DPI transparent/brand-matched Matplotlib figures:** Render Slides 3 & 5 combo charts at `300 DPI` sized to exact slide inch dimensions (no stretched raster scaling) using the same palette tokens defined in `brand.yaml`.

---

## Cross-Platform Font Stack & Isolated Headless LibreOffice Visual QA

### Font Stack

To avoid line-wrap drift between Windows/macOS PowerPoint and Linux LibreOffice CI, standardize on metric-compatible fonts installed identically across local WSL2 Ubuntu and GitHub Actions:

- **Primary / metric-compatible Calibri clone:** `Carlito`
- **Fallback sans / table readability:** `Liberation Sans`
- **Modern headline / showcase pairing:** `Inter`

Required Linux system packages (local WSL2 & CI):
```bash
fonts-crosextra-carlito fonts-liberation fonts-inter libreoffice-impress poppler-utils
```

### Isolated Headless LibreOffice Invocation

Concurrent or repeated LibreOffice invocations share the default user profile lock and can hang or crash under CI parallelism. Every visual QA invocation **must** pass a unique temporary profile directory:

```bash
/usr/bin/libreoffice --headless --norestore \
  -env:UserInstallation="file:///tmp/lo-<uuid>" \
  --convert-to pdf \
  --outdir "<clients_root>/<client_slug>/output/slides" \
  "<clients_root>/<client_slug>/output/<client_slug>_<YYYY-MM>.pptx"

pdftoppm -png -r 150 \
  "<clients_root>/<client_slug>/output/slides/<client_slug>_<YYYY-MM>.pdf" \
  "<clients_root>/<client_slug>/output/slides/slide"
```

- Clean up `/tmp/lo-<uuid>` after conversion completes.
- Reuse the exact CI-generated PNGs inside the static Astro 7.x showcase (`site/`) so the live demo accurately reflects the generated `.pptx`.

---

## Consequences

### Positive

- **Zero cross-runtime complexity:** `exodus render` runs purely inside Python 3.12+ (`uv`).
- **Reliable visual fidelity:** Dual-axis combo charts never silently break across PowerPoint and LibreOffice, while business-critical tables, KPI cards, and Slide 6's bar chart remain fully editable.
- **Reproducible CI previews:** Isolated LibreOffice profile + pinned font packages yield consistent 150-DPI PNG artifacts for regression checks and showcase publishing.
- **Clean multi-renderer future:** Upstream code emits `DeckPayload v1.0.0` only and never imports `python-pptx`.

### Negative

- **Non-editable combo chart series:** Agencies wanting to tweak underlying bar/line numbers on Slides 3 & 5 edit the CSV/warehouse and rerun `exodus render`, rather than right-clicking an Excel sheet inside PowerPoint.
- **System dependency for QA:** Visual PNG export requires LibreOffice and Poppler installed on the runner (though building the `.pptx` itself does not).

### Risks & Mitigations

| Risk | Mitigation |
| :--- | :--- |
| Text overflow or clipping when switching white-label brand names | Enforce fixed layout zones, metric-compatible `Carlito`/`Liberation Sans`/`Inter` fonts, and inspect LibreOffice PNG output in CI. |
| LibreOffice profile lock hangs parallel `qa-png` runs | Mandate `-env:UserInstallation=file:///tmp/lo-<uuid>` for every invocation. |
| Silent schema drift between marts and renderer | Validate every `DeckPayload` instance with Pydantic v2 (`schema_version: "1.0.0"`) before passing to `PptxRenderer`. |

---

## Phase-2 Renderer Plug-In Seam

Because `DeckRenderer` accepts only a validated `DeckPayload` JSON/Pydantic contract, Phase 2 can add alternative renderers without modifying dbt models or narrative logic:

- **`GoogleSlidesRenderer`:** Maps `DeckPayload v1.0.0` objects to Google Slides API batch requests for Workspace-native agency delivery.
- **`PptxGenJsRenderer`:** Optional Node/TS renderer consuming the identical `deck_payload_<YYYY-MM>.json` file for browser-side or serverless JS generation scenarios.

---

## Related Docs

- [SYSTEM_DESIGN.md](../SYSTEM_DESIGN.md)
- [DATA_CONTRACTS.md](../DATA_CONTRACTS.md)
- [ADR-001: dbt Transformation Engine Selection](./001-dbt-engine.md)
- [ADR-003: Narrative Engine & BYOK LLM Interface](./003-narrative-byok-interface.md)
