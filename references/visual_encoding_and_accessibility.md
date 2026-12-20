# Visual Encoding, Colorblind Safety & Readability Standards

## 1. Perceptual Channel Ranking (Cleveland & McGill Hierarchy)

Encode the most important quantitative variable on the highest-precision visual channel:
1. **Position on a common aligned scale** (scatter, strip, aligned box/bar, forest plot) — highest accuracy.
2. **Length from a zero baseline** (bars, horizontal rankings — **NEVER truncate zero baseline**).
3. **Color hue / luminance** (categorical groups <=8; continuous intensity on perceptually uniform scale).
4. **Shape / linestyle / hatch** (mandatory redundant encoding for categorical series so figures remain unambiguous under color-vision deficiency and grayscale printing).
5. **Angle / area** (avoid for precise scientific comparison; reject pie charts and 3D volume charts).

## 2. Colorblind (CVD) & Grayscale Verification Rules

All palettes in `configs/palettes.json` are verified programmatically by `scripts/common.py` and `scripts/audit_figure.py` using:
- **Machado, Oliveira & Fernandes (2009)** severity-1.0 simulation matrices for **Protanopia**, **Deuteranopia**, and **Tritanopia**.
- **CIE76 `Delta-E`** pairwise separation across normal and all three CVD modes.
- **ITU-R BT.709 grayscale perceptual luminance `Delta-L*`**.

| Palette Role | Approved Defaults | Prohibited |
|---|---|---|
| Categorical (<=8 groups) | `okabe_ito`, `tol_bright`, `tol_high_contrast` (<=3), `tol_muted` (<=9) | Red-green pairs without luminance/shape redundancy; >10 ungrouped hues |
| Continuous sequential | `viridis`, `cividis`, `plasma`, `magma` | `jet`, `rainbow`, `hsv`, `gist_rainbow`, `nipy_spectral` |
| Diverging (centered at 0) | `RdBu_r`, `PuOr`, `BrBG` (strictly symmetric `[-v, +v]`) | Asymmetric diverging limits that shift neutral color off zero |

**Redundant Encoding Requirement**: Whenever >=2 categorical series are overlaid, `chart_engine.py` pairs color with a secondary channel:
- Scatter / PCA / Strip: distinct marker shape (`o`, `s`, `^`, `D`, `v`, `P`, `X`, `*`).
- Line trends / KDE: distinct linestyle (`-`, `--`, `-.`, `:`) + distinct marker.
- Grouped / Stacked bars: distinct subtle hatch pattern (`""`, `///`, `...`, `xxx`, `\\\\`).

## 3. Scale, Baseline, and Overplotting Controls

- **Zero baseline**: Enforced automatically on `grouped_bar_with_points`, `horizontal_ranking`, and `stacked_composition`. Checked by Layer 2 of `audit_figure.py`.
- **Log scale guard**: Only enable `x_scale: "log"` or `y_scale: "log"` when values are strictly positive and span >1.5 orders of magnitude (or strongly skewed). Any `<= 0` observations excluded by a log transform MUST be counted in `figure_provenance.json` and disclosed in the caption.
- **Large datasets (`n > 2000`)**: Reduce marker alpha (`0.25–0.35`), reduce marker size, and rasterize the dense scatter layer (`rasterized=True`) while keeping axes, ticks, text, and regression lines crisp vector elements.

## 4. Typography, Whitespace & Multi-Panel Reading Order

- Single-column print width (`85–89 mm`): minimum tick/annotation font size >= `5.5–6.5 pt` (never below `5.0 pt` at final print size).
- Despine top and right axes on non-matrix plots; keep subtle dashed gridlines (`alpha <= 0.30`, `linewidth <= 0.5 pt`) behind data (`set_axisbelow(True)`).
- Label multi-panel grids left-to-right, top-to-bottom (`a, b, c...` for Nature; `A, B, C...` for Science/Cell; `(a), (b), (c)...` for IEEE) with bold panel tags outside the top-left corner of each axis.
