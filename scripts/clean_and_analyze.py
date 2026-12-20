#!/usr/bin/env python3
"""Step 2: Deterministic data cleaning (with full change records) and
assumption-gated scientific statistical analysis.

Supports CSV/TSV/JSON/JSONL and SQLite (table or custom SQL query).
Never silently drops missing values, duplicates, or outliers without recording
exact counts, row indices, and rules in change_records.json.

Usage:
  python scripts/clean_and_analyze.py \
    --input /input/data.sqlite --table measurements \
    --auto-stats --out-dir /app/work/analysis
"""

from __future__ import annotations

import argparse
import ast
import math
import operator
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import stats as scipy_stats

from common import (
    TableData,
    bh_fdr,
    extract_mixed_numeric,
    format_p_value,
    holm_bonferroni,
    is_missing,
    load_table,
    p_to_stars,
    parse_numeric_token,
    read_json,
    save_csv,
    sha256_file,
    write_json,
)

# Safe arithmetic AST evaluator for derived columns
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_SAFE_FUNCS = {
    "log": math.log,
    "log10": math.log10,
    "log1p": math.log1p,
    "sqrt": math.sqrt,
    "abs": abs,
    "exp": math.exp,
}


def safe_eval_expr(expr: str, env: Dict[str, float]) -> Optional[float]:
    """Evaluate a simple numeric expression over row variables without eval()."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise KeyError(node.id)
            return float(env[node.id])
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Div) and abs(right) < 1e-15:
                raise ZeroDivisionError()
            return float(_BIN_OPS[type(node.op)](left, right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return float(_UNARY_OPS[type(node.op)](_eval(node.operand)))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
            args = [_eval(a) for a in node.args]
            return float(_SAFE_FUNCS[node.func.id](*args))
        raise ValueError(f"Unsupported expression construct: {type(node).__name__}")

    try:
        res = _eval(tree)
        return res if math.isfinite(res) else None
    except Exception:
        return None


def compute_descriptive(arr: np.ndarray, total_n: int) -> Dict[str, Any]:
    n = int(len(arr))
    missing = int(total_n - n)
    if n == 0:
        return {"n": 0, "missing": missing, "status": "all_missing"}
    q25, med, q75 = np.percentile(arr, [25, 50, 75])
    iqr = float(q75 - q25)
    mean = float(np.mean(arr))
    sd = float(np.std(arr, ddof=1)) if n >= 2 else 0.0
    sem = sd / math.sqrt(n) if n >= 2 else 0.0
    if n >= 2 and sd > 0:
        t_crit = float(scipy_stats.t.ppf(0.975, df=n - 1))
        ci_half = t_crit * sem
    else:
        ci_half = 0.0
    iqr_low, iqr_high = float(q25 - 1.5 * iqr), float(q75 + 1.5 * iqr)
    iqr_out = int(np.sum((arr < iqr_low) | (arr > iqr_high))) if iqr > 0 else 0
    mad = float(np.median(np.abs(arr - med)))
    mad_out = int(np.sum(np.abs(0.6745 * (arr - med) / mad) > 3.5)) if mad > 0 else 0
    skew = float(scipy_stats.skew(arr, bias=False)) if n >= 3 and sd > 0 else 0.0
    return {
        "n": n,
        "missing": missing,
        "mean": mean,
        "sd": sd,
        "sem": sem,
        "ci95_low": mean - ci_half,
        "ci95_high": mean + ci_half,
        "ci95_half": ci_half,
        "median": float(med),
        "q25": float(q25),
        "q75": float(q75),
        "iqr": iqr,
        "min": float(np.min(arr)),
        "max": float(np.max(arr)),
        "skewness": round(skew, 4),
        "iqr_outlier_count": iqr_out,
        "mad_outlier_count": mad_out,
    }


def apply_cleaning_rules(
    tbl: TableData,
    rules: Dict[str, Any],
) -> Tuple[List[str], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Apply explicit cleaning rules and return (columns, cleaned_rows, change_records)."""
    columns = list(tbl.columns)
    rows = [dict(r) for r in tbl.rows]
    changes: List[Dict[str, Any]] = []

    # 1. Strip whitespace & standardize missing tokens
    if rules.get("strip_whitespace", True) or rules.get("standardize_missing_tokens", True):
        strip_ws = rules.get("strip_whitespace", True)
        std_miss = rules.get("standardize_missing_tokens", True)
        n_trimmed = 0
        n_std_missing = 0
        for r in rows:
            for c in columns:
                v = r.get(c)
                if isinstance(v, str):
                    s = v.strip() if strip_ws else v
                    if s != v:
                        n_trimmed += 1
                    if std_miss and is_missing(s):
                        if s != "":
                            n_std_missing += 1
                        r[c] = None
                    else:
                        r[c] = s
                elif is_missing(v):
                    r[c] = None
        changes.append(
            {
                "rule": "standardize_whitespace_and_missing",
                "cells_trimmed": n_trimmed,
                "non_empty_missing_tokens_standardized_to_null": n_std_missing,
                "row_count_before": len(rows),
                "row_count_after": len(rows),
                "note": "Raw missing tokens normalized to NULL without deleting rows.",
            }
        )

    # 2. Rename columns (optional)
    rename_map = rules.get("rename_columns", {})
    if rename_map:
        actual_renames = {k: v for k, v in rename_map.items() if k in columns and k != v}
        if actual_renames:
            columns = [actual_renames.get(c, c) for c in columns]
            for r in rows:
                for old, new in actual_renames.items():
                    r[new] = r.pop(old, None)
            changes.append(
                {
                    "rule": "rename_columns",
                    "mapping": actual_renames,
                    "row_count_before": len(rows),
                    "row_count_after": len(rows),
                }
            )

    # 3. Extract mixed numeric strings with units (explicit columns only)
    for col in rules.get("extract_mixed_units", []):
        if col not in columns:
            continue
        converted = 0
        units_seen = set()
        for r in rows:
            val, st = parse_numeric_token(r.get(col))
            if st == "mixed":
                num, unit = extract_mixed_numeric(r.get(col))
                if num is not None:
                    r[col] = num
                    converted += 1
                    if unit:
                        units_seen.add(unit)
        changes.append(
            {
                "rule": "extract_mixed_units",
                "column": col,
                "cells_converted": converted,
                "unit_suffixes_stripped": sorted(units_seen),
                "note": "Numeric prefix extracted from mixed unit strings; record stripped units in axis labels.",
            }
        )

    # 4. Exact duplicate detection (and optional removal ONLY if explicitly requested)
    seen_sigs = set()
    dup_indices = []
    kept_rows = []
    for idx, r in enumerate(rows):
        sig = tuple("" if r.get(c) is None else str(r.get(c)) for c in columns)
        if sig in seen_sigs:
            dup_indices.append(idx)
            if not rules.get("drop_exact_duplicates", False):
                kept_rows.append(r)
        else:
            seen_sigs.add(sig)
            kept_rows.append(r)

    if dup_indices:
        if rules.get("drop_exact_duplicates", False):
            before = len(rows)
            rows = kept_rows
            changes.append(
                {
                    "rule": "drop_exact_duplicates",
                    "action": "dropped",
                    "duplicates_removed": len(dup_indices),
                    "sample_removed_row_indices": dup_indices[:25],
                    "row_count_before": before,
                    "row_count_after": len(rows),
                }
            )
        else:
            changes.append(
                {
                    "rule": "exact_duplicate_audit",
                    "action": "retained_with_disclosure",
                    "exact_duplicate_rows_detected": len(dup_indices),
                    "sample_duplicate_row_indices": dup_indices[:25],
                    "row_count_before": len(rows),
                    "row_count_after": len(rows),
                    "note": "Exact duplicates retained by default; set drop_exact_duplicates=true only if scientifically justified.",
                }
            )

    # 5. Row filters (optional)
    for flt in rules.get("filter_rows", []):
        col = flt.get("column")
        op = flt.get("op")
        target = flt.get("value")
        if col not in columns:
            continue
        before = len(rows)
        new_rows = []
        for r in rows:
            raw_v = r.get(col)
            num_v, st = parse_numeric_token(raw_v)
            keep = False
            if op == "in" and isinstance(target, list):
                keep = raw_v in target or str(raw_v) in [str(x) for x in target]
            elif op == "==":
                keep = (num_v == float(target)) if (st == "ok" and isinstance(target, (int, float))) else (str(raw_v) == str(target))
            elif op == "!=":
                keep = (num_v != float(target)) if (st == "ok" and isinstance(target, (int, float))) else (str(raw_v) != str(target))
            elif st == "ok" and num_v is not None and isinstance(target, (int, float)):
                if op == ">":
                    keep = num_v > float(target)
                elif op == ">=":
                    keep = num_v >= float(target)
                elif op == "<":
                    keep = num_v < float(target)
                elif op == "<=":
                    keep = num_v <= float(target)
            if keep:
                new_rows.append(r)
        rows = new_rows
        changes.append(
            {
                "rule": "filter_rows",
                "condition": flt,
                "row_count_before": before,
                "row_count_after": len(rows),
                "rows_excluded": before - len(rows),
            }
        )

    # 6. Derived columns (safe AST arithmetic)
    derived_spec = rules.get("derived_columns", {})
    for new_col, expr in derived_spec.items():
        computed = 0
        failed = 0
        for r in rows:
            env = {}
            for c in columns:
                num, st = parse_numeric_token(r.get(c))
                if st == "ok" and num is not None:
                    env[c] = num
            val = safe_eval_expr(str(expr), env)
            r[new_col] = val
            if val is not None:
                computed += 1
            else:
                failed += 1
        if new_col not in columns:
            columns.append(new_col)
        changes.append(
            {
                "rule": "derived_column",
                "column": new_col,
                "expression": str(expr),
                "computed_rows": computed,
                "null_or_undefined_rows": failed,
            }
        )

    # 7. Missing-value strategy
    miss_strategy = rules.get("missing_strategy", "keep")
    miss_cols = rules.get("missing_target_columns") or columns
    if miss_strategy == "drop_rows":
        before = len(rows)
        kept = [r for r in rows if all(r.get(c) is not None and not is_missing(r.get(c)) for c in miss_cols if c in columns)]
        rows = kept
        changes.append(
            {
                "rule": "missing_strategy_drop_rows",
                "target_columns": miss_cols,
                "row_count_before": before,
                "row_count_after": len(rows),
                "rows_dropped": before - len(rows),
            }
        )
    elif miss_strategy in {"impute_median", "impute_mean"}:
        imputed_summary = {}
        for c in miss_cols:
            if c not in columns:
                continue
            nums = [parse_numeric_token(r.get(c))[0] for r in rows]
            valid = [x for x in nums if x is not None]
            if not valid:
                continue
            fill = float(np.median(valid)) if miss_strategy == "impute_median" else float(np.mean(valid))
            n_imp = 0
            for r in rows:
                if r.get(c) is None or is_missing(r.get(c)):
                    r[c] = fill
                    n_imp += 1
            if n_imp > 0:
                imputed_summary[c] = {"count": n_imp, "fill_value": fill}
        changes.append(
            {
                "rule": miss_strategy,
                "imputed_columns": imputed_summary,
                "row_count_before": len(rows),
                "row_count_after": len(rows),
            }
        )

    # 8. Outlier audit / optional handling
    out_strategy = rules.get("outlier_strategy", "flag_only")
    out_cols = rules.get("outlier_target_columns", [])
    if out_cols:
        for c in out_cols:
            if c not in columns:
                continue
            nums = [parse_numeric_token(r.get(c))[0] for r in rows]
            valid = np.array([x for x in nums if x is not None], dtype=float)
            if len(valid) < 4:
                continue
            q25, q75 = np.percentile(valid, [25, 75])
            iqr = float(q75 - q25)
            if iqr <= 0:
                continue
            low, high = float(q25 - 1.5 * iqr), float(q75 + 1.5 * iqr)
            out_idxs = [i for i, x in enumerate(nums) if x is not None and (x < low or x > high)]
            if out_strategy == "flag_only":
                flag_col = f"_is_outlier_{c}"
                for i, r in enumerate(rows):
                    r[flag_col] = i in out_idxs
                if flag_col not in columns:
                    columns.append(flag_col)
                changes.append(
                    {
                        "rule": "outlier_flag_only",
                        "column": c,
                        "iqr_bounds": [low, high],
                        "outlier_count": len(out_idxs),
                        "sample_row_indices": out_idxs[:25],
                    }
                )
            elif out_strategy == "winsorize":
                for i in out_idxs:
                    x = nums[i]
                    if x is not None:
                        rows[i][c] = low if x < low else high
                changes.append(
                    {
                        "rule": "outlier_winsorize",
                        "column": c,
                        "iqr_bounds": [low, high],
                        "cells_winsorized": len(out_idxs),
                    }
                )
            elif out_strategy == "exclude":
                before = len(rows)
                out_set = set(out_idxs)
                rows = [r for i, r in enumerate(rows) if i not in out_set]
                changes.append(
                    {
                        "rule": "outlier_exclude",
                        "column": c,
                        "iqr_bounds": [low, high],
                        "rows_excluded": before - len(rows),
                        "row_count_before": before,
                        "row_count_after": len(rows),
                    }
                )

    return columns, rows, changes


