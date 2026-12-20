# Minimal Example Illustrative Output Summary (Synthetic Example Only)

> **Notice / 示例说明**: This document shows an **illustrative example output** produced by running `run_example.sh` on the synthetic `example_dataset.csv` (`n=36` catalyst trials). It demonstrates the Skill's CLI interface and verification outputs and is **NOT** a formal benchmark case answer.

## 1. Input
- File: `examples/minimal_example/example_dataset.csv` (`36` rows, `6` columns: `trial_id`, `catalyst`, `temperature_C`, `reaction_time_min`, `yield_pct`, `selectivity_pct`).
- Intentional data hygiene cases included:
  - Trial `T12` (`Cat-A`): `yield_pct = "N/A"` (explicit missing token).
  - Trial `T36` (`Cat-C`): `yield_pct = 94.5` (flagged IQR outlier within `Cat-C`).

## 2. Pipeline Artifacts Produced (Under `$WORK_DIR`)

| Stage | Script | Key Artifacts |
|---|---|---|
| 1. Inspect | `scripts/inspect_case.py` | `inspect/data_profile.json`, `inspect/chart_recommendations.json` |
| 2. Clean & Stats | `scripts/clean_and_analyze.py` | `analysis/cleaned_data.csv`, `analysis/change_records.json`, `analysis/stats_summary.json` |
| 3. Build Figure | `scripts/chart_engine.py` | `figures/example_catalyst_fig1.{svg,pdf,png}`, `_reproduce.py`, `_caption.md`, `_provenance.json` |
| 4. 6-Layer Audit | `scripts/audit_figure.py` | `audit/example_catalyst_fig1_audit_report.json`, `_quality_checklist.md` |

## 3. Illustrative Console Verification Highlights

- **Inspection**: Detects `36` rows, `1` missing value in `yield_pct` (`'N/A'`), `1` IQR outlier, and recommends `box_violin_strip` (rejecting bar-only dynamite plots and pie charts) + `scatter_regression` (rejecting dual-axis plots).
- **Cleaning & Statistics**:
  - `change_records.json` logs `"standardize_whitespace_and_missing"` (`1` token standardized to `NULL`; zero rows silently deleted).
  - Shapiro-Wilk normality fails in `Cat-C` due to the `T36` outlier (`p < 0.05`), so the engine automatically selects **Kruskal-Wallis H test** + pairwise **Mann-Whitney U** with **Holm-Bonferroni** adjustment and records an outlier sensitivity check.
- **6-Layer Audit**:
  - `1_data_fidelity`: `PASS` (max numeric discrepancy `0.0`)
  - `2_encoding_integrity`: `PASS`
  - `3_cvd_and_grayscale_accessibility`: `PASS` (`Okabe-Ito` + distinct marker shapes)
  - `4_svg_editability_and_typography`: `PASS` (selectable `<text>` nodes preserved, font floor met)
  - `5_raster_png_and_pdf_export`: `PASS` (`300 DPI`, `183.0 mm` width, non-blank, no clipped edges)
  - `6_provenance_and_reproducibility`: `PASS` (SHA-256 verified + deterministic rerun match)
