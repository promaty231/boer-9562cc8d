# Scientific Data Visualization Skill (`scientific-data-visualization`)

A reusable, deterministic Agent Skill for **科研数据可视化 (Scientific Data Visualization)** that turns raw scientific datasets (CSV, TSV, JSON, JSONL, SQLite) and data dictionaries into **publication-ready figures, reproducible Python code, standalone captions, assumption-gated statistical analyses, and 6-layer audited deliverables**.

## 1. Directory Structure

```text
.
├── SKILL.md                                  # Core Agent playbook (YAML frontmatter + 5-step workflow)
├── SUBMISSION.md                             # Challenge submission overview (好任务 / 好作品 / 好效果)
├── README.md                                 # Developer & user documentation (this file)
├── configs/
│   ├── palettes.json                         # CVD-safe palettes (Okabe-Ito, Tol, Viridis, RdBu_r) + redundant encodings
│   ├── journal_presets.json                  # Nature, Science, Cell, IEEE, Formal Report layout & DPI presets
│   └── chart_rules.json                      # Data-type x analytical-goal chart selection & anti-pattern rules
├── scripts/
│   ├── common.py                             # Universal CSV/JSON/SQLite loader, SHA-256, CJK font discovery, CVD/Lab color math
│   ├── inspect_case.py                       # Step 1: Case/contract/SQLite/data profiler & chart recommender
│   ├── clean_and_analyze.py                  # Step 2: Rule-based cleaner with change logs & assumption-gated stats
│   ├── chart_engine.py                       # Step 3: Declarative 11-chart publication multi-panel Matplotlib engine
│   ├── audit_figure.py                       # Step 4: 6-layer deterministic fidelity, CVD/grayscale, SVG & PNG auditor
│   └── package_result.py                     # Step 5: Harbor output_contract result.json assembler & validator
├── references/
│   ├── chart_selection_matrix.md             # Chart selection matrix & statistical assumption pairing
│   ├── visual_encoding_and_accessibility.md  # Visual encoding hierarchy, Machado CVD & BT.709 grayscale rules
│   ├── journal_export_specs.md               # Journal column widths, vector embedding, CJK font handling
│   ├── output_contract_guide.md              # Harbor result.json & full provenance guidelines
│   └── publication_audit_rubric.md           # Reusable 20-point scientific figure audit rubric
└── examples/
    └── minimal_example/
        ├── example_dataset.csv               # Synthetic illustrative catalyst dataset (n=36, 1 missing, 1 outlier)
        ├── example_spec.json                 # Declarative 2-panel Nature double-column figure spec
        ├── run_example.sh                    # End-to-end minimal invocation script
        └── EXAMPLE_OUTPUT_SUMMARY.md         # Clearly labeled illustrative example summary
```

## 2. Environment & Dependencies

- **Python**: `>= 3.9` (tested on Python 3.14)
- **Required scientific Python packages** (preinstalled in standard `scientific-python` Harbor images):
  - `numpy`
  - `scipy`
  - `matplotlib`
  - `Pillow` (`PIL`, used by Layer 5 pixel-level PNG DPI/ink/clipping verification; degrades gracefully with an explicit warning if absent)
- **Standard library only for data/DB I/O**: `csv`, `json`, `sqlite3`, `xml.etree.ElementTree`, `hashlib`, `ast` — zero dependency on `pandas`, `seaborn`, or `scikit-learn` for maximum portability and startup speed.
- **Installation (standalone)**:
  ```bash
  pip install numpy scipy matplotlib pillow
  ```

## 3. Font & Export Policy

- **Editable SVG**: `svg.fonttype = 'none'` (all text preserved as selectable XML `<text>` elements).
- **Publication PDF**: `pdf.fonttype = 42`, `ps.fonttype = 42` (TrueType subset embedding).
- **High-DPI PNG**: `>= 300 DPI` matched to journal column width (`85–183 mm`).
- **Minus signs**: `axes.unicode_minus = False`.
- **CJK Discovery**: Auto-detects `Noto Sans CJK SC`, `Source Han Sans SC`, `WenQuanYi Micro Hei`, `Microsoft YaHei`, `SimHei`, `PingFang SC`, etc. If CJK text is present without an installed CJK font, the engine emits an explicit warning in `font_report` and `audit_figure.py` rather than silently producing broken glyphs.

## 4. Minimal Usage Example

Run the bundled synthetic example (writes to `/tmp/sciviz_example_run` without modifying the Skill directory):

```bash
bash examples/minimal_example/run_example.sh /tmp/sciviz_example_run
```

Or on Windows PowerShell:

```powershell
python scripts/inspect_case.py --data examples/minimal_example/example_dataset.csv --out-dir .\tmp_run\inspect
python scripts/clean_and_analyze.py --input examples/minimal_example/example_dataset.csv --auto-stats --out-dir .\tmp_run\analysis
python scripts/chart_engine.py --spec examples/minimal_example/example_spec.json --data .\tmp_run\analysis\cleaned_data.csv --out-dir .\tmp_run\figures
python scripts/audit_figure.py --provenance .\tmp_run\figures\example_catalyst_fig1_provenance.json --source-data .\tmp_run\analysis\cleaned_data.csv --out-dir .\tmp_run\audit --verify-rerun --strict
```

## 5. Applicability Boundaries & Limitations

- **Best suited for**: Structured tabular and relational (SQLite) scientific datasets up to ~100,000 rows requiring reproducible statistical analysis, evidence-backed chart selection, journal-grade multi-panel figures, and quantitative data-to-visual verification.
- **Not designed for**: Experimental design, novel statistical model invention, 3D volumetric rendering, geospatial GIS map projections, interactive web dashboards, or manual artistic illustration.
- **Known limits**:
  - `chart_engine.py` provides 11 high-frequency scientific chart types; specialized domain plots (e.g., phylogenetic trees, Kaplan-Meier survival curves with risk tables) should be authored via custom Matplotlib scripts reusing `scripts/common.py` and verified through `scripts/audit_figure.py`.
  - Layer 5 edge-clipping detection uses a 2-pixel border ink heuristic; visual inspection of the rendered `.png` remains recommended for complex custom annotations.

## 6. Maintenance & Versioning

- **Version**: `1.0.0`
- **Config Schema**: Declarative JSON schemas under `configs/` (`schema_version: "1.0.0"`) can be extended with new journal presets, palettes, or chart rules without modifying script logic.
- **Reproducibility**: All scripts are deterministic given `--spec` (`seed: 42` default) and verify input/output SHA-256 checksums end-to-end.
