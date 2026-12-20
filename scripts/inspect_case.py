#!/usr/bin/env python3
"""Step 1: Inspect case inputs, schemas, SQLite databases, and tabular data.

Reads /input/case.json, task.md, data dictionaries, CSV/TSV/JSON/JSONL files,
and SQLite databases to produce:
  - case_summary.json
  - data_profile.json
  - chart_recommendations.json

Usage:
  python scripts/inspect_case.py --input-dir /input --out-dir /app/work/inspect
  python scripts/inspect_case.py --data my_data.csv --out-dir ./inspect_out
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy import stats as scipy_stats

from common import (
    TableData,
    contains_cjk,
    is_missing,
    list_sqlite_tables,
    load_config,
    load_table,
    parse_numeric_token,
    read_json,
    sha256_file,
    try_parse_datetime,
    write_json,
)

TABULAR_EXTS = {".csv", ".tsv", ".jsonl"}
SQLITE_EXTS = {".db", ".sqlite", ".sqlite3"}
TEXT_EXTS = {".md", ".txt", ".yaml", ".yml"}


def profile_table(tbl: TableData, dataset_id: str) -> Dict[str, Any]:
    """Compute a deterministic scientific data profile for a TableData."""
    n_rows = len(tbl.rows)
    n_cols = len(tbl.columns)

    # Exact duplicate row detection
    row_signatures: Dict[Tuple[Any, ...], List[int]] = {}
    for idx, r in enumerate(tbl.rows):
        sig = tuple("" if r.get(c) is None else str(r.get(c)).strip() for c in tbl.columns)
        row_signatures.setdefault(sig, []).append(idx)
    dup_groups = [idxs for idxs in row_signatures.values() if len(idxs) > 1]
    exact_dup_extra_rows = sum(len(idxs) - 1 for idxs in dup_groups)
    dup_sample_indices = [idx for idxs in dup_groups for idx in idxs[1:]][:20]

    has_cjk = any(contains_cjk(c) for c in tbl.columns)
    col_profiles: List[Dict[str, Any]] = []

    for col in tbl.columns:
        raw_vals = [r.get(col) for r in tbl.rows]
        missing_count = 0
        missing_tokens: Counter[str] = Counter()
        numeric_vals: List[float] = []
        mixed_samples: List[str] = []
        non_numeric_vals: List[str] = []
        datetime_count = 0

        for v in raw_vals:
            num, st = parse_numeric_token(v)
            if st == "missing":
                missing_count += 1
                tok = "<NULL>" if v is None else repr(str(v).strip())
                missing_tokens[tok] += 1
            elif st == "ok" and num is not None:
                numeric_vals.append(num)
            elif st == "mixed":
                s = str(v).strip()
                if len(mixed_samples) < 8:
                    mixed_samples.append(s)
                non_numeric_vals.append(s)
                if contains_cjk(s):
                    has_cjk = True
            else:
                s = str(v).strip()
                non_numeric_vals.append(s)
                if contains_cjk(s):
                    has_cjk = True
                if try_parse_datetime(s) is not None:
                    datetime_count += 1

        non_null = n_rows - missing_count
        unique_non_null = len(
            {
                str(v).strip()
                for v in raw_vals
                if not is_missing(v)
            }
        )

        # Infer semantic column type
        if non_null == 0:
            sem_type = "all_missing"
        elif datetime_count >= max(3, int(0.8 * non_null)):
            sem_type = "datetime"
        elif len(numeric_vals) == non_null:
            is_all_int = all(abs(x - round(x)) < 1e-9 for x in numeric_vals)
            if unique_non_null == 2:
                sem_type = "boolean_or_binary"
            elif is_all_int and unique_non_null == n_rows and n_rows >= 10 and (
                "id" in col.lower() or col.lower().endswith("_no") or col.lower() == "index"
            ):
                sem_type = "id_like"
            elif is_all_int and unique_non_null <= min(10, max(3, n_rows // 10)):
                sem_type = "discrete_numeric_or_group"
            else:
                sem_type = "continuous"
        elif len(numeric_vals) > 0 and (len(mixed_samples) > 0 or len(non_numeric_vals) > 0):
            sem_type = "mixed_dirty_numeric"
        else:
            if unique_non_null == 2:
                sem_type = "boolean_or_binary"
            elif unique_non_null == n_rows and n_rows >= 15:
                sem_type = "id_or_high_card_text"
            elif unique_non_null <= 8:
                sem_type = "categorical_low_card"
            else:
                sem_type = "categorical_high_card"

        cprof: Dict[str, Any] = {
            "name": col,
            "semantic_type": sem_type,
            "non_null_count": non_null,
            "missing_count": missing_count,
            "missing_rate": round(missing_count / n_rows, 4) if n_rows > 0 else 0.0,
            "missing_tokens_seen": dict(missing_tokens.most_common(5)),
            "unique_count": unique_non_null,
        }

        if numeric_vals:
            arr = np.array(numeric_vals, dtype=float)
            q25, med, q75 = np.percentile(arr, [25, 50, 75])
            iqr = float(q75 - q25)
            iqr_low, iqr_high = float(q25 - 1.5 * iqr), float(q75 + 1.5 * iqr)
            iqr_outliers = int(np.sum((arr < iqr_low) | (arr > iqr_high))) if iqr > 0 else 0

            mad = float(np.median(np.abs(arr - med)))
            if mad > 0:
                mod_z = 0.6745 * (arr - med) / mad
                mad_outliers = int(np.sum(np.abs(mod_z) > 3.5))
            else:
                mad_outliers = 0

            skew = float(scipy_stats.skew(arr, bias=False)) if len(arr) >= 3 and float(np.std(arr)) > 0 else 0.0
            cprof["numeric_summary"] = {
                "n_valid_numeric": len(numeric_vals),
                "min": float(np.min(arr)),
                "q25": float(q25),
                "median": float(med),
                "mean": float(np.mean(arr)),
                "std": float(np.std(arr, ddof=1)) if len(arr) >= 2 else 0.0,
                "q75": float(q75),
                "iqr": iqr,
                "max": float(np.max(arr)),
                "skewness": round(skew, 4),
                "has_zeros": bool(np.any(arr == 0)),
                "has_negatives": bool(np.any(arr < 0)),
                "iqr_outlier_count": iqr_outliers,
                "mad_outlier_count": mad_outliers,
                "log_scale_candidate": bool(
                    not np.any(arr <= 0)
                    and abs(skew) > 1.5
                    and (float(np.max(arr)) / max(float(np.min(arr)), 1e-12) > 20.0)
                ),
            }

        if non_numeric_vals or sem_type in {
            "categorical_low_card",
            "categorical_high_card",
            "boolean_or_binary",
            "discrete_numeric_or_group",
        }:
            counts = Counter(str(v).strip() for v in raw_vals if not is_missing(v))
            cprof["top_categories"] = [
                {"value": k, "count": cnt} for k, cnt in counts.most_common(12)
            ]

        if mixed_samples:
            cprof["mixed_tokens_sample"] = mixed_samples

        col_profiles.append(cprof)

    # Wide vs long table heuristic
    continuous_cols = [c["name"] for c in col_profiles if c["semantic_type"] == "continuous"]
    group_cols = [
        c["name"]
        for c in col_profiles
        if c["semantic_type"] in {"categorical_low_card", "boolean_or_binary", "discrete_numeric_or_group"}
    ]
    datetime_cols = [c["name"] for c in col_profiles if c["semantic_type"] == "datetime"]
    high_card_cols = [c["name"] for c in col_profiles if c["semantic_type"] == "categorical_high_card"]
    dirty_cols = [c["name"] for c in col_profiles if c["semantic_type"] == "mixed_dirty_numeric"]

    table_shape_hint = "wide_multivariate" if len(continuous_cols) >= 4 else "tidy_or_compact"

    anomalies = []
    if exact_dup_extra_rows > 0:
        anomalies.append(f"Found {exact_dup_extra_rows} exact duplicate row(s) across {len(dup_groups)} duplicate group(s).")
    for cp in col_profiles:
        if cp["missing_count"] > 0:
            anomalies.append(
                f"Column '{cp['name']}' has {cp['missing_count']} missing value(s) ({cp['missing_rate']*100:.1f}%)."
            )
        if cp["semantic_type"] == "mixed_dirty_numeric":
            anomalies.append(
                f"Column '{cp['name']}' has mixed numeric/string tokens: {cp.get('mixed_tokens_sample', [])[:4]}."
            )
        ns = cp.get("numeric_summary")
        if ns and ns["iqr_outlier_count"] > 0:
            anomalies.append(
                f"Column '{cp['name']}' has {ns['iqr_outlier_count']} IQR outlier(s) and {ns['mad_outlier_count']} MAD outlier(s)."
            )

    return {
        "dataset_id": dataset_id,
        "source_meta": tbl.source_meta,
        "row_count": n_rows,
        "col_count": n_cols,
        "exact_duplicate_extra_rows": exact_dup_extra_rows,
        "duplicate_group_count": len(dup_groups),
        "duplicate_sample_row_indices": dup_sample_indices,
        "contains_cjk": has_cjk,
        "table_shape_hint": table_shape_hint,
        "column_roles": {
            "continuous": continuous_cols,
            "grouping_candidates": group_cols,
            "datetime": datetime_cols,
            "high_cardinality_categorical": high_card_cols,
            "mixed_dirty_numeric": dirty_cols,
        },
        "anomalies": anomalies,
        "columns": col_profiles,
    }


def recommend_charts(profiles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Generate rule-based chart recommendations and anti-pattern rejections per dataset."""
    rules_cfg = load_config("chart_rules.json")
    rule_by_goal = {r["goal"]: r for r in rules_cfg["rules"]}
    output: Dict[str, Any] = {"datasets": []}

    for prof in profiles:
        roles = prof["column_roles"]
        cont = roles["continuous"]
        grp = roles["grouping_candidates"]
        dts = roles["datetime"]
        hi = roles["high_cardinality_categorical"]
        n_rows = prof["row_count"]

        recs = []
        risk_flags = []

        if n_rows < 10:
            risk_flags.append(
                f"Small total sample size (n={n_rows}): always display individual raw observations rather than summary bars alone."
            )
        if n_rows > 2000:
            risk_flags.append(
                f"Large dataset (n={n_rows}): use low alpha / rasterized scatter layers or density contours to prevent overplotting and huge SVG files."
            )
        if prof["contains_cjk"]:
            risk_flags.append("CJK characters detected: ensure CJK font discovery is verified before export.")
        if roles["mixed_dirty_numeric"]:
            risk_flags.append(
                f"Mixed numeric/string columns detected ({roles['mixed_dirty_numeric']}): clean with explicit rule records before plotting."
            )

        # 1. Group comparison
        if grp and cont:
            r = rule_by_goal["group_comparison"]
            recs.append(
                {
                    "goal": r["goal"],
                    "recommended_chart": r["recommended"],
                    "alternatives": r["alternatives"],
                    "suggested_mapping": {"x_group": grp[0], "y_outcomes": cont[:4]},
                    "encoding_guidance": r["encoding_guidance"],
                    "rejected_alternatives": r["rejected"],
                }
            )

        # 2. Time trend
        if dts and cont:
            r = rule_by_goal["time_trend"]
            recs.append(
                {
                    "goal": r["goal"],
                    "recommended_chart": r["recommended"],
                    "alternatives": r["alternatives"],
                    "suggested_mapping": {"x_time": dts[0], "y_outcomes": cont[:3], "hue": grp[0] if grp else None},
                    "encoding_guidance": r["encoding_guidance"],
                    "rejected_alternatives": r["rejected"],
                }
            )

        # 3. Correlation & regression
        if len(cont) >= 2:
            r = rule_by_goal["correlation_regression"]
            recs.append(
                {
                    "goal": r["goal"],
                    "recommended_chart": r["recommended"],
                    "alternatives": r["alternatives"],
                    "suggested_mapping": {
                        "x_candidates": cont[:-1][:4],
                        "y_target_candidate": cont[-1],
                        "hue": grp[0] if grp else None,
                    },
                    "encoding_guidance": r["encoding_guidance"],
                    "rejected_alternatives": r["rejected"],
                }
            )

        # 4. Multivariate correlation & PCA
        if len(cont) >= 3:
            r_corr = rule_by_goal["multivariate_correlation"]
            recs.append(
                {
                    "goal": r_corr["goal"],
                    "recommended_chart": r_corr["recommended"],
                    "alternatives": r_corr["alternatives"],
                    "suggested_mapping": {"columns": cont[:12]},
                    "encoding_guidance": r_corr["encoding_guidance"],
                    "rejected_alternatives": r_corr["rejected"],
                }
            )
            if grp:
                r_pca = rule_by_goal["multivariate_separation"]
                recs.append(
                    {
                        "goal": r_pca["goal"],
                        "recommended_chart": r_pca["recommended"],
                        "alternatives": r_pca["alternatives"],
                        "suggested_mapping": {"features": cont, "hue": grp[0]},
                        "encoding_guidance": r_pca["encoding_guidance"],
                        "rejected_alternatives": r_pca["rejected"],
                    }
                )

        # 5. Distribution
        if cont:
            r_dist = rule_by_goal["distribution"]
            log_cols = [
                c["name"]
                for c in prof["columns"]
                if c.get("numeric_summary", {}).get("log_scale_candidate")
            ]
            if log_cols:
                risk_flags.append(
                    f"Strongly skewed positive columns ({log_cols}): evaluate log10 scale or non-parametric summaries."
                )
            recs.append(
                {
                    "goal": r_dist["goal"],
                    "recommended_chart": r_dist["recommended"],
                    "alternatives": r_dist["alternatives"],
                    "suggested_mapping": {"columns": cont[:4], "log_candidates": log_cols},
                    "encoding_guidance": r_dist["encoding_guidance"],
                    "rejected_alternatives": r_dist["rejected"],
                }
            )

        # 6. High cardinality ranking
        if hi and cont:
            r_hi = rule_by_goal["ranking_comparison"]
            recs.append(
                {
                    "goal": r_hi["goal"],
                    "recommended_chart": r_hi["recommended"],
                    "alternatives": r_hi["alternatives"],
                    "suggested_mapping": {"category": hi[0], "value": cont[0]},
                    "encoding_guidance": r_hi["encoding_guidance"],
                    "rejected_alternatives": r_hi["rejected"],
                }
            )

        output["datasets"].append(
            {
                "dataset_id": prof["dataset_id"],
                "risk_flags": risk_flags,
                "recommendations": recs,
            }
        )
    return output


