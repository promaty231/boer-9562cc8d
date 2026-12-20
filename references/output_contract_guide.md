# Harbor Output Contract & Scientific Provenance Guide

## 1. Runtime Directory Conventions

| Path | Role |
|---|---|
| `/skills/weekly-skill` | Installed Skill package (read-only scripts & configs) |
| `/input/case.json`, `/input/task.md`, `/input/*` | Ground-truth case inputs, raw CSV/SQLite datasets, data dictionaries, original constraints |
| `/app/work` | Intermediate inspection, SQL extraction, cleaning tables, draft JSONs |
| `/app/output` | Final deliverables: `/app/output/result.json`, figures (`.svg`, `.pdf`, `.png`), reproducible code (`.py`), standalone captions (`.md`), cleaned tables (`.csv`), audit reports (`.json`, `.md`) |

## 2. Mandatory Provenance Chain in `result.json`

`scripts/package_result.py` validates that `/app/output/result.json`:
1. Preserves `case_id` identically to `/input/case.json`.
2. Includes **every single key** required by `/input/case.json`'s `output_contract` (exact field names, no invented aliases replacing required keys).
3. Uses strict UTF-8 JSON with **no `NaN` or `Infinity`** literals.
4. Documents the full verifiable chain:
   - `status`: `"completed"` (all required outputs & audits passed), `"partial"` (explicit limits disclosed), or `"failed"` (exact failure point disclosed).
   - `sources`: exact raw file paths, SHA-256 hashes, SQLite table names, and exact SQL queries executed.
   - `change_records`: every cleaning rule applied (whitespace trim, missing token standardization, unit extraction, duplicate audit/removal, outlier flagging, derived formulas) with exact before/after row counts.
   - `uncertainty`: honest list of missing values, outliers, small-sample caveats, assumption violations, outlier sensitivity results, CJK font fallbacks, or unexplainable anomalies — **never silently hidden or fabricated**.
   - `figures` & `output_artifacts_manifest`: verified paths, byte sizes, and SHA-256 hashes of every delivered SVG, PDF, PNG, reproducible `.py` script, standalone caption `.md`, and audit report.

## 3. Honesty & Anti-Fabrication Rules

- Read actual files under `/input/` — never infer data values or schemas from dataset names or domain labels.
- Never silently delete missing rows, duplicates, or outliers without recording a rule in `change_records.json`.
- If a SQLite query fails, capture the exact error message and table schema, fix the SQL if possible, or report the honest failure.
- Save an honest partial `result.json` early if runtime budget is tight, then refine incrementally.
