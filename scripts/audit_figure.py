#!/usr/bin/env python3
"""Step 4: Deterministic 6-layer scientific figure quality & fidelity auditor.

Audits a generated figure_provenance.json against raw/cleaned source data and
actual exported SVG, PDF, and PNG artifacts across 6 layers:
  1. Independent data-to-visual numeric fidelity
  2. Visual encoding & scientific integrity (zero-baseline, units, error-bar def, anti-patterns)
  3. Perceptual CVD (Protanopia/Deuteranopia/Tritanopia) & grayscale contrast
  4. SVG vector editability (<text> preservation) & typography / CJK font check
  5. Raster PNG (DPI >= 300, physical mm match, non-blank, edge-clipping) & PDF check
  6. Provenance hashes, standalone caption, reproducible code, optional deterministic rerun

Usage:
  python scripts/audit_figure.py \
    --provenance /app/output/figures/fig1_provenance.json \
    --out-dir /app/output/audit
"""

from __future__ import annotations

import argparse
import math
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from clean_and_analyze import (
    compute_correlation_matrix,
    compute_descriptive,
    run_bivariate_regression,
)
from common import (
    audit_palette_accessibility,
    is_missing,
    load_config,
    load_table,
    parse_numeric_token,
    read_json,
    sha256_file,
    write_json,
)

MM_PER_INCH = 25.4


def _close(a: Optional[float], b: Optional[float], rel: float = 1e-5, abs_tol: float = 1e-7) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_tol)


