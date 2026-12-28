# ADR-003: Narrative Engine & BYOK LLM Interface

- **Status:** Accepted -- Day-1 Architect Sign-Off
- **Date:** 2026-12-28
- **Decision Scope:** Automated executive commentary, RAG status logic, BYOK LLM adapter boundary, secret isolation, and numeric fidelity verification

---

## Context

Numbers alone do not close monthly agency client calls. The 8-slide Project Exodus deck pairs KPI tables and charts with concise executive framing: an overall RAG health indicator, three impact bullets, wins vs. risks, anomaly callouts, and next-month action focus items.

At the same time, automated narrative generation introduces three real risks in analytics reporting:
1. **Hallucinated figures:** Unchecked LLMs can invent percentages, swap MoM deltas, or misstate spend and refund totals.
2. **Ongoing cost & flaky CI:** Making LLM API calls mandatory breaks `$0` local runs and introduces non-deterministic failures in GitHub Actions.
3. **Secret & privacy leakage:** Embedding provider API keys in client config files (`brand.yaml`) or transmitting row-level customer orders creates unacceptable security exposure.

Project Exodus therefore needs a narrative architecture that ships **zero-cost, deterministic, and hallucination-free by default**, while still allowing agencies to opt into richer prose using their own API key (Bring Your Own Key / BYOK).

---

## Decision Drivers

- **Zero-hallucination numeric accuracy:** Every dollar value, percentage, and ratio printed in executive commentary must match reconciled dbt marts.
- **`$0` deterministic default:** Local demos, tests, and public CI run without external API keys or variable token bills.
- **No raw PII egress:** Even when optional LLM mode is enabled, only aggregated `MartSnapshot` metrics leave the machine -- never order rows, emails, names, addresses, or raw `customer_key` lists.
- **Clean secret hygiene:** API keys belong strictly in runtime environment variables, never in `brand.yaml` or Git.
- **Stable downstream contract:** Both deterministic and LLM-backed engines emit the identical `NarrativePayload` schema embedded in `DeckPayload` (`schema_version: "1.0.0"`).

---

## Options Evaluated

### Option A: Deterministic Rule Engine Only

- **Pros:**
  - `$0` runtime cost, instant execution, fully repeatable outputs, zero hallucination risk.
  - Perfect fit for automated CI and regulated/privacy-sensitive agency accounts.
- **Cons:**
  - Less stylistic variety for agencies that want tailored, natural-sounding monthly commentary across distinct client voices.

### Option B: LLM-Only Narrative Generation

- **Pros:**
  - Flexible, varied executive prose from the start.
- **Cons:**
  - Breaks `$0` offline CI and requires API secrets to run the demo pipeline.
  - Exposes agency decks to numeric hallucinations and prompt/version drift unless heavily guarded.
  - Creates unnecessary vendor lock-in for a product sold as self-owned and seat-fee-free.

### Option C: Hybrid Deterministic-First + Pluggable BYOK LLM Adapter (Recommended)

- **Pros:**
  - Preserves `$0`, deterministic, audit-ready defaults via `DeterministicRuleEngine`.
  - Enables optional prose enrichment through `ByokLlmNarrativeAdapter` when an agency sets `--narrative llm` and provides a runtime API key.
  - Validates every LLM-returned number against `MartSnapshot` and automatically falls back to `DeterministicRuleEngine` on validation failure, timeout, or schema mismatch.
- **Cons:**
  - Requires maintaining a concise `NarrativeEngine` protocol, structured output validator, and fallback telemetry field inside `DeckPayload`.

---

## Decision

Adopt **Option C (Hybrid Deterministic-First + Pluggable BYOK LLM Adapter)** via the CLI flag:

```text
--narrative rules|llm   (default: rules)
```

Pipeline boundary:

```text
MartSnapshot -> NarrativeEngine -> NarrativePayload -> DeckPayload (schema_version: "1.0.0") -> DeckRenderer
```

