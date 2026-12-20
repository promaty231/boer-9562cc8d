#!/usr/bin/env python3
"""Step 5: Assemble and strictly validate /app/output/result.json against
/input/case.json's output_contract and Harbor runtime provenance rules.

Usage:
  python scripts/package_result.py \
    --case-json /input/case.json \
    --draft /app/work/result_draft.json \
    --changes /app/work/analysis/change_records.json \
    --stats /app/work/analysis/stats_summary.json \
    --provenance /app/output/figures/fig1_provenance.json \
    --audit /app/output/audit/fig1_audit_report.json \
    --output /app/output/result.json --strict
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict, List, Optional

from common import read_json, sha256_file, write_json
from inspect_case import extract_output_contract_keys


def collect_artifact_manifest(output_root: Path) -> List[Dict[str, Any]]:
    """Inventory all actual files present under the output directory."""
    if not output_root.exists():
        return []
    manifest = []
    for p in sorted(output_root.rglob("*")):
        if p.is_file() and p.name != "result.json":
            manifest.append(
                {
                    "relative_path": str(p.relative_to(output_root)).replace("\\", "/"),
                    "path": str(p.resolve()),
                    "ext": p.suffix.lower(),
                    "size_bytes": p.stat().st_size,
                    "sha256": sha256_file(p),
                }
            )
    return manifest


def package_result(
    case_json_path: Optional[Path],
    draft_path: Path,
    output_path: Path,
    changes_paths: List[Path],
    stats_paths: List[Path],
    provenance_paths: List[Path],
    audit_paths: List[Path],
    strict: bool = False,
) -> Dict[str, Any]:
    draft = read_json(draft_path)
    if not isinstance(draft, dict):
        raise ValueError("Draft result JSON must be a JSON object.")

    result: Dict[str, Any] = dict(draft)

    # Extract case_id and output_contract requirements
    required_keys: List[str] = []
    case_id = result.get("case_id")
    if case_json_path and case_json_path.exists():
        case_obj = read_json(case_json_path)
        cinfo = extract_output_contract_keys(case_obj)
        if cinfo["case_id"] is not None:
            case_id = cinfo["case_id"]
        required_keys = cinfo["required_keys"]

    if case_id is not None:
        result["case_id"] = case_id

    # Gather sources, change_records, provenance, and audit summaries
    sources: List[Dict[str, Any]] = list(result.get("sources", [])) if isinstance(result.get("sources"), list) else []
    seen_src = {s.get("path") for s in sources if isinstance(s, dict)}
    change_records: List[Any] = list(result.get("change_records", [])) if isinstance(result.get("change_records"), list) else []

    for cp in changes_paths:
        if cp.exists():
            cobj = read_json(cp)
            raw_src = cobj.get("raw_source")
            if isinstance(raw_src, dict) and raw_src.get("path") not in seen_src:
                sources.append(raw_src)
                seen_src.add(raw_src.get("path"))
            for rec in cobj.get("change_records", []):
                change_records.append(rec)

    figure_summaries = []
    for pp in provenance_paths:
        if pp.exists():
            pobj = read_json(pp)
            raw_src = pobj.get("source_meta")
            if isinstance(raw_src, dict) and raw_src.get("path") not in seen_src:
                sources.append(raw_src)
                seen_src.add(raw_src.get("path"))
            figure_summaries.append(
                {
                    "figure_id": pobj.get("figure_id"),
                    "title": pobj.get("title"),
                    "journal_preset": pobj.get("journal_preset"),
                    "canvas_mm": pobj.get("canvas_mm"),
                    "exported_files": pobj.get("exported_files"),
                    "reproducible_script": pobj.get("reproducible_script"),
                    "caption_path": pobj.get("caption_path"),
                    "provenance_path": str(pp.resolve()),
                    "panel_count": len(pobj.get("panels", [])),
                    "panel_types": [p.get("chart_type") for p in pobj.get("panels", [])],
                }
            )

    audit_summaries = []
    any_audit_fail = False
    for ap in audit_paths:
        if ap.exists():
            aobj = read_json(ap)
            if aobj.get("overall_status") == "FAIL":
                any_audit_fail = True
            audit_summaries.append(
                {
                    "figure_id": aobj.get("figure_id"),
                    "overall_status": aobj.get("overall_status"),
                    "passed_layers": aobj.get("passed_layers"),
                    "total_layers": aobj.get("total_layers"),
                    "audit_report_path": str(ap.resolve()),
                }
            )

    stats_refs = []
    for sp in stats_paths:
        if sp.exists():
            stats_refs.append({"path": str(sp.resolve()), "sha256": sha256_file(sp)})

    # Populate standard Harbor provenance keys without clobbering richer agent-authored fields
    result.setdefault("status", "partial" if any_audit_fail else "completed")
    result["sources"] = sources
    result["change_records"] = change_records
    result.setdefault("uncertainty", [])
    if figure_summaries and "figures" not in result:
        result["figures"] = figure_summaries
    if audit_summaries:
        result.setdefault("quality_audit", audit_summaries)
    if stats_refs:
        result.setdefault("statistical_evidence_files", stats_refs)

    artifact_manifest = collect_artifact_manifest(output_path.parent)
    result.setdefault("output_artifacts_manifest", artifact_manifest)

    # Validate output_contract keys
    missing_keys = [k for k in required_keys if k not in result or result[k] is None]
    result["contract_validation"] = {
        "required_keys": required_keys,
        "missing_keys": missing_keys,
        "all_required_present": len(missing_keys) == 0,
        "verified_output_artifact_count": len(artifact_manifest),
    }

    write_json(output_path, result)

    print("=== RESULT.JSON PACKAGED ===")
    print(f"Output path      : {output_path.resolve()}")
    print(f"case_id          : {result.get('case_id')}")
    print(f"status           : {result.get('status')}")
    print(f"Required keys    : {len(required_keys)} (missing: {missing_keys})")
    print(f"Sources recorded : {len(sources)}")
    print(f"Change records   : {len(change_records)}")
    print(f"Figures          : {len(figure_summaries)} | Audits: {len(audit_summaries)}")
    print(f"Output artifacts : {len(artifact_manifest)} verified files on disk")

    if strict and missing_keys:
        raise SystemExit(f"[ERROR] Missing required output_contract field(s): {missing_keys}")
    if strict and any_audit_fail:
        raise SystemExit("[ERROR] One or more figure audits reported FAIL. Fix issues or remove --strict for honest partial delivery.")

    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Assemble and validate /app/output/result.json.")
    parser.add_argument("--case-json", type=Path, default=None, help="Path to /input/case.json")
    parser.add_argument("--draft", type=Path, required=True, help="Path to agent's result_draft.json")
    parser.add_argument("--changes", type=Path, nargs="*", default=[], help="change_records.json file(s)")
    parser.add_argument("--stats", type=Path, nargs="*", default=[], help="stats_summary.json file(s)")
    parser.add_argument("--provenance", type=Path, nargs="*", default=[], help="<fig>_provenance.json file(s)")
    parser.add_argument("--audit", type=Path, nargs="*", default=[], help="<fig>_audit_report.json file(s)")
    parser.add_argument("--output", type=Path, required=True, help="Final result.json path (e.g. /app/output/result.json)")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if required contract keys are missing or audit FAIL")
    args = parser.parse_args()

    package_result(
        case_json_path=args.case_json,
        draft_path=args.draft,
        output_path=args.output,
        changes_paths=args.changes,
        stats_paths=args.stats,
        provenance_paths=args.provenance,
        audit_paths=args.audit,
        strict=args.strict,
    )


if __name__ == "__main__":
    main()