def audit_layer1_data_fidelity(
    prov: Dict[str, Any],
    source_override: Optional[Path] = None,
) -> Dict[str, Any]:
    src_meta = prov.get("source_meta", {})
    src_path = source_override or Path(src_meta["path"])
    tbl = load_table(src_path, table=src_meta.get("table"), sql=src_meta.get("sql"))
    rows = tbl.rows

    checks = []
    failures = []

    for p in prov.get("panels", []):
        ctype = p.get("chart_type")
        tag = p.get("panel_tag", str(p.get("panel_index", 0)))
        summaries = p.get("plotted_series_summaries", {})

        if ctype in {"box_violin_strip", "grouped_bar_with_points"}:
            x_col, y_col = p["x_col"], p["y_col"]
            buckets: Dict[str, List[float]] = {}
            for r in rows:
                g = r.get(x_col)
                yv, yst = parse_numeric_token(r.get(y_col))
                if not is_missing(g) and yst == "ok" and yv is not None:
                    buckets.setdefault(str(g).strip(), []).append(yv)

            expected_groups = sorted(buckets.keys())
            plotted_groups = sorted(summaries.keys())
            if expected_groups != plotted_groups:
                failures.append(f"Panel ({tag}): group mismatch expected={expected_groups} vs plotted={plotted_groups}")
            else:
                max_diff = 0.0
                for g in expected_groups:
                    arr = np.array(buckets[g], dtype=float)
                    recomp = compute_descriptive(arr, len(arr))
                    plotted = summaries[g]
                    for metric in ("n", "mean", "median", "sd", "ci95_low", "ci95_high"):
                        if metric in plotted and not _close(recomp.get(metric), plotted.get(metric)):
                            diff = abs(float(recomp[metric]) - float(plotted[metric]))
                            max_diff = max(max_diff, diff)
                            failures.append(
                                f"Panel ({tag}) group '{g}' metric '{metric}' mismatch: "
                                f"source={recomp[metric]} vs plotted={plotted[metric]}"
                            )
                checks.append({"panel": tag, "chart_type": ctype, "groups_verified": len(expected_groups), "max_discrepancy": max_diff})

        elif ctype == "scatter_regression":
            x_col, y_col = p["x_col"], p["y_col"]
            recomp = run_bivariate_regression(rows, x_col, y_col)
            plotted_reg = summaries.get("overall_regression", {})
            if recomp.get("status") == "ok" and plotted_reg.get("status") == "ok":
                ok_r = _close(recomp["pearson"]["r"], plotted_reg["pearson"]["r"])
                ok_rho = _close(recomp["spearman"]["rho"], plotted_reg["spearman"]["rho"])
                ok_r2 = _close(recomp["ols_linear"]["r2"], plotted_reg["ols_linear"]["r2"])
                ok_n = recomp["n"] == plotted_reg["n"]
                if not (ok_r and ok_rho and ok_r2 and ok_n):
                    failures.append(
                        f"Panel ({tag}): scatter regression mismatch vs source data "
                        f"(source r={recomp['pearson']['r']:.5f}, R2={recomp['ols_linear']['r2']:.5f}, n={recomp['n']})"
                    )
                checks.append({"panel": tag, "chart_type": ctype, "n_verified": recomp["n"], "regression_match": ok_r and ok_rho and ok_r2 and ok_n})

        elif ctype == "correlation_heatmap":
            cols = summaries.get("columns", [])
            method = summaries.get("method", "pearson")
            recomp = compute_correlation_matrix(rows, cols, method=method)
            max_err = 0.0
            for i in range(len(cols)):
                for j in range(len(cols)):
                    rv = recomp["r_matrix"][i][j]
                    pv = summaries["r_matrix"][i][j]
                    if rv is not None and pv is not None:
                        err = abs(float(rv) - float(pv))
                        max_err = max(max_err, err)
                        if err > 1e-5:
                            failures.append(f"Panel ({tag}) heatmap cell ({cols[i]}, {cols[j]}) mismatch: {rv} vs {pv}")
            checks.append({"panel": tag, "chart_type": ctype, "cells_verified": len(cols) * len(cols), "max_discrepancy": max_err})

        elif ctype == "stacked_composition":
            for g, part_map in summaries.items():
                total_pct = sum(float(v) for v in part_map.values())
                if abs(total_pct - 100.0) > 0.35:
                    failures.append(f"Panel ({tag}) stacked bar '{g}' sums to {total_pct:.2f}% instead of 100%")
            checks.append({"panel": tag, "chart_type": ctype, "bars_verified": len(summaries)})

        else:
            checks.append({"panel": tag, "chart_type": ctype, "n_plotted": p.get("n_plotted", 0), "note": "Summary structure present"})

    status = "FAIL" if failures else "PASS"
    return {
        "layer": "1_data_fidelity",
        "status": status,
        "source_path": str(src_path),
        "panel_checks": checks,
        "failures": failures,
    }