Implement two interchangeable adapters conforming to the `NarrativeEngine` protocol:
1. **`DeterministicRuleEngine` (default):** Evaluates explicit KPI thresholds and MoM deltas from `MartSnapshot` using audited templates and emits a validated `NarrativePayload`.
2. **`ByokLlmNarrativeAdapter` (opt-in):** Calls a user-configured LLM provider strictly using runtime environment variables, requests structured JSON conforming to `NarrativePayload`, runs numeric fidelity verification against `MartSnapshot`, and falls back automatically to `DeterministicRuleEngine` if any check fails.

### `NarrativePayload` Pydantic Schema Contract

Both engines return a Pydantic v2 `NarrativePayload` object embedded inside `DeckPayload` (`schema_version: "1.0.0"`), covering:
- `engine`: `"rules"` | `"llm"` (plus `engine_version`, `fallback_used: bool`, and `fallback_reason: str | None`)
- `overall_rag`: `"green"` | `"amber"` | `"red"` with explicit rule rationale
- `headline`: concise single-sentence executive framing
- `impact_bullets`: exactly 3 concise impact bullets referencing reconciled KPIs
- `wins`: bounded list of positive MoM or efficiency callouts
- `risks`: bounded list of anomalies, warning thresholds, or attribution caveats
- `slide_takeaways`: per-slide one-line takeaways (Slides 3-8, including Slide 7's order-date cohort refund callout)
- `next_month_actions`: 3-5 structured rows powering Slide 8's action table (priority, action, owner, metric_key, target)

---

## Deterministic RAG & Anomaly Rule Mapping

Thresholds are configurable via `dbt_project.yml` vars / `brand.yaml` so agency rules stay transparent and version-controlled alongside `mart_dq_scorecard`:

| Signal | Metric Basis | Warning / Amber Trigger | Critical / Red or Error Trigger | Narrative Mapping |
| :--- | :--- | :--- | :--- | :--- |
| **Blended MER** | `safe_divide(Net Sales, Total Ad Spend)` | MoM drop `>= 10%` or below Break-Even target band | Outside `0.5-10` sanity range or MoM drop `>= 20%` | Drives overall RAG status, efficiency bullet, and Slide 3 framing |
| **Break-Even ROAS** | Explicit `brand.yaml` value (default `1 / gross_margin_pct`, e.g., `1.67x` at `60%` margin) | Channel `Platform ROAS` within `10%` above break-even | Channel `Platform ROAS` below break-even | Shapes Slide 4 channel matrix commentary and budget reallocation actions |
| **Overlap Ratio** | `safe_divide(Meta Platform Rev + Google Platform Rev, Shopify Net Sales)` | Outside `0.8-2.0` or `> 1.5x` over-attribution warning | Impossible/broken bounds (`< 0` or `> 5.0`) hard error | Adds explicit platform over-attribution caveat footnote on Slide 2 & Slide 4 |
| **Refund Rate (Cohort)** | `safe_divide(Refunded Amount, Subtotal)` (order-date cohort) | MoM spike or daily refund rate `> 25%` | Severe SKU cluster spike or `refunded_amount > total` DQ failure | Triggers Slide 7 refund anomaly callout with order-date cohort basis footnote |
| **AOV Drift** | `safe_divide(Subtotal, Valid Orders)` vs. 28-day median (plus Discounted vs. Full-Price AOV) | Daily AOV shift `+-40%` vs. 28-day median | Sustained discount-driven `Net AOV` erosion vs. target margin | Populates Slide 7 promo/discount impact summary |
| **Daily Spend Anomaly** | Day-over-day channel ad spend | `+-50%` DoD or `> 3 sigma` | `< 0` or `>= 10x` spike | Flags pacing risk on Slide 8 Data-Quality Scorecard |

When multiple rules fire, `rag_status` takes the highest severity (`red` > `amber` > `green`), and Slide 2 surfaces the top three highest-impact bullets ordered by severity and dollar magnitude.

---

## BYOK Secret Isolation & Numeric Fidelity Guardrail

### 1. Secret Isolation (Env-Var Only)

- Provider credentials for `ByokLlmNarrativeAdapter` are read **exclusively from runtime environment variables** (`EXODUS_LLM_API_KEY`, `EXODUS_LLM_PROVIDER`, `EXODUS_LLM_MODEL`, and optional `EXODUS_LLM_BASE_URL` -- never stored in `brand.yaml`, `.pptx` metadata, `deck_payload_<YYYY-MM>.json`, or Git).
- `brand.yaml` may hold non-secret presentation preferences (tone/brand voice label, custom vocabulary, break-even margin, env var name reference), never tokens or endpoint secrets.
- Running `exodus run` without API keys defaults silently to `--narrative rules`; explicitly requesting `--narrative llm` without a configured key fails fast or falls back clearly according to CLI configuration without echoing environment contents.

### 2. Data Minimization (Zero Raw PII Egress)

- `ByokLlmNarrativeAdapter` receives **only aggregated summary values from `MartSnapshot`** (monthly/MoM KPIs, channel totals, campaign-level aggregates, top SKU rollups, DQ pass/warn counts).
- Raw CSV rows, order IDs, customer names, emails, shipping addresses, and SHA-256 `customer_key` values are **never** included in LLM prompts.

### 3. Numeric Fidelity Verification & Automatic Fallback

Before accepting any LLM-generated `NarrativePayload`, a deterministic verifier extracts numeric claims (currency amounts, percentages, multipliers/ROAS/MER, and counts) and cross-checks them against allowed values derived from `MartSnapshot`:

- **Tolerance:** `+-0.1%` for relative/percentage figures and `+-$1` for rounded currency amounts.
- **Failure Behavior:** If any numeric claim falls outside tolerance, if JSON schema validation fails, or if the provider call errors/times out, the adapter logs a structured warning, sets `fallback_used: true` with a concise `fallback_reason`, and **automatically substitutes the output of `DeterministicRuleEngine`**.
- This guarantees that `--narrative llm` can never silently publish a hallucinated KPI into an agency client deck.

---

## Consequences

### Positive

- **`$0` CI & offline reliability:** GitHub Actions and local demo builds always pass without API keys or token spend.
- **Zero hallucination by default:** `DeterministicRuleEngine` computes every statement directly from reconciled dbt marts, and BYOK mode enforces numeric fidelity with automatic fallback.
- **Privacy-preserving BYOK:** Only aggregated metrics leave the local environment, and secrets remain isolated in env vars.
- **Auditability:** Persisted `deck_payload_<YYYY-MM>.json` records `engine` and whether `fallback_used` occurred.

### Negative

- **Template authoring effort:** Rule-based prose requires careful copywriting to read crisply for executive audiences.
- **Regex/parser edge cases in fidelity check:** Unusual prose phrasings of numbers in LLM outputs may occasionally trigger a conservative fallback to `DeterministicRuleEngine` (intentionally preferring safety over unverified numbers).

### Risks & Mitigations

| Risk | Mitigation |
| :--- | :--- |
| LLM invents a rounded figure that slightly disagrees with a chart | Strict `+-0.1%` / `+-$1` check against `MartSnapshot`; supply pre-formatted canonical KPI strings inside the prompt context and reject mismatches. |
| Agency accidentally commits an API key into `brand.yaml` | Reject unknown secret-like keys via Pydantic `extra="forbid"` validation on `brand.yaml` schema and keep env-var-only loading. |
| Unexplained tone changes between months | Persist `engine` and `fallback_used` metadata inside `deck_payload_<YYYY-MM>.json` for reviewability. |

---

## Related Docs

- [SYSTEM_DESIGN.md](../SYSTEM_DESIGN.md)
- [DATA_CONTRACTS.md](../DATA_CONTRACTS.md)
- [ADR-001: dbt Transformation Engine Selection](./001-dbt-engine.md)
- [ADR-002: Presentation Rendering Engine & Visual QA Stack](./002-pptx-engine.md)