def extract_output_contract_keys(case_obj: Any) -> Dict[str, Any]:
    """Extract case_id and output_contract requirements from case.json."""
    if not isinstance(case_obj, dict):
        return {"case_id": None, "output_contract_raw": None, "required_keys": []}
    case_id = case_obj.get("case_id") or case_obj.get("id")
    contract = case_obj.get("output_contract")
    req_keys: List[str] = []
    if isinstance(contract, dict):
        if "required" in contract and isinstance(contract["required"], list):
            req_keys = [str(k) for k in contract["required"]]
        elif "fields" in contract and isinstance(contract["fields"], dict):
            req_keys = [str(k) for k in contract["fields"].keys()]
        elif "fields" in contract and isinstance(contract["fields"], list):
            req_keys = [str(k) for k in contract["fields"]]
        elif "properties" in contract and isinstance(contract["properties"], dict):
            req_keys = [str(k) for k in contract["properties"].keys()]
        else:
            req_keys = [str(k) for k in contract.keys()]
    elif isinstance(contract, list):
        req_keys = [str(k) for k in contract]
    return {
        "case_id": case_id,
        "output_contract_raw": contract,
        "required_keys": req_keys,
    }


def inspect_directory(input_dir: Path, out_dir: Path) -> None:
    files = sorted([p for p in input_dir.rglob("*") if p.is_file()])
    file_inventory = []
    case_json_obj: Optional[Dict[str, Any]] = None
    text_docs: List[Dict[str, Any]] = []
    sqlite_schemas: List[Dict[str, Any]] = []
    profiles: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    for fpath in files:
        rel = str(fpath.relative_to(input_dir))
        ext = fpath.suffix.lower()
        info = {
            "relative_path": rel,
            "absolute_path": str(fpath.resolve()),
            "ext": ext,
            "size_bytes": fpath.stat().st_size,
            "sha256": sha256_file(fpath),
        }
        file_inventory.append(info)

        try:
            if fpath.name.lower() == "case.json":
                case_json_obj = read_json(fpath)
            elif ext in TEXT_EXTS:
                preview = fpath.read_text(encoding="utf-8", errors="replace")
                text_docs.append(
                    {
                        "relative_path": rel,
                        "char_count": len(preview),
                        "preview_first_1200_chars": preview[:1200],
                    }
                )
            elif ext in SQLITE_EXTS:
                tables = list_sqlite_tables(fpath)
                sqlite_schemas.append(
                    {
                        "relative_path": rel,
                        "absolute_path": str(fpath.resolve()),
                        "sha256": info["sha256"],
                        "tables": tables,
                    }
                )
                for tinfo in tables:
                    tname = tinfo["name"]
                    tbl = load_table(fpath, table=tname)
                    profiles.append(profile_table(tbl, dataset_id=f"{rel}::{tname}"))
            elif ext in TABULAR_EXTS:
                tbl = load_table(fpath)
                profiles.append(profile_table(tbl, dataset_id=rel))
            elif ext == ".json":
                obj = read_json(fpath)
                # Treat list-of-dicts JSON as tabular data, otherwise metadata/dictionary doc
                if isinstance(obj, list) and obj and isinstance(obj[0], dict):
                    tbl = load_table(fpath)
                    profiles.append(profile_table(tbl, dataset_id=rel))
                else:
                    text_docs.append(
                        {
                            "relative_path": rel,
                            "json_keys": list(obj.keys()) if isinstance(obj, dict) else [],
                            "preview_first_1200_chars": json.dumps(obj, ensure_ascii=False)[:1200],
                        }
                    )
        except Exception as exc:
            errors.append({"file": rel, "error": f"{type(exc).__name__}: {exc}"})

    contract_info = extract_output_contract_keys(case_json_obj)
    case_summary = {
        "input_dir": str(input_dir.resolve()),
        "file_count": len(file_inventory),
        "files": file_inventory,
        "case_id": contract_info["case_id"],
        "output_contract_required_keys": contract_info["required_keys"],
        "output_contract_raw": contract_info["output_contract_raw"],
        "case_json_top_keys": list(case_json_obj.keys()) if isinstance(case_json_obj, dict) else [],
        "text_and_dictionary_docs": text_docs,
        "sqlite_databases": sqlite_schemas,
        "inspection_errors": errors,
    }

    recs = recommend_charts(profiles)

    write_json(out_dir / "case_summary.json", case_summary)
    write_json(out_dir / "data_profile.json", {"dataset_count": len(profiles), "datasets": profiles})
    write_json(out_dir / "chart_recommendations.json", recs)

    # Concise stdout briefing for the Agent
    print("=== CASE & DATA INSPECTION BRIEFING ===")
    print(f"Input dir       : {input_dir.resolve()} ({len(file_inventory)} files)")
    print(f"case_id         : {contract_info['case_id']}")
    print(f"output_contract : {contract_info['required_keys']}")
    if sqlite_schemas:
        for db in sqlite_schemas:
            tnames = [f"{t['name']}({t['row_count']} rows)" for t in db["tables"]]
            print(f"SQLite DB       : {db['relative_path']} -> tables: {', '.join(tnames)}")
    for prof in profiles:
        print(
            f"\n[Dataset] {prof['dataset_id']} | rows={prof['row_count']} cols={prof['col_count']} "
            f"dups={prof['exact_duplicate_extra_rows']} cjk={prof['contains_cjk']}"
        )
        print(f"  Continuous : {prof['column_roles']['continuous']}")
        print(f"  Grouping   : {prof['column_roles']['grouping_candidates']}")
        if prof["column_roles"]["datetime"]:
            print(f"  DateTime   : {prof['column_roles']['datetime']}")
        if prof["anomalies"]:
            print(f"  Anomalies  : {len(prof['anomalies'])} flagged (top 3):")
            for a in prof["anomalies"][:3]:
                print(f"    - {a}")
    if errors:
        print(f"\n[Inspection Errors] {len(errors)}:")
        for e in errors:
            print(f"  - {e['file']}: {e['error']}")
    print(f"\nWrote: {out_dir / 'case_summary.json'}")
    print(f"Wrote: {out_dir / 'data_profile.json'}")
    print(f"Wrote: {out_dir / 'chart_recommendations.json'}")


