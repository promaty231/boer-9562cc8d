#!/usr/bin/env bash
# Minimal end-to-end runnable example (synthetic illustrative dataset).
# Writes outputs to /tmp/sciviz_example_run so the Skill directory stays clean.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
WORK_DIR="${1:-/tmp/sciviz_example_run}"

mkdir -p "${WORK_DIR}/inspect" "${WORK_DIR}/analysis" "${WORK_DIR}/figures" "${WORK_DIR}/audit"

# Step 1: Inspect data & generate chart recommendations
python3 "${SKILL_DIR}/scripts/inspect_case.py" \
  --data "${SCRIPT_DIR}/example_dataset.csv" \
  --out-dir "${WORK_DIR}/inspect"

# Step 2: Clean (non-destructively with change records) & run assumption-gated statistics
python3 "${SKILL_DIR}/scripts/clean_and_analyze.py" \
  --input "${SCRIPT_DIR}/example_dataset.csv" \
  --auto-stats \
  --out-dir "${WORK_DIR}/analysis"

# Step 3: Build publication-grade multi-panel figure (SVG + PDF + 300 DPI PNG + code + caption + provenance)
python3 "${SKILL_DIR}/scripts/chart_engine.py" \
  --spec "${SCRIPT_DIR}/example_spec.json" \
  --data "${WORK_DIR}/analysis/cleaned_data.csv" \
  --out-dir "${WORK_DIR}/figures"

# Step 4: Run 6-layer deterministic fidelity, CVD/grayscale, SVG editability & rerun audit
python3 "${SKILL_DIR}/scripts/audit_figure.py" \
  --provenance "${WORK_DIR}/figures/example_catalyst_fig1_provenance.json" \
  --source-data "${WORK_DIR}/analysis/cleaned_data.csv" \
  --out-dir "${WORK_DIR}/audit" \
  --verify-rerun \
  --strict

echo "Minimal example completed successfully under: ${WORK_DIR}"