def _cliffs_delta(x: np.ndarray, y: np.ndarray) -> float:
    """Compute Cliff's delta effect size in [-1, 1]."""
    diff = x[:, None] - y[None, :]
    greater = float(np.sum(diff > 0))
    less = float(np.sum(diff < 0))
    denom = float(len(x) * len(y))
    return (greater - less) / denom if denom > 0 else 0.0


def _cohens_d(x: np.ndarray, y: np.ndarray) -> float:
    nx, ny = len(x), len(y)
    if nx < 2 or ny < 2:
        return 0.0
    vx = float(np.var(x, ddof=1))
    vy = float(np.var(y, ddof=1))
    pooled = math.sqrt(((nx - 1) * vx + (ny - 1) * vy) / (nx + ny - 2))
    return float((np.mean(x) - np.mean(y)) / pooled) if pooled > 0 else 0.0


def run_group_comparison(
    rows: List[Dict[str, Any]],
    group_col: str,
    value_col: str,
) -> Dict[str, Any]:
    """Run assumption-gated parametric or non-parametric group comparison."""
    groups_map: Dict[str, List[float]] = {}
    group_total_counts: Dict[str, int] = {}
    skipped_missing_group = 0

    for r in rows:
        g_raw = r.get(group_col)
        if is_missing(g_raw):
            skipped_missing_group += 1
            continue
        g = str(g_raw).strip()
        group_total_counts[g] = group_total_counts.get(g, 0) + 1
        val, st = parse_numeric_token(r.get(value_col))
        if st == "ok" and val is not None:
            groups_map.setdefault(g, []).append(val)
        else:
            groups_map.setdefault(g, [])

    group_names = sorted(groups_map.keys())
    group_arrays = {g: np.array(groups_map[g], dtype=float) for g in group_names}
    descriptives = {
        g: compute_descriptive(group_arrays[g], total_n=group_total_counts[g])
        for g in group_names
    }

    valid_groups = [g for g in group_names if len(group_arrays[g]) >= 3]
    result: Dict[str, Any] = {
        "group_col": group_col,
        "value_col": value_col,
        "skipped_missing_group_rows": skipped_missing_group,
        "group_descriptives": descriptives,
    }

    if len(valid_groups) < 2:
        result["status"] = "insufficient_n"
        result["note"] = (
            f"Fewer than 2 groups have n >= 3 valid observations (valid_groups={valid_groups}). "
            "Formal hypothesis testing skipped; inspect individual points only."
        )
        return result

    # Assumption checks: normality per group + Brown-Forsythe Levene variance homogeneity
    normality: Dict[str, Dict[str, Any]] = {}
    all_normal = True
    for g in valid_groups:
        arr = group_arrays[g]
        if float(np.std(arr)) == 0.0:
            normality[g] = {"test": "constant_values", "p_value": 0.0, "normal_at_0.05": False}
            all_normal = False
        elif len(arr) <= 5000:
            stat, p = scipy_stats.shapiro(arr)
            is_norm = bool(p >= 0.05)
            normality[g] = {"test": "Shapiro-Wilk", "statistic": float(stat), "p_value": float(p), "normal_at_0.05": is_norm}
            if not is_norm:
                all_normal = False
        else:
            stat, p = scipy_stats.normaltest(arr)
            is_norm = bool(p >= 0.05)
            normality[g] = {"test": "D'Agostino-Pearson", "statistic": float(stat), "p_value": float(p), "normal_at_0.05": is_norm}
            if not is_norm:
                all_normal = False

    lev_stat, lev_p = scipy_stats.levene(*[group_arrays[g] for g in valid_groups], center="median")
    homogeneous = bool(lev_p >= 0.05)

    result["assumptions"] = {
        "normality_by_group": normality,
        "all_groups_normal": all_normal,
        "levene_brown_forsythe": {
            "statistic": float(lev_stat),
            "p_value": float(lev_p),
            "homogeneous_variance_at_0.05": homogeneous,
        },
        "recommended_summary_and_error_bar": (
            "Mean +/- 95% CI (or Mean +/- SD)" if all_normal else "Median [IQR] + raw observations"
        ),
    }

    if len(valid_groups) == 2:
        g1, g2 = valid_groups[0], valid_groups[1]
        a1, a2 = group_arrays[g1], group_arrays[g2]
        t_stat, t_p = scipy_stats.ttest_ind(a1, a2, equal_var=False)
        u_stat, u_p = scipy_stats.mannwhitneyu(a1, a2, alternative="two-sided")
        d_eff = _cohens_d(a1, a2)
        c_delta = _cliffs_delta(a1, a2)
        primary = "Welch's two-sample t-test" if all_normal else "Mann-Whitney U test (two-sided)"
        primary_p = float(t_p) if all_normal else float(u_p)
        result["status"] = "ok"
        result["omnibus_test"] = {
            "primary_test": primary,
            "primary_p_value": primary_p,
            "primary_p_formatted": format_p_value(primary_p),
            "stars": p_to_stars(primary_p),
            "welch_t": {"statistic": float(t_stat), "p_value": float(t_p), "cohens_d": round(d_eff, 4)},
            "mann_whitney_u": {"statistic": float(u_stat), "p_value": float(u_p), "cliffs_delta": round(c_delta, 4)},
        }
        result["pairwise_comparisons"] = [
            {
                "group1": g1,
                "group2": g2,
                "test": primary,
                "p_raw": primary_p,
                "p_holm": primary_p,
                "p_fdr": primary_p,
                "stars": p_to_stars(primary_p),
                "effect_size_name": "Cohen's d" if all_normal else "Cliff's delta",
                "effect_size": round(d_eff if all_normal else c_delta, 4),
            }
        ]
    else:
        arrs = [group_arrays[g] for g in valid_groups]
        f_stat, f_p = scipy_stats.f_oneway(*arrs)
        kw_stat, kw_p = scipy_stats.kruskal(*arrs)
        n_total = sum(len(a) for a in arrs)
        k = len(arrs)
        # Eta-squared (ANOVA) & Epsilon-squared (Kruskal-Wallis)
        grand_mean = float(np.mean(np.concatenate(arrs)))
        ss_between = sum(len(a) * ((float(np.mean(a)) - grand_mean) ** 2) for a in arrs)
        ss_total = sum(float(np.sum((a - grand_mean) ** 2)) for a in arrs)
        eta2 = ss_between / ss_total if ss_total > 0 else 0.0
        eps2 = max(0.0, (float(kw_stat) - k + 1.0) / max(n_total - k, 1))

        use_param = all_normal and homogeneous
        primary = "One-way ANOVA" if use_param else "Kruskal-Wallis H test"
        primary_p = float(f_p) if use_param else float(kw_p)
        result["status"] = "ok"
        result["omnibus_test"] = {
            "primary_test": primary,
            "primary_p_value": primary_p,
            "primary_p_formatted": format_p_value(primary_p),
            "stars": p_to_stars(primary_p),
            "anova": {"statistic": float(f_stat), "p_value": float(f_p), "eta_squared": round(eta2, 4)},
            "kruskal_wallis": {"statistic": float(kw_stat), "p_value": float(kw_p), "epsilon_squared": round(eps2, 4)},
        }

        # Pairwise post-hoc with Holm-Bonferroni & BH-FDR
        pairs_raw = []
        raw_ps = []
        for i in range(len(valid_groups)):
            for j in range(i + 1, len(valid_groups)):
                g1, g2 = valid_groups[i], valid_groups[j]
                a1, a2 = group_arrays[g1], group_arrays[g2]
                if all_normal:
                    _, p_val = scipy_stats.ttest_ind(a1, a2, equal_var=False)
                    eff_name, eff_val = "Cohen's d", _cohens_d(a1, a2)
                    tname = "Welch's t-test"
                else:
                    _, p_val = scipy_stats.mannwhitneyu(a1, a2, alternative="two-sided")
                    eff_name, eff_val = "Cliff's delta", _cliffs_delta(a1, a2)
                    tname = "Mann-Whitney U"
                pairs_raw.append((g1, g2, tname, float(p_val), eff_name, round(eff_val, 4)))
                raw_ps.append(float(p_val))

        p_holm = holm_bonferroni(raw_ps)
        p_fdr = bh_fdr(raw_ps)
        result["pairwise_comparisons"] = [
            {
                "group1": g1,
                "group2": g2,
                "test": tname,
                "p_raw": p_raw,
                "p_holm": ph,
                "p_fdr": pf,
                "stars": p_to_stars(ph),
                "effect_size_name": eff_name,
                "effect_size": eff_val,
            }
            for (g1, g2, tname, p_raw, eff_name, eff_val), ph, pf in zip(pairs_raw, p_holm, p_fdr)
        ]

    # Outlier sensitivity check
    trimmed_arrays = []
    any_outliers = False
    for g in valid_groups:
        arr = group_arrays[g]
        q25, q75 = np.percentile(arr, [25, 75])
        iqr = float(q75 - q25)
        if iqr > 0:
            mask = (arr >= q25 - 1.5 * iqr) & (arr <= q75 + 1.5 * iqr)
            if not np.all(mask):
                any_outliers = True
            trimmed_arrays.append(arr[mask])
        else:
            trimmed_arrays.append(arr)
    if any_outliers and all(len(a) >= 3 for a in trimmed_arrays):
        if len(trimmed_arrays) == 2:
            _, sens_p = (
                scipy_stats.ttest_ind(trimmed_arrays[0], trimmed_arrays[1], equal_var=False)
                if all_normal
                else scipy_stats.mannwhitneyu(trimmed_arrays[0], trimmed_arrays[1], alternative="two-sided")
            )
        else:
            _, sens_p = (
                scipy_stats.f_oneway(*trimmed_arrays)
                if (all_normal and homogeneous)
                else scipy_stats.kruskal(*trimmed_arrays)
            )
        orig_sig = result["omnibus_test"]["primary_p_value"] < 0.05
        sens_sig = float(sens_p) < 0.05
        result["outlier_sensitivity_check"] = {
            "iqr_outliers_present": True,
            "sensitivity_p_value": float(sens_p),
            "conclusion_changed_at_0.05": orig_sig != sens_sig,
        }
    else:
        result["outlier_sensitivity_check"] = {"iqr_outliers_present": any_outliers}

    return result