def inspect_single_data(data_path: Path, table: Optional[str], sql: Optional[str], out_dir: Path) -> None:
    tbl = load_table(data_path, table=table, sql=sql)
    ds_id = f"{data_path.name}::{table}" if table else data_path.name
    prof = profile_table(tbl, dataset_id=ds_id)
    recs = recommend_charts([prof])
    write_json(out_dir / "data_profile.json", {"dataset_count": 1, "datasets": [prof]})
    write_json(out_dir / "chart_recommendations.json", recs)
    print(f"[Dataset] {ds_id} | rows={prof['row_count']} cols={prof['col_count']} dups={prof['exact_duplicate_extra_rows']}")
    print(f"  Continuous: {prof['column_roles']['continuous']}")
    print(f"  Grouping  : {prof['column_roles']['grouping_candidates']}")
    print(f"  Anomalies : {len(prof['anomalies'])}")
    print(f"Wrote: {out_dir / 'data_profile.json'}")
    print(f"Wrote: {out_dir / 'chart_recommendations.json'}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect case inputs, SQLite schemas, and data profiles.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--input-dir", type=Path, help="Case input directory (e.g. /input)")
    group.add_argument("--data", type=Path, help="Single CSV/TSV/JSON/SQLite data file")
    parser.add_argument("--table", type=str, default=None, help="SQLite table name (with --data)")
    parser.add_argument("--sql", type=str, default=None, help="SQLite SQL query (with --data)")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for JSON inspection files")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    if args.input_dir is not None:
        inspect_directory(args.input_dir, args.out_dir)
    else:
        inspect_single_data(args.data, args.table, args.sql, args.out_dir)


if __name__ == "__main__":
    main()
