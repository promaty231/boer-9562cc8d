---
name: scientific-data-visualization
description: >-
  End-to-end verifiable scientific data analysis and publication-grade data
  visualization (科研数据可视化). Use whenever a task involves inspecting raw
  CSV/TSV/JSON/SQLite datasets and data dictionaries, deterministic rule-based
  cleaning with change logs, assumption-gated statistical tests (normality,
  variance homogeneity, parametric vs non-parametric, effect sizes, Holm/FDR
  correction), evidence-backed chart selection with anti-pattern rejection,
  colorblind-safe and grayscale-verified multi-panel Matplotlib figures,
  editable SVG + TrueType PDF + >=300 DPI PNG export, standalone captions and
  reproducible plotting code, 6-layer data-to-visual fidelity auditing, and
  Harbor result.json output-contract packaging.
---

# Scientific Data Visualization (`scientific-data-visualization`)

Transform raw scientific tables or SQLite databases into **verifiable, publication-ready figures, reproducible plotting code, standalone captions, statistical tables, and audited `result.json` deliverables** — ensuring every visual element maps 1-to-1 to source data and survives independent rerun.

Resolve `SKILL_DIR` at runtime:
- In Harbor evaluation: `SKILL_DIR="/skills/weekly-skill"`
- Standalone / local: directory containing this `SKILL.md`

Work inside `/app/work`; write final deliverables and `/app/output/result.json` under `/app/output`.

---

## Core Scientific Principles (Non-Negotiable)

1. **Read actual input files first** — Never assume schema, units, or values from dataset names or domain labels. Inspect `/input/case.json`, `/input/task.md`, data dictionaries, CSV/JSON files, and SQLite tables directly.
2. **Never silently alter data** — Preserve raw file SHA-256 and exact SQL queries. Standardize missing tokens without silent deletion; retain exact duplicates and IQR/MAD outliers by default (or record explicit cleaning rules, affected row counts, and sensitivity checks in `change_records.json`).
3. **Justify chart selection & reject anti-patterns** — Match chart type to data signature x analytical goal (`configs/chart_rules.json`), and explicitly state why unsuitable charts (e.g., pie charts for unordered comparison, dynamite bars hiding distributions, dual-y axes, rainbow/`jet` colormaps) are rejected.
4. **Assumption-gated statistics & explicit error bars** — Check normality (Shapiro-Wilk) and variance homogeneity (Brown-Forsythe Levene) before selecting parametric vs non-parametric tests. Every error bar or ribbon MUST explicitly state `SD`, `SEM`, `95% CI`, or `IQR`, plus exact `n` and multiple-testing adjustment (`Holm-Bonferroni` / `BH-FDR`).
5. **Accessible, editable, publication-grade export** — Always export editable vector `.svg` (`svg.fonttype='none'`), TrueType-embedded `.pdf` (`pdf.fonttype=42`), and `>= 300 DPI` `.png` matched to a journal column-width preset, using CVD-safe palettes (`okabe_ito`, `tol_bright`, `viridis`, `RdBu_r`) paired with redundant marker/linestyle/hatch encoding.
6. **Audit before delivery & save early** — Run `audit_figure.py` on every figure before packaging `/app/output/result.json`. Save an honest partial `result.json` early if runtime budget is tight, then refine incrementally. Never fabricate missing data or scores.

---

## 5-Step Execution Workflow

### Step 1: Inspect Case, Contract, Data Dictionaries & SQLite Schemas

Run this first to inspect every file in `/input` in a single command:

```bash
python "${SKILL_DIR}/scripts/inspect_case.py" \
  --input-dir /input \
  --out-dir /app/work/inspect
```

Read `/app/work/inspect/case_summary.json`, `data_profile.json`, and `chart_recommendations.json` (plus full `/input/task.md` and `/input/case.json`) to confirm:
- Exact `case_id` and every required field in `output_contract`
- Exact field semantics, physical units, and constraints from data dictionaries
- SQLite table schemas, row counts, missingness, exact duplicates, mixed-unit tokens, outliers, skewness, and CJK presence
- Recommended chart types and rejected anti-patterns

---

### Step 2: Deterministic Extraction, Cleaning & Assumption-Gated Statistics

Run on CSV/TSV/JSON or SQLite (`--table` or `--sql` / `--sql-file`):

```bash
python "${SKILL_DIR}/scripts/clean_and_analyze.py" \
  --input /input/<dataset_file> \
  --table <optional_sqlite_table> \
  --rules /app/work/cleaning_rules.json \
  --analysis-spec /app/work/analysis_spec.json \
  --auto-stats \
  --out-dir /app/work/analysis
```