def run_bivariate_regression(
    rows: List[Dict[str, Any]],
    x_col: str,
    y_col: str,
) -> Dict[str, Any]:
    """Compute Pearson, Spearman, and OLS linear regression with diagnostics."""
    xs, ys = [], []
    excluded = 0
    for r in rows:
        xv, xs_st = parse_numeric_token(r.get(x_col))
        yv, ys_st = parse_numeric_token(r.get(y_col))
        if xs_st == "ok" and ys_st == "ok" and xv is not None and yv is not None:
            xs.append(xv)
            ys.append(yv)
        else:
            excluded += 1

    n = len(xs)
    if n < 3:
        return {
            "x_col": x_col,
            "y_col": y_col,
            "n": n,
            "excluded_missing_or_non_numeric": excluded,
            "status": "insufficient_n",
        }

    x_arr = np.array(xs, dtype=float)
    y_arr = np.array(ys, dtype=float)
    if float(np.std(x_arr)) == 0.0 or float(np.std(y_arr)) == 0.0:
        return {
            "x_col": x_col,
            "y_col": y_col,
            "n": n,
            "excluded_missing_or_non_numeric": excluded,
            "status": "constant_variable",
        }

    pr, pp = scipy_stats.pearsonr(x_arr, y_arr)
    sr, sp = scipy_stats.spearmanr(x_arr, y_arr)
    lin = scipy_stats.linregress(x_arr, y_arr)
    y_pred = lin.intercept + lin.slope * x_arr
    resid = y_arr - y_pred
    rmse = float(np.sqrt(np.mean(resid ** 2)))
    mae = float(np.mean(np.abs(resid)))
    r2 = float(lin.rvalue ** 2)
    adj_r2 = 1.0 - (1.0 - r2) * (n - 1) / max(n - 2, 1)

    # Fisher-z 95% CI for Pearson r
    r_clip = max(-0.999999, min(0.999999, float(pr)))
    if n > 3:
        z = math.atanh(r_clip)
        se_z = 1.0 / math.sqrt(n - 3)
        ci_low = math.tanh(z - 1.959964 * se_z)
        ci_high = math.tanh(z + 1.959964 * se_z)
    else:
        ci_low, ci_high = -1.0, 1.0

    resid_norm_p = None
    if 3 <= n <= 5000 and float(np.std(resid)) > 0:
        _, resid_norm_p = scipy_stats.shapiro(resid)
        resid_norm_p = float(resid_norm_p)

    return {
        "x_col": x_col,
        "y_col": y_col,
        "status": "ok",
        "n": n,
        "excluded_missing_or_non_numeric": excluded,
        "pearson": {
            "r": float(pr),
            "p_value": float(pp),
            "p_formatted": format_p_value(float(pp)),
            "ci95": [round(ci_low, 4), round(ci_high, 4)],
        },
        "spearman": {
            "rho": float(sr),
            "p_value": float(sp),
            "p_formatted": format_p_value(float(sp)),
        },
        "ols_linear": {
            "slope": float(lin.slope),
            "intercept": float(lin.intercept),
            "se_slope": float(lin.stderr),
            "r2": r2,
            "adj_r2": adj_r2,
            "p_value": float(lin.pvalue),
            "rmse": rmse,
            "mae": mae,
            "residual_shapiro_p": resid_norm_p,
        },
    }