def audit_layer2_encoding_integrity(prov: Dict[str, Any]) -> Dict[str, Any]:
    pal_cfg = load_config("palettes.json")
    prohibited_cmaps = set(c.lower() for c in pal_cfg["prohibited_colormaps"])
    failures = []
    warnings = []

    for p in prov.get("panels", []):
        tag = p.get("panel_tag", str(p.get("panel_index", 0)))
        ctype = p.get("chart_type", "")

        # 1. Zero-baseline enforcement on bar / length-encoded charts
        if p.get("zero_baseline_required", False) or ctype in {"grouped_bar_with_points", "horizontal_ranking", "stacked_composition"}:
            lim = p.get("xlim") if ctype == "horizontal_ranking" else p.get("ylim")
            if not lim or not (float(lim[0]) <= 0.0 <= float(lim[1])) or not p.get("zero_baseline_enforced", False):
                failures.append(
                    f"Panel ({tag}) [{ctype}]: truncated baseline detected (axis lim={lim}); bar charts MUST include 0."
                )

        # 2. Prohibited rainbow/jet colormaps
        cmap_candidates = [str(p.get("palette_name", "")).lower()]
        if isinstance(p.get("colorbar"), dict):
            cmap_candidates.append(str(p["colorbar"].get("cmap", "")).lower())
        for cm in cmap_candidates:
            if cm in prohibited_cmaps:
                failures.append(f"Panel ({tag}): prohibited non-perceptual colormap '{cm}' detected.")

        # 3. Anti-pattern chart types
        if ctype in {"pie", "pie_chart", "3d_bar", "radar"}:
            failures.append(f"Panel ({tag}): anti-pattern chart_type '{ctype}' degrades quantitative scientific comparison.")

        # 4. Excessive ungrouped categorical colors
        colors = p.get("plotted_hex_colors", [])
        if len(colors) > 10:
            failures.append(f"Panel ({tag}): {len(colors)} categorical colors exceed readability limit (<= 10); use faceting or top-K aggregation.")

        # 5. Error bar definition disclosure
        err_def = str(p.get("error_bar_type", "")).strip()
        if ctype in {"grouped_bar_with_points", "line_trend_ci", "forest_effect"}:
            if not err_def or err_def.lower() in {"error", "unknown", "undefined"}:
                failures.append(f"Panel ({tag}): error bar / interval definition is missing or ambiguous ('{err_def}').")

        # 6. Significance bracket completeness
        sa = p.get("statistical_annotation") or {}
        if isinstance(sa, dict) and sa.get("plotted_brackets"):
            if not sa.get("omnibus") or not sa.get("multiple_testing_correction"):
                warnings.append(f"Panel ({tag}): significance brackets plotted without full omnibus/multiple-testing metadata.")

        # 7. Log scale zero/negative guard disclosure
        if p.get("x_scale") == "log" or p.get("y_scale") == "log":
            if p.get("n_excluded_non_positive_for_log", 0) > 0:
                warnings.append(
                    f"Panel ({tag}): log scale excluded {p['n_excluded_non_positive_for_log']} non-positive observation(s); verify caption disclosure."
                )

    status = "FAIL" if failures else ("WARN" if warnings else "PASS")
    return {
        "layer": "2_encoding_integrity",
        "status": status,
        "failures": failures,
        "warnings": warnings,
    }


def audit_layer3_accessibility(prov: Dict[str, Any]) -> Dict[str, Any]:
    panel_reports = []
    failures = []
    warnings = []

    for p in prov.get("panels", []):
        tag = p.get("panel_tag", str(p.get("panel_index", 0)))
        colors = p.get("plotted_hex_colors", [])
        has_red = bool(p.get("has_redundant_encoding", False))
        rep = audit_palette_accessibility(colors, has_redundant_encoding=has_red)
        rep["panel"] = tag
        panel_reports.append(rep)
        if rep["status"] == "FAIL":
            failures.extend([f"Panel ({tag}): {msg}" for msg in rep.get("issues", [])])
        elif rep["status"] == "WARN":
            warnings.extend([f"Panel ({tag}): {msg}" for msg in rep.get("issues", [])])

    status = "FAIL" if failures else ("WARN" if warnings else "PASS")
    return {
        "layer": "3_cvd_and_grayscale_accessibility",
        "status": status,
        "panel_reports": panel_reports,
        "failures": failures,
        "warnings": warnings,
    }


