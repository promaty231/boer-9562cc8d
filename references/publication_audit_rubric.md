# Reusable 20-Point Publication Figure Audit Rubric

This checklist corresponds directly to the automated checks in `scripts/audit_figure.py` and can be reused independently to review any scientific figure before submission.

| # | Dimension | Verification Criterion | Automated Check (`audit_figure.py`) |
|---|---|---|---|
| 1 | Data fidelity | Every plotted group `n`, mean/median, and error-bar bound matches source data (`tol <= 1e-5`) | Layer 1 |
| 2 | Data fidelity | Every plotted regression `r`, `rho`, `R^2`, slope, and intercept matches source data | Layer 1 |
| 3 | Data fidelity | Every heatmap cell & colorbar `[vmin, vmax]` matches source matrix | Layer 1 |
| 4 | Data fidelity | Legend series labels map 1-to-1 to source categories with zero orphan/missing groups | Layer 1 |
| 5 | Cleaning honesty | Missing values, exact duplicates, mixed tokens, and outliers are counted and disclosed (never silently dropped) | `change_records.json` |
| 6 | Chart selection | Chart type matches data type x analytical goal; anti-patterns (pie >5, 3D, dynamite-only, dual-y) avoided & documented | Layer 2 & `chart_recommendations.json` |
| 7 | Zero baseline | All bar/length-encoded charts include `0` on the value axis (no truncated baseline) | Layer 2 |
| 8 | Scale integrity | Log axes guard against `<= 0` values and disclose any excluded observations | Layer 2 |
| 9 | Axis units | Every quantitative axis has a clear variable name and physical unit (or explicit dimensionless note) | Layer 2 & Caption |
| 10 | Error bar clarity | Every error bar or shaded ribbon explicitly defines `SD`, `SEM`, `95% CI`, or `IQR` | Layer 2 & Caption |
| 11 | Statistical rigor | Normality & variance assumptions checked before selecting parametric vs non-parametric test | `stats_summary.json` |
| 12 | Multiple testing | Multi-group pairwise significance brackets specify adjustment method (Holm-Bonferroni / BH-FDR) & exact `p` | Layer 2 & Caption |
| 13 | CVD safety | Palette passes Machado Protanopia, Deuteranopia, and Tritanopia pairwise `Delta-E` thresholds; no rainbow/`jet` | Layer 3 |
| 14 | Grayscale safety | Series remain distinguishable in BT.709 grayscale (`Delta-L*`) or carry redundant shape/linestyle/hatch encoding | Layer 3 |
| 15 | SVG editability | Exported `.svg` preserves selectable `<text>` XML nodes (`svg.fonttype='none'`), not path outlines | Layer 4 |
| 16 | Font legibility | Minimum rendered font size meets target journal print floor (`>= 5.5–6.5 pt` at column width) | Layer 4 |
| 17 | CJK & symbols | Minus signs (`unicode_minus=False`) and any CJK text have verified font support (zero silent tofu) | Layer 4 |
| 18 | Export specs | High-DPI `.png` (`>= 300 DPI`, physical mm matches column preset, non-blank, no border clipping) + TrueType `.pdf` | Layer 5 |
| 19 | Standalone caption | Caption (`_caption.md`) is readable without main text (title, panels, `n`, units, error bars, tests, anomalies) | Layer 6 |
| 20 | Reproducibility | Raw SHA-256 + SQL + cleaning rules + frozen spec + standalone `_reproduce.py` regenerate identical metrics | Layer 6 (`--verify-rerun`) |
