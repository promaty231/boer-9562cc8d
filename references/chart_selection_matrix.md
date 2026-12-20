# Scientific Chart Selection Matrix & Anti-Pattern Guide

Use this matrix together with `configs/chart_rules.json` and `scripts/inspect_case.py` (`chart_recommendations.json`) to justify every chosen chart type and explicitly document rejected alternatives.

## 1. Decision Matrix (Data Structure x Analytical Goal)

| Analytical Goal | Data Signature | Primary Recommendation (`chart_engine.py`) | Valid Alternatives | Explicit Anti-Patterns (Reject & Explain Why) |
|---|---|---|---|---|
| **Group comparison** | 1 categorical group (2–8 levels) + 1 continuous outcome | `box_violin_strip` (shows distribution + raw points + mean + median/IQR + `n` + brackets) | `grouped_bar_with_points` (strictly zero-baseline + explicit error bar def + raw points), `forest_effect` | Bar-only ("dynamite") plots without raw points (hides skewness/bimodality); pie charts; connecting unordered groups with lines |
| **Bivariate correlation / regression** | 2 continuous variables (+ optional group hue or continuous color) | `scatter_regression` (raw points + OLS line + 95% CI ribbon + `r`, `rho`, `R2`, `p`, `n`) | `residual_diagnostic` (paired as companion panel) | Dual-y line overlay (arbitrary scale alignment misleads correlation); binning continuous `x` into arbitrary bars |
| **Single / grouped distribution** | 1 continuous variable (+ optional 2–4 groups) | `distribution_hist_kde` (density histogram + KDE + median line; `log10` only when strictly positive & skewed) | `box_violin_strip` | Mean +/- SD bar alone (can imply impossible negative values on skewed data) |
| **Temporal / dose-response trend** | 1 datetime or ordered numeric `x` + continuous `y` (<=6 series) | `line_trend_ci` (distinct color + linestyle + marker + shaded explicit CI/SD ribbon) | `scatter_regression` (for noisy continuous dose) | Side-by-side grouped bars (breaks temporal continuity); 3D ribbon plots (perspective distortion) |
| **Multivariate correlation structure** | 3–15 continuous variables | `correlation_heatmap` (CVD-safe diverging `RdBu_r`/`PuOr`/`BrBG` centered at 0, `[-1, 1]` colorbar, cell `r` + stars) | `pca_biplot` | Rainbow/`jet` colormaps (non-monotonic luminance creates false boundaries); radar/spider charts (area depends on arbitrary axis order) |
| **Multivariate group separation** | 3+ continuous features + 1 class label | `pca_biplot` (z-score standardized PCA, PC1/PC2 variance %, color + marker shape, top loadings) | `correlation_heatmap` + faceted `box_violin_strip` | Unstandardized PCA on mixed-unit variables (largest numeric unit dominates PC1) |
| **High-cardinality ranking** | 1 categorical (>8 levels) + 1 numeric value | `horizontal_ranking` (sorted descending, anchored at 0, auto top-K + `Other (k=...)`) | Faceted small multiples | Vertical bars with overlapping/cramped rotated labels; pie chart with >5 slices |
| **Part-to-whole composition** | Grouping category + <=6 composition parts summing to 100% | `stacked_composition` (100% stacked bar + hatches + direct % labels + `n`) | `horizontal_ranking` | Side-by-side multiple pie charts (angle comparison across pies is inaccurate) |
| **Model / contrast effect summary** | Multiple predictors or contrasts with estimates + 95% CIs | `forest_effect` (point + 95% CI whiskers + vertical null reference line + numeric table column) | `grouped_bar_with_points` | Bars for signed betas or odds ratios (obscures symmetric null interval) |

## 2. Statistical Assumption-to-Summary Pairing

Never choose error bars or hypothesis tests blindly. Always inspect `stats_summary.json` from `scripts/clean_and_analyze.py`:

1. **Normal & homoscedastic (`Shapiro p >= 0.05` and `Levene p >= 0.05`)**:
   - Summary: `Mean +/- 95% CI` (preferred for inference) or `Mean +/- SD` (for data dispersion).
   - Test: Welch's t-test (2 groups) or One-way ANOVA (>=3 groups) + Holm-Bonferroni post-hoc + Cohen's `d` / `eta^2`.
2. **Skewed, non-normal, outliers, or small `n` (`Shapiro p < 0.05` or `n < 10`)**:
   - Summary: `Median [IQR]` with **every individual observation plotted** (`box_violin_strip`).
   - Test: Mann-Whitney U (2 groups) or Kruskal-Wallis H (>=3 groups) + Holm-Bonferroni post-hoc + Cliff's `delta` / `epsilon^2`.
3. **Insufficient sample size (`n < 3` in a group)**:
   - Skip formal p-values; plot individual points only and disclose `"insufficient_n"` in caption and `uncertainty`.