def audit_layer4_svg_and_typography(prov: Dict[str, Any]) -> Dict[str, Any]:
    failures = []
    warnings = []
    svg_info = prov.get("exported_files", {}).get("svg", {})
    svg_path = Path(svg_info.get("path", "")) if svg_info.get("path") else None

    text_element_count = 0
    sample_texts: List[str] = []
    if svg_path and svg_path.exists():
        try:
            tree = ET.parse(svg_path)
            root = tree.getroot()
            for elem in root.iter():
                local = elem.tag.split("}")[-1]
                if local == "text":
                    txt = "".join(elem.itertext()).strip()
                    if txt:
                        text_element_count += 1
                        if len(sample_texts) < 12:
                            sample_texts.append(txt)
            if text_element_count == 0:
                failures.append(
                    "SVG contains zero editable <text> elements (fonts may have been converted to <path> outlines; set svg.fonttype='none')."
                )
        except ET.ParseError as exc:
            failures.append(f"SVG XML parse failure: {exc}")
    else:
        failures.append(f"Exported SVG file missing: {svg_path}")

    # Typography floor check
    preset = prov.get("preset_details", {})
    min_allowed = float(preset.get("min_font_pt", 5.5))
    font_keys = [k for k in preset.keys() if k.startswith("font_") and k.endswith("_pt")]
    min_used = min([float(preset[k]) for k in font_keys]) if font_keys else 0.0
    if min_used < min_allowed:
        failures.append(f"Font size {min_used} pt falls below preset floor {min_allowed} pt.")

    # CJK font check
    fr = prov.get("font_report", {})
    if fr.get("require_cjk") and not fr.get("cjk_font_found"):
        warnings.append(fr.get("cjk_warning") or "CJK text detected without an installed CJK font.")

    status = "FAIL" if failures else ("WARN" if warnings else "PASS")
    return {
        "layer": "4_svg_editability_and_typography",
        "status": status,
        "svg_text_element_count": text_element_count,
        "svg_sample_texts": sample_texts,
        "min_font_pt_used": min_used,
        "min_font_pt_floor": min_allowed,
        "font_report": fr,
        "failures": failures,
        "warnings": warnings,
    }


def audit_layer5_raster_and_pdf(prov: Dict[str, Any]) -> Dict[str, Any]:
    failures = []
    warnings = []
    png_metrics: Dict[str, Any] = {}
    pdf_metrics: Dict[str, Any] = {}

    png_path = Path(prov.get("exported_files", {}).get("png", {}).get("path", ""))
    pdf_path = Path(prov.get("exported_files", {}).get("pdf", {}).get("path", ""))

    # PDF verification
    if pdf_path.exists():
        head = pdf_path.read_bytes()[:8]
        size = pdf_path.stat().st_size
        valid_pdf = head.startswith(b"%PDF-") and size > 1024
        pdf_metrics = {"exists": True, "size_bytes": size, "valid_header": valid_pdf}
        if not valid_pdf:
            failures.append(f"PDF artifact appears invalid or too small ({size} bytes).")
    else:
        pdf_metrics = {"exists": False}
        failures.append(f"Exported PDF missing: {pdf_path}")

    # PNG verification via PIL
    if png_path.exists():
        try:
            from PIL import Image

            with Image.open(png_path) as im:
                rgb = im.convert("RGB")
                w_px, h_px = rgb.size
                dpi_meta = im.info.get("dpi")
                dpi_x = float(dpi_meta[0]) if dpi_meta else (w_px / (prov["canvas_mm"]["width_mm"] / MM_PER_INCH))
                actual_w_mm = (w_px / dpi_x) * MM_PER_INCH if dpi_x > 0 else 0.0
                expected_w_mm = float(prov.get("canvas_mm", {}).get("width_mm", 0.0))

                arr = np.asarray(rgb, dtype=np.uint8)
                non_white = np.any(arr < 248, axis=2)
                ink_ratio = float(np.mean(non_white))

                # Edge clipping check on outer 2-pixel rim
                rim_mask = np.zeros_like(non_white)
                rim_mask[:2, :] = True
                rim_mask[-2:, :] = True
                rim_mask[:, :2] = True
                rim_mask[:, -2:] = True
                dark_pixels = np.all(arr < 120, axis=2)
                edge_dark_count = int(np.sum(dark_pixels & rim_mask))

                png_metrics = {
                    "exists": True,
                    "width_px": w_px,
                    "height_px": h_px,
                    "dpi_x": round(dpi_x, 1),
                    "physical_width_mm": round(actual_w_mm, 2),
                    "expected_width_mm": expected_w_mm,
                    "ink_ratio": round(ink_ratio, 4),
                    "edge_dark_pixels": edge_dark_count,
                }

                if dpi_x < 299.0:
                    failures.append(f"PNG resolution {dpi_x:.1f} DPI is below 300 DPI publication threshold.")
                if expected_w_mm > 0 and abs(actual_w_mm - expected_w_mm) > 3.0:
                    warnings.append(
                        f"PNG physical width {actual_w_mm:.1f} mm deviates from preset {expected_w_mm:.1f} mm."
                    )
                if ink_ratio < 0.01:
                    failures.append(f"PNG appears nearly blank (non-white ink ratio={ink_ratio:.4f}).")
                elif ink_ratio > 0.95:
                    warnings.append(f"PNG has unusually high ink density ({ink_ratio:.2%}); check background/overplotting.")
                if edge_dark_count > 15:
                    warnings.append(
                        f"Detected {edge_dark_count} dark pixel(s) on the outer 2px border; inspect for clipped labels."
                    )
        except ImportError:
            warnings.append("Pillow (PIL) not installed; skipped pixel-level PNG inspection.")
        except Exception as exc:
            failures.append(f"PNG inspection error: {exc}")
    else:
        png_metrics = {"exists": False}
        failures.append(f"Exported PNG missing: {png_path}")

    status = "FAIL" if failures else ("WARN" if warnings else "PASS")
    return {
        "layer": "5_raster_png_and_pdf_export",
        "status": status,
        "png_metrics": png_metrics,
        "pdf_metrics": pdf_metrics,
        "failures": failures,
        "warnings": warnings,
    }