Outputs under `/app/work/analysis`:
- `raw_snapshot_meta.json`: source path, SHA-256, SQL query, raw dimensions
- `cleaned_data.csv`: cleaned table (copy to `/app/output/data/` if requested by task)
- `change_records.json`: exact rule-by-rule audit trail (`row_count_before/after`, affected indices, cleaned SHA-256)
- `stats_summary.json`: descriptives (`n`, `mean`, `sd`, `sem`, `ci95`, `median`, `iqr`, `skewness`, outliers), assumption checks (Shapiro-Wilk + Levene), primary + sensitivity group tests (`Welch t`/`ANOVA` vs `Mann-Whitney`/`Kruskal-Wallis`, effect sizes, `Holm-Bonferroni` & `BH-FDR` pairwise p-values, outlier sensitivity), regressions (`r`, `rho`, `R^2`, `slope`, `RMSE`, residual normality), and Pearson/Spearman correlation matrices.

Optional `cleaning_rules.json` keys (omit file for non-destructive audit mode):
`strip_whitespace`, `standardize_missing_tokens`, `rename_columns`, `extract_mixed_units`, `drop_exact_duplicates` (default `false`), `filter_rows`, `derived_columns` (safe arithmetic AST), `missing_strategy` (`"keep"` | `"drop_rows"` | `"impute_median"` | `"impute_mean"`), `outlier_strategy` (`"flag_only"` | `"winsorize"` | `"exclude"`).

---

### Step 3: Build Declarative Publication-Grade Figures

Create `/app/work/<fig_id>_spec.json` and run:

```bash
python "${SKILL_DIR}/scripts/chart_engine.py" \
  --spec /app/work/<fig_id>_spec.json \
  --out-dir /app/output/figures
```

Produces 7 linked deliverables per figure:
- `<fig_id>.svg` (editable `<text>` vector), `<fig_id>.pdf` (TrueType vector), `<fig_id>.png` (`>= 300 DPI`)
- `<fig_id>_reproduce.py` (standalone deterministic reproduction script) + `<fig_id>_spec.json` (frozen spec)
- `<fig_id>_caption.md` (standalone publication caption with units, `n`, error bars, tests, anomalies)
- `<fig_id>_provenance.json` (element-level data-to-visual manifest)

#### Quick Spec Reference (`figure_spec.json`)
- Top-level keys: `figure_id`, `title`, `journal_preset` (`nature_single` | `nature_1.5` | `nature_double` | `science_single` | `science_double` | `cell_double` | `ieee_single` | `ieee_double` | `report_wide`), `dpi` (`>=300`), `seed` (default `42`), `data_path`, optional `table`/`sql`, `data_note`, `layout` (`{"nrows": 1, "ncols": 2}`), `panels` (list).
- Supported `chart_type` values (see `references/chart_selection_matrix.md`):
  - `box_violin_strip`: `x`, `y`, `x_label`, `y_label`, `y_unit`, `show_violin`, `show_points`, `show_significance`
  - `grouped_bar_with_points`: `x`, `y`, `error_bar` (`"ci95"` | `"sd"` | `"sem"` | `"iqr"`), `use_hatches`, `show_points`, `show_significance` (strictly zero-baseline!)
  - `scatter_regression`: `x`, `y`, optional `hue` or `color_col` + `cmap`, `x_unit`, `y_unit`, `show_regression`, `x_scale`/`y_scale`
  - `line_trend_ci`: `x` (numeric/datetime), `y`, optional `hue`, `error_bar` (`"ci95"` | `"sd"` | `"sem"` | `"iqr"`)
  - `distribution_hist_kde`: `x`, optional `hue`, `x_unit`, `x_scale` (`"linear"` | `"log"`)
  - `correlation_heatmap`: `columns`, `method` (`"pearson"` | `"spearman"`), `cmap` (`"RdBu_r"` | `"PuOr"` | `"BrBG"`), `mask_upper`
  - `residual_diagnostic`: `x`, `y`, `y_label`, `y_unit`
  - `stacked_composition`: `x`, `part`, `x_label`, `part_label` (100% normalized + hatches)
  - `forest_effect`: `y` + `features` (auto Pearson r + 95% CI) OR explicit `items: [{label, estimate, ci_low, ci_high}]`, `null_value`
  - `pca_biplot`: `features`, optional `hue`, `top_loadings` (z-score standardized SVD)
  - `horizontal_ranking`: `category`, `value`, `agg` (`"mean"` | `"median"` | `"sum"`), `top_k` (default `12`, auto `"Other"`)

*If a task requires a specialized custom figure not covered by the 11 built-in panel types*, write a clean custom Matplotlib script importing `configure_matplotlib_fonts` and `audit_palette_accessibility` from `${SKILL_DIR}/scripts/common.py`, export SVG (`svg.fonttype='none'`), PDF (`pdf.fonttype=42`), and 300 DPI PNG, and emit a matching `_provenance.json` so Step 4 can still audit it.

---

### Step 4: Run 6-Layer Deterministic Quality & Fidelity Audit

Run on every generated figure:

```bash
python "${SKILL_DIR}/scripts/audit_figure.py" \
  --provenance /app/output/figures/<fig_id>_provenance.json \
  --source-data /app/work/analysis/cleaned_data.csv \
  --out-dir /app/output/audit \
  --verify-rerun \
  --strict
```

The auditor verifies:
1. **Data-to-visual fidelity** (independently recomputes every plotted group mean/median/CI/SD, regression `r`/`rho`/`R^2`, heatmap cell vs source CSV; tolerance `1e-5`)
2. **Encoding & scientific integrity** (zero-baseline on bars, no prohibited `jet`/`rainbow` colormaps, explicit error bar definitions, log-scale non-positive disclosure, significance metadata)
3. **CVD & grayscale accessibility** (Machado Protanopia/Deuteranopia/Tritanopia `Delta-E` + BT.709 grayscale `Delta-L*` + redundant encoding check)
4. **SVG editability & typography** (parses `.svg` XML for selectable `<text>` nodes, font-size floor, CJK font status)
5. **Raster PNG & PDF export** (`>= 300 DPI`, physical mm matches preset, non-blank ink ratio, border-clipping check, valid PDF header)
6. **Provenance & determinism** (SHA-256 verification, caption & script presence, `--verify-rerun` identical regeneration)

If any check reports `FAIL`, fix the spec/data and re-run Steps 3–4 before packaging!

---

### Step 5: Package & Strictly Validate `/app/output/result.json`

Write `/app/work/result_draft.json` containing ALL required `output_contract` fields from `/input/case.json` (analytical findings, chart selection rationale + rejected alternatives, statistical conclusions, caption text, uncertainty disclosures, and artifact paths), then assemble and validate:

```bash
python "${SKILL_DIR}/scripts/package_result.py" \
  --case-json /input/case.json \
  --draft /app/work/result_draft.json \
  --changes /app/work/analysis/change_records.json \
  --stats /app/work/analysis/stats_summary.json \
  --provenance /app/output/figures/<fig_id>_provenance.json \
  --audit /app/output/audit/<fig_id>_audit_report.json \
  --output /app/output/result.json \
  --strict
```

Verify that `contract_validation.all_required_present == true` and all referenced artifact files exist under `/app/output/`.

---

## Exception & Edge-Case Handling

| Condition | Required Handling |
|---|---|
| **Missing values / dirty tokens** (`"N/A"`, `"--"`, `"12.5 MPa"`) | Keep raw file untouched; standardize via `clean_and_analyze.py`; report exact missing counts per column in `change_records.json`, caption, and `uncertainty`. |
| **Exact duplicate rows** | Retained by default with exact count & row indices logged; drop ONLY if justified by task/data dictionary and record rule + before/after counts. |
| **Outliers (IQR / MAD)** | Flagged via `outlier_strategy: "flag_only"` and retained in primary visualization; always report `outlier_sensitivity_check` in `stats_summary.json` and `uncertainty`. |
| **Insufficient sample size (`n < 3`)** | Skip invalid parametric tests; plot individual points only; record `status: "insufficient_n"` honestly. |
| **High cardinality (`> 8–10` categories)** | Switch to `horizontal_ranking` (auto `top_k` + `"Other"`) or multi-panel faceting; never cram >10 colors into one panel. |
| **SQLite query error** | `clean_and_analyze.py` writes `query_error.json` with exact `sqlite3.Error`; inspect `case_summary.json`'s `sqlite_databases` DDL, fix SQL, or disclose partial status honestly. |
| **Missing CJK system fonts** | `font_report.cjk_warning` triggers audit warning; never silently ship tofu boxes — switch plot labels to English (retaining original CJK column names in dictionary/caption) and log in `change_records`. |
| **Large dataset (`n > 2000`)** | `chart_engine.py` auto-lowers alpha and rasterizes dense scatter points while keeping axes/text vector; disclose exact `n` in caption. |

---

## Scope, Boundaries & Reference Files

- **In scope**: Verifiable tabular/SQLite data inspection, rule-based cleaning with change logs, assumption-gated descriptive & inferential statistics, chart selection & anti-pattern rejection, accessible multi-panel publication figure generation, SVG/PDF/PNG export, standalone captions, and 6-layer automated verification.
- **Out of scope**: Experimental study design, novel statistical method invention, full manuscript writing, artistic photo retouching, or fabricating missing scientific measurements.
- **References** (open only when needed):
  - `references/chart_selection_matrix.md` — Data signature x goal matrix & statistical summary pairing
  - `references/visual_encoding_and_accessibility.md` — Cleveland-McGill encoding, CVD/grayscale math, overplotting
  - `references/journal_export_specs.md` — Journal column widths, vector embedding, CJK font policy
  - `references/output_contract_guide.md` — Harbor `result.json` & provenance contract
  - `references/publication_audit_rubric.md` — Reusable 20-point scientific figure audit checklist
  - `examples/minimal_example/` — Minimal synthetic end-to-end runnable example (`run_example.sh`)