def compute_correlation_matrix(
    rows: List[Dict[str, Any]],
    numeric_cols: List[str],
    method: str = "pearson",
) -> Dict[str, Any]:
    cols = list(numeric_cols)
    k = len(cols)
    r_mat = [[None for _ in range(k)] for _ in range(k)]
    p_mat = [[None for _ in range(k)] for _ in range(k)]
    n_mat = [[0 for _ in range(k)] for _ in range(k)]

    parsed = {
        c: [parse_numeric_token(r.get(c))[0] for r in rows]
        for c in cols
    }

    for i in range(k):
        for j in range(k):
            if i == j:
                valid = [x for x in parsed[cols[i]] if x is not None]
                r_mat[i][j] = 1.0
                p_mat[i][j] = 0.0
                n_mat[i][j] = len(valid)
            elif j > i:
                xs, ys = [], []
                for a, b in zip(parsed[cols[i]], parsed[cols[j]]):
                    if a is not None and b is not None:
                        xs.append(a)
                        ys.append(b)
                n_mat[i][j] = n_mat[j][i] = len(xs)
                if len(xs) >= 3 and np.std(xs) > 0 and np.std(ys) > 0:
                    if method == "spearman":
                        val, pval = scipy_stats.spearmanr(xs, ys)
                    else:
                        val, pval = scipy_stats.pearsonr(xs, ys)
                    r_mat[i][j] = r_mat[j][i] = float(val)
                    p_mat[i][j] = p_mat[j][i] = float(pval)
    return {
        "method": method,
        "columns": cols,
        "r_matrix": r_mat,
        "p_matrix": p_mat,
        "n_matrix": n_mat,
    }


