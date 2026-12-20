# Publication-Grade Journal Export & Typography Specifications

All presets are encoded in `configs/journal_presets.json` and enforced by `scripts/chart_engine.py` and `scripts/audit_figure.py`.

## 1. Journal Column Width & Typography Table

| Preset Key | Target | Width (mm) | Min Font (pt) | Axis / Data Linewidth (pt) | Panel Tag Style | Export Formats |
|---|---|---|---|---|---|---|
| `nature_single` | Nature single-column | 89.0 | 5.5 | 0.60 / 1.10 | `a, b, c` bold | SVG + PDF + 300 DPI PNG |
| `nature_1.5` | Nature 1.5-column | 120.0 | 6.0 | 0.70 / 1.20 | `a, b, c` bold | SVG + PDF + 300 DPI PNG |
| `nature_double` | Nature double-column | 183.0 | 6.0 | 0.75 / 1.35 | `a, b, c` bold | SVG + PDF + 300 DPI PNG |
| `science_single` | Science single-column | 85.0 | 5.5 | 0.60 / 1.10 | `A, B, C` bold | SVG + PDF + 300 DPI PNG |
| `science_double` | Science double-column | 175.0 | 6.0 | 0.75 / 1.35 | `A, B, C` bold | SVG + PDF + 300 DPI PNG |
| `cell_double` | Cell full-width | 174.0 | 6.0 | 0.75 / 1.30 | `A, B, C` bold | SVG + PDF + 300 DPI PNG |
| `ieee_single` | IEEE single-column | 88.9 | 6.0 | 0.65 / 1.15 | `(a), (b)` | SVG + PDF + 300 DPI PNG |
| `ieee_double` | IEEE double-column | 181.9 | 6.0 | 0.75 / 1.35 | `(a), (b)` | SVG + PDF + 300 DPI PNG |
| `report_wide` | Formal scientific report | 180.0 | 6.5 | 0.80 / 1.40 | `a, b, c` bold | SVG + PDF + 300 DPI PNG |

## 2. Vector Editability & Font Embedding Requirements

Every figure MUST be exported in **all three** formats simultaneously:
1. **Editable Vector SVG (`.svg`)**:
   - `plt.rcParams["svg.fonttype"] = "none"` — preserves every title, axis label, tick label, and annotation as selectable `<text>` XML elements (verified by Layer 4 of `audit_figure.py`).
   - Allows direct post-editing in Inkscape or Illustrator without re-typing text.
2. **TrueType-Embedded Vector PDF (`.pdf`)**:
   - `plt.rcParams["pdf.fonttype"] = 42` and `ps.fonttype = 42` — embeds TrueType font subsets (avoiding bitmap Type 3 fonts rejected by journal proof engines).
3. **High-DPI Raster Preview (`.png`)**:
   - Strictly `>= 300 DPI` (`dpi >= 300`), white background (`#FFFFFF`), verified via Pillow for exact DPI metadata, physical millimeter match, non-blank ink coverage, and absence of border-clipped labels.

## 3. Chinese (CJK) & Mathematical Symbol Handling

- Always set `plt.rcParams["axes.unicode_minus"] = False` so minus signs render cleanly instead of missing-glyph boxes.
- `scripts/common.py::configure_matplotlib_fonts(require_cjk=...)` scans installed system fonts for:
  `Noto Sans CJK SC`, `Noto Sans SC`, `Source Han Sans SC`, `WenQuanYi Micro Hei`, `WenQuanYi Zen Hei`, `Microsoft YaHei`, `SimHei`, `PingFang SC`, `Droid Sans Fallback`, `Arial Unicode MS`.
- **Exception Handling**: If CJK characters are detected in data or labels and **zero** CJK fonts are installed in the runtime container:
  1. Never silently emit broken tofu boxes!
  2. `font_report["cjk_warning"]` is logged in `figure_provenance.json` and flagged by `audit_figure.py`.
  3. Either switch figure labels to clean English (preserving original Chinese column names in the data dictionary & caption) OR install/point to a local CJK font and document the choice honestly in `change_records` and `uncertainty`.