def audit_layer6_reproducibility(prov: Dict[str, Any], verify_rerun: bool = False) -> Dict[str, Any]:
    failures = []
    warnings = []
    hash_checks = {}

    for fmt, info in prov.get("exported_files", {}).items():
        p = Path(info["path"])
        if not p.exists():
            failures.append(f"Missing exported {fmt} file: {p}")
            hash_checks[fmt] = "missing"
        else:
            actual = sha256_file(p)
            match = actual == info.get("sha256")
            hash_checks[fmt] = "match" if match else "mismatch"
            if not match:
                failures.append(f"SHA-256 mismatch for {fmt}: recorded={info.get('sha256')} actual={actual}")

    for key in ("reproducible_script", "frozen_spec_path", "caption_path"):
        p = Path(prov.get(key, ""))
        if not p.exists() or p.stat().st_size == 0:
            failures.append(f"Required reproducibility artifact missing or empty ({key}): {p}")

    rerun_info = {"executed": False}
    if verify_rerun and not failures:
        spec_path = Path(prov["frozen_spec_path"])
        engine_path = Path(__file__).resolve().parent / "chart_engine.py"
        with tempfile.TemporaryDirectory(prefix="rerun_verify_") as tmp:
            tmp_dir = Path(tmp)
            cmd = [sys.executable, str(engine_path), "--spec", str(spec_path), "--out-dir", str(tmp_dir)]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                failures.append(f"Deterministic rerun failed (exit {proc.returncode}): {proc.stderr[:400]}")
                rerun_info = {"executed": True, "ok": False}
            else:
                rerun_prov = read_json(tmp_dir / f"{prov['figure_id']}_provenance.json")
                orig_panels = [p.get("plotted_series_summaries") for p in prov.get("panels", [])]
                new_panels = [p.get("plotted_series_summaries") for p in rerun_prov.get("panels", [])]
                exact_data_match = orig_panels == new_panels
                rerun_info = {"executed": True, "ok": exact_data_match}
                if not exact_data_match:
                    failures.append("Deterministic rerun produced differing plotted_series_summaries.")

    status = "FAIL" if failures else ("WARN" if warnings else "PASS")
    return {
        "layer": "6_provenance_and_reproducibility",
        "status": status,
        "hash_checks": hash_checks,
        "rerun_verification": rerun_info,
        "failures": failures,
        "warnings": warnings,
    }