def infer_numeric_and_group_columns(
    columns: Sequence[str],
    rows: Sequence[Dict[str, Any]],
) -> Tuple[List[str], List[str]]:
    numeric_cols = []
    group_cols = []
    n_rows = len(rows)
    for c in columns:
        if c.startswith("_is_outlier_"):
            continue
        vals = [r.get(c) for r in rows]
        non_null = [v for v in vals if not is_missing(v)]
        if not non_null:
            continue
        parsed = [parse_numeric_token(v) for v in non_null]
        n_num = sum(1 for _, st in parsed if st == "ok")
        uniq = len({str(v).strip() for v in non_null})
        if n_num == len(non_null):
            all_int = all(abs(x - round(x)) < 1e-9 for x, _ in parsed if x is not None)
            if all_int and uniq <= min(8, max(3, n_rows // 10)):
                group_cols.append(c)
            elif not (all_int and uniq == n_rows and "id" in c.lower()):
                numeric_cols.append(c)
        elif 2 <= uniq <= 8:
            group_cols.append(c)
    return numeric_cols, group_cols


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean tabular/SQLite data and run assumption-gated statistics.")
    parser.add_argument("--input", type=Path, required=True, help="Input CSV/TSV/JSON/SQLite file")
    parser.add_argument("--table", type=str, default=None, help="SQLite table name")
    parser.add_argument("--sql", type=str, default=None, help="SQLite SQL query string")
    parser.add_argument("--sql-file", type=Path, default=None, help="Path to SQL file to execute on SQLite")
    parser.add_argument("--rules", type=Path, default=None, help="Optional cleaning_rules.json")
    parser.add_argument("--analysis-spec", type=Path, default=None, help="Optional analysis_spec.json")
    parser.add_argument("--auto-stats", action="store_true", help="Auto-infer descriptive, group, and correlation analyses")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    sql_query = args.sql
    if args.sql_file is not None:
        sql_query = args.sql_file.read_text(encoding="utf-8")

    try:
        tbl = load_table(args.input, table=args.table, sql=sql_query)
    except sqlite3.Error as exc:
        err_report = {
            "status": "query_failed",
            "input": str(args.input),
            "sql": sql_query,
            "error": f"sqlite3.Error: {exc}",
        }
        write_json(args.out_dir / "query_error.json", err_report)
        raise SystemExit(f"[ERROR] SQLite query failed (logged to query_error.json): {exc}")

    write_json(args.out_dir / "raw_snapshot_meta.json", tbl.source_meta)

    rules = read_json(args.rules) if args.rules is not None else {}
    clean_cols, clean_rows, change_records = apply_cleaning_rules(tbl, rules)

    cleaned_csv = args.out_dir / "cleaned_data.csv"
    save_csv(cleaned_csv, clean_cols, clean_rows)
    cleaned_sha = sha256_file(cleaned_csv)

    write_json(
        args.out_dir / "change_records.json",
        {
            "raw_source": tbl.source_meta,
            "cleaned_data_path": str(cleaned_csv.resolve()),
            "cleaned_data_sha256": cleaned_sha,
            "cleaned_row_count": len(clean_rows),
            "cleaned_col_count": len(clean_cols),
            "rules_applied": rules,
            "change_records": change_records,
        },
    )

    # Statistical analysis
    spec = read_json(args.analysis_spec) if args.analysis_spec is not None else {}
    num_cols, grp_cols = infer_numeric_and_group_columns(clean_cols, clean_rows)

    descriptives = {}
    for c in num_cols:
        vals = [parse_numeric_token(r.get(c))[0] for r in clean_rows]
        arr = np.array([x for x in vals if x is not None], dtype=float)
        descriptives[c] = compute_descriptive(arr, total_n=len(clean_rows))

    group_tests = []
    if spec.get("group_comparisons"):
        for gc in spec["group_comparisons"]:
            gcol = gc["group_col"]
            for vcol in gc.get("value_cols", []):
                if gcol in clean_cols and vcol in clean_cols:
                    group_tests.append(run_group_comparison(clean_rows, gcol, vcol))
    elif args.auto_stats and grp_cols and num_cols:
        gcol = grp_cols[0]
        for vcol in num_cols[:6]:
            group_tests.append(run_group_comparison(clean_rows, gcol, vcol))

    regressions = []
    if spec.get("regressions"):
        for pair in spec["regressions"]:
            if len(pair) == 2 and pair[0] in clean_cols and pair[1] in clean_cols:
                regressions.append(run_bivariate_regression(clean_rows, pair[0], pair[1]))
    elif args.auto_stats and len(num_cols) >= 2:
        target = num_cols[-1]
        for xcol in num_cols[:-1][:5]:
            regressions.append(run_bivariate_regression(clean_rows, xcol, target))

    corr_cols = spec.get("correlation_columns") or (num_cols[:15] if (args.auto_stats and len(num_cols) >= 2) else [])
    corr_matrices = {}
    if len(corr_cols) >= 2:
        corr_matrices["pearson"] = compute_correlation_matrix(clean_rows, corr_cols, method="pearson")
        corr_matrices["spearman"] = compute_correlation_matrix(clean_rows, corr_cols, method="spearman")

    stats_summary = {
        "source_cleaned_csv": str(cleaned_csv.resolve()),
        "source_cleaned_sha256": cleaned_sha,
        "n_rows": len(clean_rows),
        "numeric_columns": num_cols,
        "group_columns": grp_cols,
        "descriptives": descriptives,
        "group_comparisons": group_tests,
        "regressions": regressions,
        "correlation_matrices": corr_matrices,
    }
    write_json(args.out_dir / "stats_summary.json", stats_summary)

    print("=== CLEAN & ANALYZE SUMMARY ===")
    print(f"Raw rows -> Clean rows : {len(tbl.rows)} -> {len(clean_rows)}")
    print(f"Change records logged  : {len(change_records)}")
    print(f"Numeric descriptives   : {len(descriptives)} columns")
    print(f"Group comparisons      : {len(group_tests)}")
    for gt in group_tests[:4]:
        if gt.get("status") == "ok":
            ot = gt["omnibus_test"]
            print(f"  - {gt['value_col']} by {gt['group_col']}: {ot['primary_test']} ({ot['primary_p_formatted']}, {ot['stars']})")
    print(f"Regressions            : {len(regressions)}")
    for reg in regressions[:4]:
        if reg.get("status") == "ok":
            print(
                f"  - {reg['y_col']} ~ {reg['x_col']}: r={reg['pearson']['r']:.3f} ({reg['pearson']['p_formatted']}), "
                f"rho={reg['spearman']['rho']:.3f}, R2={reg['ols_linear']['r2']:.3f}"
            )
    print(f"Wrote: {cleaned_csv}")
    print(f"Wrote: {args.out_dir / 'change_records.json'}")
    print(f"Wrote: {args.out_dir / 'stats_summary.json'}")


if __name__ == "__main__":
    main()
