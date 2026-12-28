export const repo = "https://github.com/cristopherfelime/project-exodus";
export const sample = {
  href: "/downloads/demo_2026-11.pptx",
  download: "Solstice_Botanics_2026-11_Sample.pptx",
};

export const slides = [
  {
    title: "Title & Reporting Period",
    caption: "Set the agency name, client brand and reporting window once for the entire deck.",
  },
  {
    title: "Executive Summary",
    caption: "Sales grew 46.7%, but efficiency missed its target. Four editable KPI cards explain the trade-off.",
  },
  {
    title: "Financial & Efficiency Health",
    caption: "Track net sales against marketing efficiency over time. Edit the KPI cards directly in PowerPoint.",
    chart: true,
  },
  {
    title: "Paid Channel Matrix",
    caption: "Compare Meta and Google claims with Shopify sales before using reported returns to set budgets.",
  },
  {
    title: "Meta Ads Deep Dive",
    caption: "Read spend and return on ad spend together, then edit the campaign table for the client meeting.",
    chart: true,
  },
  {
    title: "Google Ads Deep Dive",
    caption: "Compare four segments in a native PowerPoint chart. Non-brand search trails at 2.82x return.",
  },
  {
    title: "Product, Promo & Refund Health",
    caption: "Trace the refund spike to SB-SERUM-01. The table allocates refunds to the original order month.",
  },
  {
    title: "Next-Month Action Plan & Data-Quality Scorecard",
    caption: "Assign next steps to owners and check the evidence behind two dbt warnings before delivery.",
  },
].map((slide, i) => ({
  ...slide,
  src: `/slides/slide-${i + 1}.png`,
  badge: slide.chart ? "Native PPTX + 300-DPI Matplotlib" : "Native Editable PPTX",
}));

export const pipeline = [
  ["csv", "CSV exports", "Shopify Orders, Meta Ads and Google Ads"],
  ["shield", "Python ingest", "Normalize CSV quirks and hash customer identifiers with SHA-256 before dbt."],
  ["database", "DuckDB + dbt", "One database per client. Medallion layers from raw to mart."],
  ["rules", "Narrative", "Deterministic rules by default. Optional LLM with your own key (BYOK)."],
  ["code", "DeckPayload", "Pydantic validates the versioned JSON contract."],
  ["slides", "Render & QA", "Hybrid PowerPoint rendering with isolated LibreOffice visual QA."],
  ["send", "Delivery", "Publish a static showcase or send the client an editable deck."],
] as const;

export const resources = [
  ["Source", repo],
  ["SYSTEM_DESIGN.md", `${repo}/blob/main/docs/SYSTEM_DESIGN.md`],
  ["DATA_CONTRACTS.md", `${repo}/blob/main/docs/DATA_CONTRACTS.md`],
  ["ADR 001", `${repo}/blob/main/docs/adr/001-dbt-engine.md`],
  ["ADR 002", `${repo}/blob/main/docs/adr/002-pptx-engine.md`],
  ["ADR 003", `${repo}/blob/main/docs/adr/003-narrative-byok-interface.md`],
  ["Sample CSVs with export quirks (<13 KB)", `${repo}/tree/main/clients/demo/samples`],
];