def render_checklist_md(report: Dict[str, Any]) -> str:
    lines = [
        f"# Scientific Figure Quality Audit Checklist (`{report['figure_id']}`)",
        "",
        f"- **Overall Audit Status**: **{report['overall_status']}**",
        f"- **Passed Layers**: {report['passed_layers']} / {report['total_layers']}",
        "",
        "| Layer | Status | Failures | Warnings |",
        "|---|---|---|---|",
    ]
    for lr in report["layers"]:
        f_cnt = len(lr.get("failures", []))
        w_cnt = len(lr.get("warnings", []))
        lines.append(f"| `{lr['layer']}` | **{lr['status']}** | {f_cnt} | {w_cnt} |")

    all_fails = [f"[{lr['layer']}] {m}" for lr in report["layers"] for m in lr.get("failures", [])]
    all_warns = [f"[{lr['layer']}] {m}" for lr in report["layers"] for m in lr.get("warnings", [])]
    if all_fails:
        lines.append("\n## Blocking Failures (Must Fix Before Delivery)")
        for m in all_fails:
            lines.append(f"- {m}")
    if all_warns:
        lines.append("\n## Warnings (Review / Disclose in Caption)")
        for m in all_warns:
            lines.append(f"- {m}")
    if not all_fails and not all_warns:
        lines.append("\nAll 6 deterministic verification layers passed with zero blocking defects and zero warnings.")
    lines.append("")
    return "\n".join(lines)


def audit_figure(
    prov_path: Path,
    out_dir: Path,
    source_override: Optional[Path] = None,
    verify_rerun: bool = False,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    prov = read_json(prov_path)
    fig_id = prov.get("figure_id", prov_path.stem)

    layers = [
        audit_layer1_data_fidelity(prov, source_override=source_override),
        audit_layer2_encoding_integrity(prov),
        audit_layer3_accessibility(prov),
        audit_layer4_svg_and_typography(prov),
        audit_layer5_raster_and_pdf(prov),
        audit_layer6_reproducibility(prov, verify_rerun=verify_rerun),
    ]

    statuses = [lr["status"] for lr in layers]
    if "FAIL" in statuses:
        overall = "FAIL"
    elif "WARN" in statuses:
        overall = "WARN"
    else:
        overall = "PASS"

    report = {
        "schema_version": "1.0.0",
        "figure_id": fig_id,
        "provenance_path": str(prov_path.resolve()),
        "overall_status": overall,
        "passed_layers": sum(1 for s in statuses if s == "PASS"),
        "total_layers": len(layers),
        "layers": layers,
    }

    json_out = out_dir / f"{fig_id}_audit_report.json"
    md_out = out_dir / f"{fig_id}_quality_checklist.md"
    write_json(json_out, report)
    md_out.write_text(render_checklist_md(report), encoding="utf-8")

    print(f"=== FIGURE AUDIT: {fig_id} -> {overall} ({report['passed_layers']}/{report['total_layers']} PASS) ===")
    for lr in layers:
        print(f"  - {lr['layer']:36s}: {lr['status']} (failures={len(lr.get('failures', []))}, warnings={len(lr.get('warnings', []))})")
        for m in lr.get("failures", []):
            print(f"      [FAIL] {m}")
    print(f"Wrote: {json_out}")
    print(f"Wrote: {md_out}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 6-layer deterministic audit on a generated scientific figure.")
    parser.add_argument("--provenance", type=Path, required=True, help="Path to <figure_id>_provenance.json")
    parser.add_argument("--source-data", type=Path, default=None, help="Optional override path to source data file")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for audit_report.json & checklist")
    parser.add_argument("--verify-rerun", action="store_true", help="Re-run chart_engine.py into temp dir to verify determinism")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 if overall_status == FAIL")
    args = parser.parse_args()

    report = audit_figure(args.provenance, args.out_dir, source_override=args.source_data, verify_rerun=args.verify_rerun)
    if args.strict and report["overall_status"] == "FAIL":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
