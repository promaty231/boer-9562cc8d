#!/usr/bin/env python3
"""Step 3: Declarative publication-grade multi-panel scientific chart engine.

Reads a declarative figure_spec.json and produces:
  - <figure_id>.svg              (editable vector SVG, svg.fonttype='none')
  - <figure_id>.pdf              (TrueType-embedded vector PDF, pdf.fonttype=42)
  - <figure_id>.png              (>=300 DPI raster preview)
  - <figure_id>_reproduce.py     (standalone deterministic reproduction script)
  - <figure_id>_caption.md       (standalone publication-ready figure caption)
  - <figure_id>_provenance.json  (element-level data-to-visual provenance manifest)

Usage:
  python scripts/chart_engine.py --spec figure_spec.json --out-dir /app/output/figures
"""

from __future__ import annotations

import argparse
import json
import math
import string
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import stats as scipy_stats

from clean_and_analyze import (
    compute_correlation_matrix,
    compute_descriptive,
    run_bivariate_regression,
    run_group_comparison,
)
from common import (
    SKILL_ROOT,
    TableData,
    audit_palette_accessibility,
    configure_matplotlib_fonts,
    contains_cjk,
    format_p_value,
    hex_to_rgb01,
    is_missing,
    load_config,
    load_table,
    p_to_stars,
    parse_numeric_token,
    read_json,
    sha256_file,
    try_parse_datetime,
    write_json,
)

MM_PER_INCH = 25.4


def _label_with_unit(label: str, unit: Optional[str]) -> str:
    if unit and unit.strip() and unit.strip() not in label:
        return f"{label} ({unit.strip()})"
    return label


def _format_panel_tag(idx: int, style: str) -> str:
    letter = string.ascii_lowercase[idx % 26]
    if style == "upper_bold":
        return letter.upper()
    if style == "lower_paren":
        return f"({letter})"
    return letter


def _despine(ax: Any) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def _get_palette(palette_name: str, n: int) -> Tuple[List[str], Dict[str, Any]]:
    pal_cfg = load_config("palettes.json")
    cat_map = pal_cfg["categorical"]
    if palette_name in cat_map:
        base = cat_map[palette_name]["colors"]
    else:
        base = cat_map["okabe_ito"]["colors"]
    colors = [base[i % len(base)] for i in range(max(n, 1))]
    red = dict(pal_cfg["redundant_encodings"])
    red["linestyles"] = [
        (ls[0], tuple(ls[1])) if isinstance(ls, list) else ls
        for ls in red.get("linestyles", ["-"])
    ]
    return colors, red


def _resolve_error_bar(desc: Dict[str, Any], err_type: str) -> Tuple[float, float, str]:
    et = (err_type or "ci95").lower()
    if et == "sd":
        val = float(desc.get("sd", 0.0))
        return val, val, "SD"
    if et == "sem":
        val = float(desc.get("sem", 0.0))
        return val, val, "SEM"
    if et == "iqr":
        med = float(desc.get("median", 0.0))
        return max(0.0, med - float(desc.get("q25", med))), max(0.0, float(desc.get("q75", med)) - med), "IQR"
    # default 95% CI
    val = float(desc.get("ci95_half", 0.0))
    return val, val, "95% CI"


def _add_sig_brackets(
    ax: Any,
    group_names: List[str],
    pairwise: List[Dict[str, Any]],
    y_max: float,
    y_span: float,
    font_pt: float,
    max_brackets: int = 4,
) -> List[Dict[str, Any]]:
    """Draw non-overlapping significance brackets for significant pairwise tests."""
    sig_pairs = [p for p in pairwise if p.get("stars") and p["stars"] not in {"ns", "NA"}]
    sig_pairs = sig_pairs[:max_brackets]
    if not sig_pairs:
        return []
    pos_map = {g: i for i, g in enumerate(group_names)}
    step = max(y_span * 0.085, 1e-6)
    h = step * 0.25
    cur_y = y_max + step * 0.45
    plotted = []
    for p in sig_pairs:
        g1, g2 = p["group1"], p["group2"]
        if g1 not in pos_map or g2 not in pos_map:
            continue
        x1, x2 = sorted([pos_map[g1], pos_map[g2]])
        ax.plot([x1, x1, x2, x2], [cur_y, cur_y + h, cur_y + h, cur_y], lw=0.75, c="#222222")
        txt = f"{p['stars']} ({format_p_value(p.get('p_holm', p.get('p_raw')))})"
        ax.text((x1 + x2) * 0.5, cur_y + h + step * 0.06, txt, ha="center", va="bottom", fontsize=max(font_pt - 0.5, 5.5), color="#111111")
        plotted.append(
            {
                "group1": g1,
                "group2": g2,
                "stars": p["stars"],
                "p_holm": p.get("p_holm"),
                "test": p.get("test"),
            }
        )
        cur_y += step * 1.15
    ymin_cur, ymax_cur = ax.get_ylim()
    ax.set_ylim(ymin_cur, max(ymax_cur, cur_y + step * 0.35))
    return plotted


def _extract_group_values(
    rows: List[Dict[str, Any]],
    group_col: str,
    y_col: str,
    order: Optional[List[str]] = None,
) -> Tuple[List[str], Dict[str, np.ndarray], int]:
    buckets: Dict[str, List[float]] = {}
    excluded = 0
    for r in rows:
        g_raw = r.get(group_col)
        yv, yst = parse_numeric_token(r.get(y_col))
        if is_missing(g_raw) or yst != "ok" or yv is None:
            excluded += 1
            continue
        g = str(g_raw).strip()
        buckets.setdefault(g, []).append(yv)
    if order:
        names = [str(g) for g in order if str(g) in buckets]
        for g in sorted(buckets.keys()):
            if g not in names:
                names.append(g)
    else:
        names = sorted(buckets.keys())
    arrays = {g: np.array(buckets[g], dtype=float) for g in names}
    return names, arrays, excluded


# ---------------------------------------------------------------------------
# Panel Renderers (11 scientific chart types)
# ---------------------------------------------------------------------------

def render_box_violin_strip(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    x_col = p_spec["x"]
    y_col = p_spec["y"]
    names, arrays, excluded = _extract_group_values(rows, x_col, y_col, p_spec.get("order"))
    pal_name = p_spec.get("palette", "okabe_ito")
    colors, red = _get_palette(pal_name, len(names))
    markers = red["markers"]
    show_violin = p_spec.get("show_violin", True)
    show_points = p_spec.get("show_points", True)
    show_sig = p_spec.get("show_significance", True)

    positions = np.arange(len(names), dtype=float)
    data_list = [arrays[g] for g in names]
    all_vals = np.concatenate(data_list) if data_list else np.array([0.0])

    if show_violin and all(len(a) >= 3 and float(np.std(a)) > 0 for a in data_list):
        vp = ax.violinplot(data_list, positions=positions, widths=0.68, showmeans=False, showmedians=False, showextrema=False)
        for body, col in zip(vp["bodies"], colors):
            body.set_facecolor(col)
            body.set_edgecolor("none")
            body.set_alpha(0.22)

    bp = ax.boxplot(
        data_list,
        positions=positions,
        widths=0.34,
        patch_artist=True,
        showfliers=not show_points,
        medianprops={"color": "#111111", "linewidth": 1.3},
        whiskerprops={"color": "#333333", "linewidth": 0.85},
        capprops={"color": "#333333", "linewidth": 0.85},
        boxprops={"linewidth": 0.85, "edgecolor": "#222222"},
    )
    for patch, col in zip(bp["boxes"], colors):
        patch.set_facecolor(col)
        patch.set_alpha(0.45)

    markers_used = []
    if show_points:
        for i, (g, col) in enumerate(zip(names, colors)):
            arr = arrays[g]
            jitter = rng.uniform(-0.14, 0.14, size=len(arr))
            mk = markers[i % len(markers)]
            markers_used.append(mk)
            alpha = 0.72 if len(arr) <= 150 else 0.35
            ms = max(preset["marker_size_pt"] * (0.75 if len(arr) <= 150 else 0.45), 6.0)
            ax.scatter(
                np.full(len(arr), positions[i]) + jitter,
                arr,
                color=col,
                marker=mk,
                s=ms,
                alpha=alpha,
                edgecolors="#FFFFFF",
                linewidths=0.35,
                zorder=3,
                rasterized=len(arr) > 1500,
            )

    # Overlay mean diamond
    means = [float(np.mean(arrays[g])) for g in names]
    ax.scatter(positions, means, marker="D", s=preset["marker_size_pt"] * 0.9, facecolor="#FFFFFF", edgecolor="#111111", linewidth=0.9, zorder=5, label="Mean")

    # Stats & significance brackets
    stat_res = run_group_comparison(rows, x_col, y_col)
    plotted_brackets = []
    y_min, y_max = float(np.min(all_vals)), float(np.max(all_vals))
    y_span = max(y_max - y_min, 1e-6)
    ax.set_ylim(y_min - y_span * 0.08, y_max + y_span * 0.12)
    if show_sig and stat_res.get("status") == "ok":
        plotted_brackets = _add_sig_brackets(
            ax, names, stat_res.get("pairwise_comparisons", []), y_max, y_span, preset["font_annotation_pt"]
        )

    tick_labels = [f"{g}\n(n={len(arrays[g])})" for g in names]
    ax.set_xticks(positions)
    ax.set_xticklabels(tick_labels, fontsize=preset["font_tick_pt"])
    ax.set_xlabel(_label_with_unit(p_spec.get("x_label", x_col), p_spec.get("x_unit")), fontsize=preset["font_axis_label_pt"])
    ax.set_ylabel(_label_with_unit(p_spec.get("y_label", y_col), p_spec.get("y_unit")), fontsize=preset["font_axis_label_pt"])
    if p_spec.get("y_scale") == "log" and y_min > 0:
        ax.set_yscale("log")
    ax.yaxis.grid(True, linestyle="--", alpha=0.28, linewidth=0.5)
    ax.set_axisbelow(True)
    _despine(ax)

    # Omnibus stat badge with guaranteed non-overlapping headroom above top bracket
    stat_note = None
    if stat_res.get("status") == "ok":
        ot = stat_res["omnibus_test"]
        stat_note = f"{ot['primary_test']}: {ot['primary_p_formatted']}"
        ymin_cur, ymax_cur = ax.get_ylim()
        extra_headroom = (ymax_cur - ymin_cur) * (0.17 if plotted_brackets else 0.12)
        ax.set_ylim(ymin_cur, ymax_cur + extra_headroom)
        ax.text(
            0.02, 0.98, stat_note,
            transform=ax.transAxes, ha="left", va="top",
            fontsize=preset["font_annotation_pt"],
            bbox={"boxstyle": "round,pad=0.24", "facecolor": "#FFFFFF", "edgecolor": "#CCCCCC", "alpha": 0.92},
            zorder=7,
        )

    summaries = {g: compute_descriptive(arrays[g], len(arrays[g])) for g in names}
    return {
        "chart_type": "box_violin_strip",
        "x_col": x_col,
        "y_col": y_col,
        "x_unit": p_spec.get("x_unit"),
        "y_unit": p_spec.get("y_unit"),
        "x_scale": "categorical",
        "y_scale": ax.get_yscale(),
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": False,
        "zero_baseline_enforced": False,
        "n_plotted": int(sum(len(a) for a in data_list)),
        "n_excluded_missing": excluded,
        "error_bar_type": "IQR (box) + 1.5xIQR whiskers + Mean diamond",
        "palette_name": pal_name,
        "plotted_hex_colors": colors,
        "markers_used": markers_used,
        "linestyles_used": [],
        "hatches_used": [],
        "has_redundant_encoding": bool(markers_used) or len(names) <= 1,
        "series_labels": names,
        "plotted_series_summaries": summaries,
        "statistical_annotation": {
            "omnibus": stat_res.get("omnibus_test"),
            "assumptions": stat_res.get("assumptions"),
            "plotted_brackets": plotted_brackets,
            "multiple_testing_correction": "Holm-Bonferroni" if len(names) > 2 else "None (single pairwise comparison)",
        },
    }


def render_grouped_bar_with_points(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    x_col = p_spec["x"]
    y_col = p_spec["y"]
    err_type = p_spec.get("error_bar", "ci95")
    names, arrays, excluded = _extract_group_values(rows, x_col, y_col, p_spec.get("order"))
    pal_name = p_spec.get("palette", "okabe_ito")
    colors, red = _get_palette(pal_name, len(names))
    hatches = red["hatches"]
    markers = red["markers"]
    use_hatches = p_spec.get("use_hatches", True)
    show_points = p_spec.get("show_points", True)

    positions = np.arange(len(names), dtype=float)
    summaries: Dict[str, Dict[str, Any]] = {}
    bar_heights = []
    err_lows, err_highs = [], []
    err_label = "95% CI"
    hatches_used = []
    markers_used = []

    for i, g in enumerate(names):
        desc = compute_descriptive(arrays[g], len(arrays[g]))
        summaries[g] = desc
        el, eh, err_label = _resolve_error_bar(desc, err_type)
        h_val = desc["median"] if err_type.lower() == "iqr" else desc["mean"]
        bar_heights.append(h_val)
        err_lows.append(el)
        err_highs.append(eh)
        desc["bar_height"] = h_val
        desc["error_low"] = el
        desc["error_high"] = eh
        ht = hatches[i % len(hatches)] if use_hatches else ""
        hatches_used.append(ht)
        ax.bar(
            positions[i],
            h_val,
            width=0.56,
            color=colors[i],
            alpha=0.78,
            edgecolor="#222222",
            linewidth=0.75,
            hatch=ht,
            zorder=2,
        )

    ax.errorbar(
        positions,
        bar_heights,
        yerr=[err_lows, err_highs],
        fmt="none",
        ecolor="#111111",
        elinewidth=1.0,
        capsize=3.2,
        capthick=0.9,
        zorder=4,
        label=f"Error bars: {err_label}",
    )

    if show_points:
        for i, g in enumerate(names):
            arr = arrays[g]
            jitter = rng.uniform(-0.14, 0.14, size=len(arr))
            mk = markers[i % len(markers)]
            markers_used.append(mk)
            ax.scatter(
                np.full(len(arr), positions[i]) + jitter,
                arr,
                color="#222222",
                facecolor=colors[i],
                marker=mk,
                s=max(preset["marker_size_pt"] * 0.65, 6.0),
                alpha=0.65 if len(arr) <= 150 else 0.3,
                linewidths=0.5,
                zorder=3,
                rasterized=len(arr) > 1500,
            )

    # Strictly enforce zero baseline for bar length encoding!
    all_vals = np.concatenate([arrays[g] for g in names]) if names else np.array([0.0])
    top_val = max(float(np.max(all_vals)), max(h + eh for h, eh in zip(bar_heights, err_highs)))
    bot_val = min(0.0, float(np.min(all_vals)), min(h - el for h, el in zip(bar_heights, err_lows)))
    y_span = max(top_val - bot_val, 1e-6)
    ax.set_ylim(bot_val if bot_val < 0 else 0.0, top_val + y_span * 0.14)
    ax.axhline(0.0, color="#222222", linewidth=0.7, zorder=1)

    stat_res = run_group_comparison(rows, x_col, y_col)
    plotted_brackets = []
    if p_spec.get("show_significance", True) and stat_res.get("status") == "ok":
        plotted_brackets = _add_sig_brackets(
            ax, names, stat_res.get("pairwise_comparisons", []), top_val, y_span, preset["font_annotation_pt"]
        )

    ax.set_xticks(positions)
    ax.set_xticklabels([f"{g}\n(n={len(arrays[g])})" for g in names], fontsize=preset["font_tick_pt"])
    ax.set_xlabel(_label_with_unit(p_spec.get("x_label", x_col), p_spec.get("x_unit")), fontsize=preset["font_axis_label_pt"])
    ax.set_ylabel(_label_with_unit(p_spec.get("y_label", y_col), p_spec.get("y_unit")), fontsize=preset["font_axis_label_pt"])
    ax.yaxis.grid(True, linestyle="--", alpha=0.28, linewidth=0.5)
    ax.set_axisbelow(True)
    ax.legend(frameon=True, fontsize=preset["font_legend_pt"], loc="upper right", framealpha=0.88)
    _despine(ax)

    yl = ax.get_ylim()
    return {
        "chart_type": "grouped_bar_with_points",
        "x_col": x_col,
        "y_col": y_col,
        "x_unit": p_spec.get("x_unit"),
        "y_unit": p_spec.get("y_unit"),
        "x_scale": "categorical",
        "y_scale": "linear",
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in yl],
        "zero_baseline_required": True,
        "zero_baseline_enforced": bool(yl[0] <= 0.0 <= yl[1]),
        "n_plotted": int(sum(len(arrays[g]) for g in names)),
        "n_excluded_missing": excluded,
        "error_bar_type": err_label,
        "palette_name": pal_name,
        "plotted_hex_colors": colors,
        "markers_used": markers_used,
        "linestyles_used": [],
        "hatches_used": hatches_used,
        "has_redundant_encoding": bool(use_hatches or markers_used),
        "series_labels": names,
        "plotted_series_summaries": summaries,
        "statistical_annotation": {
            "omnibus": stat_res.get("omnibus_test"),
            "assumptions": stat_res.get("assumptions"),
            "plotted_brackets": plotted_brackets,
            "multiple_testing_correction": "Holm-Bonferroni" if len(names) > 2 else "None (single pairwise comparison)",
        },
    }


def render_scatter_regression(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    x_col = p_spec["x"]
    y_col = p_spec["y"]
    hue_col = p_spec.get("hue")
    color_col = p_spec.get("color_col")
    pal_name = p_spec.get("palette", "okabe_ito")
    show_reg = p_spec.get("show_regression", True)

    valid_pts = []
    excluded = 0
    for r in rows:
        xv, xst = parse_numeric_token(r.get(x_col))
        yv, yst = parse_numeric_token(r.get(y_col))
        if xst != "ok" or yst != "ok" or xv is None or yv is None:
            excluded += 1
            continue
        hv = None if not hue_col or is_missing(r.get(hue_col)) else str(r.get(hue_col)).strip()
        cv = None
        if color_col:
            c_num, c_st = parse_numeric_token(r.get(color_col))
            if c_st == "ok":
                cv = c_num
        valid_pts.append((xv, yv, hv, cv))

    xs_all = np.array([p[0] for p in valid_pts], dtype=float)
    ys_all = np.array([p[1] for p in valid_pts], dtype=float)
    n_pts = len(valid_pts)
    alpha = 0.78 if n_pts <= 300 else (0.52 if n_pts <= 1500 else 0.28)
    ms = preset["marker_size_pt"] * (1.0 if n_pts <= 300 else (0.7 if n_pts <= 1500 else 0.45))

    plotted_colors: List[str] = []
    markers_used: List[str] = []
    series_labels: List[str] = []
    series_summaries: Dict[str, Any] = {}
    colorbar_info = None

    if hue_col:
        groups = sorted({p[2] for p in valid_pts if p[2] is not None})
        colors, red = _get_palette(pal_name, len(groups))
        plotted_colors = colors
        series_labels = groups
        for i, g in enumerate(groups):
            gx = np.array([p[0] for p in valid_pts if p[2] == g], dtype=float)
            gy = np.array([p[1] for p in valid_pts if p[2] == g], dtype=float)
            mk = red["markers"][i % len(red["markers"])]
            markers_used.append(mk)
            ax.scatter(
                gx, gy, color=colors[i], marker=mk, s=ms, alpha=alpha,
                edgecolors="#FFFFFF", linewidths=0.35, label=f"{g} (n={len(gx)})",
                rasterized=n_pts > 2000, zorder=3,
            )
            series_summaries[g] = {
                "n": len(gx),
                "x_mean": float(np.mean(gx)),
                "y_mean": float(np.mean(gy)),
            }
        ax.legend(frameon=True, fontsize=preset["font_legend_pt"], framealpha=0.9, title=p_spec.get("hue_label", hue_col), title_fontsize=preset["font_legend_pt"])
    elif color_col:
        cvals = np.array([p[3] if p[3] is not None else np.nan for p in valid_pts], dtype=float)
        cmap_name = p_spec.get("cmap", "viridis")
        sc = ax.scatter(
            xs_all, ys_all, c=cvals, cmap=cmap_name, s=ms, alpha=alpha,
            edgecolors="none", rasterized=n_pts > 2000, zorder=3,
        )
        cb = ax.figure.colorbar(sc, ax=ax, pad=0.02, fraction=0.046)
        cb.set_label(_label_with_unit(p_spec.get("color_label", color_col), p_spec.get("color_unit")), fontsize=preset["font_tick_pt"])
        cb.ax.tick_params(labelsize=preset["font_tick_pt"])
        finite_c = cvals[np.isfinite(cvals)]
        colorbar_info = {
            "column": color_col,
            "cmap": cmap_name,
            "vmin": float(np.min(finite_c)) if len(finite_c) else None,
            "vmax": float(np.max(finite_c)) if len(finite_c) else None,
            "unit": p_spec.get("color_unit"),
        }
        plotted_colors = ["#0072B2"]
        markers_used = ["o"]
    else:
        colors, _ = _get_palette(pal_name, 1)
        plotted_colors = colors
        markers_used = ["o"]
        ax.scatter(
            xs_all, ys_all, color=colors[0], marker="o", s=ms, alpha=alpha,
            edgecolors="#FFFFFF", linewidths=0.35, rasterized=n_pts > 2000, zorder=3,
        )

    reg_stats = run_bivariate_regression(rows, x_col, y_col)
    if show_reg and reg_stats.get("status") == "ok":
        ols = reg_stats["ols_linear"]
        x_grid = np.linspace(float(np.min(xs_all)), float(np.max(xs_all)), 120)
        y_hat = ols["intercept"] + ols["slope"] * x_grid
        # Exact 95% confidence band of OLS mean prediction
        n_reg = reg_stats["n"]
        resid = ys_all - (ols["intercept"] + ols["slope"] * xs_all)
        s_err = math.sqrt(float(np.sum(resid ** 2)) / max(n_reg - 2, 1))
        x_mean = float(np.mean(xs_all))
        sxx = float(np.sum((xs_all - x_mean) ** 2))
        t_crit = float(scipy_stats.t.ppf(0.975, df=max(n_reg - 2, 1)))
        ci_band = t_crit * s_err * np.sqrt(1.0 / n_reg + ((x_grid - x_mean) ** 2) / max(sxx, 1e-12))

        ax.plot(x_grid, y_hat, color="#111111", linewidth=preset["data_linewidth_pt"], linestyle="-", zorder=4, label="OLS linear fit")
        ax.fill_between(x_grid, y_hat - ci_band, y_hat + ci_band, color="#111111", alpha=0.14, zorder=2, label="95% CI")

        ann = (
            f"n = {n_reg}\n"
            f"r = {reg_stats['pearson']['r']:.3f} ({reg_stats['pearson']['p_formatted']})\n"
            f"rho = {reg_stats['spearman']['rho']:.3f}, R2 = {ols['r2']:.3f}"
        )
        loc_y = 0.97 if p_spec.get("annotation_loc", "upper_left").startswith("upper") else 0.05
        va = "top" if loc_y > 0.5 else "bottom"
        loc_x = 0.03 if p_spec.get("annotation_loc", "upper_left").endswith("left") else 0.97
        ha = "left" if loc_x < 0.5 else "right"
        ax.text(
            loc_x, loc_y, ann,
            transform=ax.transAxes, ha=ha, va=va,
            fontsize=preset["font_annotation_pt"],
            bbox={"boxstyle": "round,pad=0.28", "facecolor": "#FFFFFF", "edgecolor": "#CCCCCC", "alpha": 0.9},
            zorder=6,
        )

    if p_spec.get("x_scale") == "log" and n_pts > 0 and float(np.min(xs_all)) > 0:
        ax.set_xscale("log")
    if p_spec.get("y_scale") == "log" and n_pts > 0 and float(np.min(ys_all)) > 0:
        ax.set_yscale("log")

    ax.set_xlabel(_label_with_unit(p_spec.get("x_label", x_col), p_spec.get("x_unit")), fontsize=preset["font_axis_label_pt"])
    ax.set_ylabel(_label_with_unit(p_spec.get("y_label", y_col), p_spec.get("y_unit")), fontsize=preset["font_axis_label_pt"])
    ax.grid(True, linestyle="--", alpha=0.26, linewidth=0.5)
    ax.set_axisbelow(True)
    _despine(ax)

    return {
        "chart_type": "scatter_regression",
        "x_col": x_col,
        "y_col": y_col,
        "hue_col": hue_col,
        "x_unit": p_spec.get("x_unit"),
        "y_unit": p_spec.get("y_unit"),
        "x_scale": ax.get_xscale(),
        "y_scale": ax.get_yscale(),
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": False,
        "zero_baseline_enforced": False,
        "n_plotted": n_pts,
        "n_excluded_missing": excluded,
        "error_bar_type": "95% CI (OLS regression mean band)" if show_reg else "none",
        "palette_name": pal_name,
        "plotted_hex_colors": plotted_colors,
        "markers_used": markers_used,
        "linestyles_used": ["-"] if show_reg else [],
        "hatches_used": [],
        "has_redundant_encoding": len(set(markers_used)) >= len(series_labels) or len(series_labels) <= 1,
        "series_labels": series_labels,
        "colorbar": colorbar_info,
        "plotted_series_summaries": {
            "overall_regression": reg_stats,
            "by_group": series_summaries,
        },
        "statistical_annotation": reg_stats,
    }


def render_line_trend_ci(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    x_col = p_spec["x"]
    y_col = p_spec["y"]
    hue_col = p_spec.get("hue")
    err_type = p_spec.get("error_bar", "ci95")
    pal_name = p_spec.get("palette", "okabe_ito")

    # Detect if x is datetime or numeric
    dt_vals = [try_parse_datetime(r.get(x_col)) for r in rows]
    is_dt = sum(1 for d in dt_vals if d is not None) >= max(3, int(0.8 * len(rows)))

    grouped: Dict[str, Dict[Any, List[float]]] = {}
    excluded = 0
    for idx, r in enumerate(rows):
        yv, yst = parse_numeric_token(r.get(y_col))
        xv = dt_vals[idx] if is_dt else parse_numeric_token(r.get(x_col))[0]
        if yst != "ok" or yv is None or xv is None:
            excluded += 1
            continue
        g = "All" if not hue_col else (str(r.get(hue_col)).strip() if not is_missing(r.get(hue_col)) else None)
        if g is None:
            excluded += 1
            continue
        grouped.setdefault(g, {}).setdefault(xv, []).append(yv)

    series_names = sorted(grouped.keys())
    colors, red = _get_palette(pal_name, len(series_names))
    markers_used, linestyles_used = [], []
    summaries: Dict[str, Any] = {}
    err_label = "95% CI"
    n_plotted = 0

    for i, sname in enumerate(series_names):
        pts_map = grouped[sname]
        xs_sorted = sorted(pts_map.keys())
        centers, lows, highs, ns = [], [], [], []
        for xk in xs_sorted:
            arr = np.array(pts_map[xk], dtype=float)
            n_plotted += len(arr)
            d = compute_descriptive(arr, len(arr))
            el, eh, err_label = _resolve_error_bar(d, err_type)
            ctr = d["median"] if err_type.lower() == "iqr" else d["mean"]
            centers.append(ctr)
            lows.append(ctr - el)
            highs.append(ctr + eh)
            ns.append(len(arr))
        mk = red["markers"][i % len(red["markers"])]
        ls = red["linestyles"][i % len(red["linestyles"])]
        markers_used.append(mk)
        linestyles_used.append(str(ls))
        ax.plot(
            xs_sorted, centers,
            color=colors[i], marker=mk, linestyle=ls,
            linewidth=preset["data_linewidth_pt"],
            markersize=max(math.sqrt(preset["marker_size_pt"]) * 0.9, 3.5),
            label=f"{sname} (n={sum(ns)})",
            zorder=4,
        )
        if any(h > l for l, h in zip(lows, highs)):
            ax.fill_between(xs_sorted, lows, highs, color=colors[i], alpha=0.18, zorder=2)
        summaries[sname] = {
            "n_points": len(xs_sorted),
            "n_total_obs": sum(ns),
            "x_values": [x.isoformat() if is_dt else float(x) for x in xs_sorted],
            "centers": centers,
            "lows": lows,
            "highs": highs,
        }

    if is_dt:
        from matplotlib.ticker import MaxNLocator
        ax.xaxis.set_major_locator(MaxNLocator(5))
        for lbl in ax.get_xticklabels():
            lbl.set_rotation(30)
            lbl.set_horizontalalignment("right")
    ax.set_xlabel(_label_with_unit(p_spec.get("x_label", x_col), p_spec.get("x_unit")), fontsize=preset["font_axis_label_pt"])
    ax.set_ylabel(_label_with_unit(p_spec.get("y_label", y_col), p_spec.get("y_unit")), fontsize=preset["font_axis_label_pt"])
    ax.grid(True, linestyle="--", alpha=0.28, linewidth=0.5)
    ax.set_axisbelow(True)
    ax.legend(frameon=True, fontsize=preset["font_legend_pt"], framealpha=0.9, title=f"Ribbon: {err_label}", title_fontsize=max(preset["font_legend_pt"] - 0.5, 5.5))
    _despine(ax)

    return {
        "chart_type": "line_trend_ci",
        "x_col": x_col,
        "y_col": y_col,
        "hue_col": hue_col,
        "x_unit": p_spec.get("x_unit"),
        "y_unit": p_spec.get("y_unit"),
        "x_scale": "datetime" if is_dt else ax.get_xscale(),
        "y_scale": ax.get_yscale(),
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": False,
        "zero_baseline_enforced": False,
        "n_plotted": n_plotted,
        "n_excluded_missing": excluded,
        "error_bar_type": err_label,
        "palette_name": pal_name,
        "plotted_hex_colors": colors,
        "markers_used": markers_used,
        "linestyles_used": linestyles_used,
        "hatches_used": [],
        "has_redundant_encoding": True,
        "series_labels": series_names,
        "plotted_series_summaries": summaries,
        "statistical_annotation": {"ribbon_definition": err_label},
    }


def render_distribution_hist_kde(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    x_col = p_spec["x"]
    hue_col = p_spec.get("hue")
    pal_name = p_spec.get("palette", "okabe_ito")
    want_log = p_spec.get("x_scale") == "log"

    buckets: Dict[str, List[float]] = {}
    excluded = 0
    excluded_non_positive = 0
    for r in rows:
        xv, xst = parse_numeric_token(r.get(x_col))
        if xst != "ok" or xv is None:
            excluded += 1
            continue
        if want_log and xv <= 0:
            excluded_non_positive += 1
            continue
        g = "All" if not hue_col else (str(r.get(hue_col)).strip() if not is_missing(r.get(hue_col)) else None)
        if g is None:
            excluded += 1
            continue
        buckets.setdefault(g, []).append(xv)

    names = sorted(buckets.keys())
    colors, red = _get_palette(pal_name, len(names))
    linestyles_used = []
    summaries: Dict[str, Any] = {}
    n_plotted = 0

    for i, g in enumerate(names):
        arr = np.array(buckets[g], dtype=float)
        n_plotted += len(arr)
        desc = compute_descriptive(arr, len(arr))
        summaries[g] = desc
        bins = p_spec.get("bins", "auto")
        if want_log and len(arr) >= 2:
            bins = np.logspace(math.log10(float(np.min(arr))), math.log10(float(np.max(arr))), 24)
        ax.hist(arr, bins=bins, density=True, color=colors[i], alpha=0.32, edgecolor=colors[i], linewidth=0.6)
        ls = red["linestyles"][i % len(red["linestyles"])]
        linestyles_used.append(str(ls))
        if len(arr) >= 4 and float(np.std(arr)) > 0:
            try:
                kde = scipy_stats.gaussian_kde(arr)
                grid = np.linspace(float(np.min(arr)), float(np.max(arr)), 180)
                ax.plot(grid, kde(grid), color=colors[i], linestyle=ls, linewidth=preset["data_linewidth_pt"], label=f"{g} (n={len(arr)}, med={desc['median']:.2g})")
            except Exception:
                ax.axvline(desc["median"], color=colors[i], linestyle=ls, linewidth=1.2, label=f"{g} (n={len(arr)})")
        else:
            ax.axvline(desc["median"], color=colors[i], linestyle=ls, linewidth=1.2, label=f"{g} (n={len(arr)})")
        ax.axvline(desc["median"], color=colors[i], linestyle="--", linewidth=0.9, alpha=0.85)

    if want_log:
        ax.set_xscale("log")
    ax.set_xlabel(_label_with_unit(p_spec.get("x_label", x_col), p_spec.get("x_unit")), fontsize=preset["font_axis_label_pt"])
    ax.set_ylabel("Probability density", fontsize=preset["font_axis_label_pt"])
    ax.yaxis.grid(True, linestyle="--", alpha=0.28, linewidth=0.5)
    ax.set_axisbelow(True)
    ax.legend(frameon=True, fontsize=preset["font_legend_pt"], framealpha=0.9)
    _despine(ax)

    return {
        "chart_type": "distribution_hist_kde",
        "x_col": x_col,
        "y_col": "density",
        "hue_col": hue_col,
        "x_unit": p_spec.get("x_unit"),
        "y_unit": "density",
        "x_scale": ax.get_xscale(),
        "y_scale": "linear",
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": False,
        "zero_baseline_enforced": False,
        "n_plotted": n_plotted,
        "n_excluded_missing": excluded,
        "n_excluded_non_positive_for_log": excluded_non_positive,
        "error_bar_type": "none (dashed vertical line = median)",
        "palette_name": pal_name,
        "plotted_hex_colors": colors,
        "markers_used": [],
        "linestyles_used": linestyles_used,
        "hatches_used": [],
        "has_redundant_encoding": len(set(linestyles_used)) >= len(names) or len(names) <= 1,
        "series_labels": names,
        "plotted_series_summaries": summaries,
        "statistical_annotation": {"non_positive_excluded_for_log": excluded_non_positive},
    }


def render_correlation_heatmap(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    cols = p_spec["columns"]
    method = p_spec.get("method", "pearson").lower()
    cmap_name = p_spec.get("cmap", "RdBu_r")
    mask_upper = p_spec.get("mask_upper", False)

    cm = compute_correlation_matrix(rows, cols, method=method)
    r_arr = np.array([[np.nan if v is None else float(v) for v in row] for row in cm["r_matrix"]], dtype=float)
    p_arr = np.array([[np.nan if v is None else float(v) for v in row] for row in cm["p_matrix"]], dtype=float)
    k = len(cols)

    display = r_arr.copy()
    if mask_upper:
        for i in range(k):
            for j in range(i + 1, k):
                display[i, j] = np.nan

    im = ax.imshow(display, cmap=cmap_name, vmin=-1.0, vmax=1.0, aspect="equal")
    cb = ax.figure.colorbar(im, ax=ax, fraction=0.046, pad=0.03)
    cb_label = "Spearman rho" if method == "spearman" else "Pearson r"
    cb.set_label(cb_label, fontsize=preset["font_axis_label_pt"])
    cb.ax.tick_params(labelsize=preset["font_tick_pt"])

    short_labels = p_spec.get("column_labels") or cols
    ax.set_xticks(np.arange(k))
    ax.set_yticks(np.arange(k))
    ax.set_xticklabels(short_labels, rotation=38, ha="right", fontsize=max(preset["font_tick_pt"] - 0.5, 5.5))
    ax.set_yticklabels(short_labels, fontsize=max(preset["font_tick_pt"] - 0.5, 5.5))

    ann_fs = max(preset["font_annotation_pt"] - (1.0 if k >= 8 else 0.0), 5.0)
    for i in range(k):
        for j in range(k):
            if mask_upper and j > i:
                continue
            rv = r_arr[i, j]
            pv = p_arr[i, j]
            if not math.isfinite(rv):
                continue
            stars = "" if i == j else p_to_stars(pv)
            stars_txt = "" if stars in {"ns", "NA"} else f"\n{stars}"
            txt_col = "#FFFFFF" if abs(rv) >= 0.58 else "#111111"
            ax.text(j, i, f"{rv:.2f}{stars_txt}", ha="center", va="center", fontsize=ann_fs, color=txt_col)

    return {
        "chart_type": "correlation_heatmap",
        "x_col": ",".join(cols),
        "y_col": ",".join(cols),
        "x_unit": "dimensionless",
        "y_unit": "dimensionless",
        "x_scale": "categorical",
        "y_scale": "categorical",
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": False,
        "zero_baseline_enforced": False,
        "n_plotted": len(rows),
        "n_excluded_missing": 0,
        "error_bar_type": "none",
        "palette_name": cmap_name,
        "plotted_hex_colors": [],
        "markers_used": [],
        "linestyles_used": [],
        "hatches_used": [],
        "has_redundant_encoding": True,
        "series_labels": list(cols),
        "colorbar": {"cmap": cmap_name, "vmin": -1.0, "vmax": 1.0, "center": 0.0, "label": cb_label},
        "plotted_series_summaries": cm,
        "statistical_annotation": {"method": method, "significance_markers": "* p<0.05, ** p<0.01, *** p<0.001"},
    }


def render_residual_diagnostic(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    x_col = p_spec["x"]
    y_col = p_spec["y"]
    xs, ys = [], []
    excluded = 0
    for r in rows:
        xv, xst = parse_numeric_token(r.get(x_col))
        yv, yst = parse_numeric_token(r.get(y_col))
        if xst == "ok" and yst == "ok" and xv is not None and yv is not None:
            xs.append(xv)
            ys.append(yv)
        else:
            excluded += 1
    x_arr = np.array(xs, dtype=float)
    y_arr = np.array(ys, dtype=float)
    reg = run_bivariate_regression(rows, x_col, y_col)
    ols = reg["ols_linear"]
    y_pred = ols["intercept"] + ols["slope"] * x_arr
    resid = y_arr - y_pred

    colors, _ = _get_palette(p_spec.get("palette", "okabe_ito"), 2)
    ax.scatter(y_pred, resid, color=colors[0], s=max(preset["marker_size_pt"] * 0.7, 7.0), alpha=0.58, edgecolors="#FFFFFF", linewidths=0.3, rasterized=len(x_arr) > 2000)
    ax.axhline(0.0, color="#111111", linestyle="--", linewidth=0.9)

    # Binned mean trend line to inspect nonlinearity
    if len(y_pred) >= 12:
        order = np.argsort(y_pred)
        bins = np.array_split(order, min(8, len(y_pred) // 4))
        bx = [float(np.mean(y_pred[b])) for b in bins if len(b) > 0]
        by = [float(np.mean(resid[b])) for b in bins if len(b) > 0]
        ax.plot(bx, by, color=colors[1], linewidth=preset["data_linewidth_pt"], marker="s", markersize=3.5, label="Binned mean residual")
        ax.legend(frameon=True, fontsize=preset["font_legend_pt"], loc="upper right", framealpha=0.92)

    ymin_r, ymax_r = ax.get_ylim()
    ax.set_ylim(ymin_r, ymax_r + (ymax_r - ymin_r) * 0.16)
    ann = f"RMSE = {ols['rmse']:.3g}\nMAE = {ols['mae']:.3g}\nShapiro {format_p_value(ols.get('residual_shapiro_p'))}"
    ax.text(0.03, 0.97, ann, transform=ax.transAxes, ha="left", va="top", fontsize=preset["font_annotation_pt"], bbox={"boxstyle": "round,pad=0.25", "facecolor": "#FFFFFF", "edgecolor": "#CCCCCC", "alpha": 0.92}, zorder=6)
    ax.set_xlabel(_label_with_unit(f"Predicted {p_spec.get('y_label', y_col)}", p_spec.get("y_unit")), fontsize=preset["font_axis_label_pt"])
    ax.set_ylabel(_label_with_unit("Residual (observed - predicted)", p_spec.get("y_unit")), fontsize=preset["font_axis_label_pt"])
    ax.grid(True, linestyle="--", alpha=0.26, linewidth=0.5)
    _despine(ax)

    return {
        "chart_type": "residual_diagnostic",
        "x_col": x_col,
        "y_col": y_col,
        "x_unit": p_spec.get("y_unit"),
        "y_unit": p_spec.get("y_unit"),
        "x_scale": "linear",
        "y_scale": "linear",
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": False,
        "zero_baseline_enforced": True,
        "n_plotted": len(x_arr),
        "n_excluded_missing": excluded,
        "error_bar_type": "none",
        "palette_name": p_spec.get("palette", "okabe_ito"),
        "plotted_hex_colors": colors,
        "markers_used": ["o", "s"],
        "linestyles_used": ["--", "-"],
        "hatches_used": [],
        "has_redundant_encoding": True,
        "series_labels": ["Residuals", "Binned mean"],
        "plotted_series_summaries": {"ols_linear": ols},
        "statistical_annotation": ols,
    }


def render_stacked_composition(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    x_col = p_spec["x"]
    part_col = p_spec["part"]
    pal_name = p_spec.get("palette", "okabe_ito")

    counts: Dict[str, Dict[str, int]] = {}
    excluded = 0
    for r in rows:
        gx, px = r.get(x_col), r.get(part_col)
        if is_missing(gx) or is_missing(px):
            excluded += 1
            continue
        gs, ps = str(gx).strip(), str(px).strip()
        counts.setdefault(gs, {})
        counts[gs][ps] = counts[gs].get(ps, 0) + 1

    groups = sorted(counts.keys())
    parts = sorted({p for d in counts.values() for p in d.keys()})
    colors, red = _get_palette(pal_name, len(parts))
    hatches = red["hatches"]
    positions = np.arange(len(groups), dtype=float)
    bottoms = np.zeros(len(groups), dtype=float)
    summaries: Dict[str, Dict[str, float]] = {g: {} for g in groups}
    totals = [sum(counts[g].values()) for g in groups]

    hatches_used = []
    for j, part in enumerate(parts):
        pcts = np.array([100.0 * counts[g].get(part, 0) / max(totals[i], 1) for i, g in enumerate(groups)], dtype=float)
        ht = hatches[j % len(hatches)]
        hatches_used.append(ht)
        ax.bar(positions, pcts, bottom=bottoms, width=0.58, color=colors[j], edgecolor="#222222", linewidth=0.6, hatch=ht, label=part)
        for i, (g, pct) in enumerate(zip(groups, pcts)):
            summaries[g][part] = round(float(pct), 2)
            if pct >= 7.0:
                lum = 0.2126 * hex_to_rgb01(colors[j])[0] + 0.7152 * hex_to_rgb01(colors[j])[1] + 0.0722 * hex_to_rgb01(colors[j])[2]
                ax.text(positions[i], bottoms[i] + pct * 0.5, f"{pct:.1f}%", ha="center", va="center", fontsize=max(preset["font_annotation_pt"] - 0.5, 5.5), color="#FFFFFF" if lum < 0.45 else "#111111")
        bottoms += pcts

    ax.set_xticks(positions)
    ax.set_xticklabels([f"{g}\n(n={totals[i]})" for i, g in enumerate(groups)], fontsize=preset["font_tick_pt"])
    ax.set_ylim(0.0, 118.0)
    ax.set_yticks([0, 20, 40, 60, 80, 100])
    ax.set_xlabel(p_spec.get("x_label", x_col), fontsize=preset["font_axis_label_pt"])
    ax.set_ylabel("Composition (%)", fontsize=preset["font_axis_label_pt"])
    ax.legend(
        frameon=True,
        fontsize=max(preset["font_legend_pt"] - 0.5, 5.5),
        loc="upper center",
        ncol=min(len(parts), 3),
        columnspacing=0.8,
        handlelength=1.4,
        framealpha=0.92,
    )
    _despine(ax)

    return {
        "chart_type": "stacked_composition",
        "x_col": x_col,
        "y_col": part_col,
        "x_unit": "category",
        "y_unit": "%",
        "x_scale": "categorical",
        "y_scale": "linear",
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [0.0, 100.0],
        "zero_baseline_required": True,
        "zero_baseline_enforced": True,
        "n_plotted": int(sum(totals)),
        "n_excluded_missing": excluded,
        "error_bar_type": "none (100% normalized proportions)",
        "palette_name": pal_name,
        "plotted_hex_colors": colors,
        "markers_used": [],
        "linestyles_used": [],
        "hatches_used": hatches_used,
        "has_redundant_encoding": True,
        "series_labels": parts,
        "plotted_series_summaries": summaries,
        "statistical_annotation": {"group_totals": dict(zip(groups, totals))},
    }


def render_forest_effect(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    """Render a forest plot of standardized regression betas or custom effect items."""
    null_val = float(p_spec.get("null_value", 0.0))
    pal_name = p_spec.get("palette", "okabe_ito")
    colors, _ = _get_palette(pal_name, 2)

    items = p_spec.get("items")
    if not items:
        # Auto-compute standardized bivariate Pearson r + 95% Fisher-z CI against target y
        y_col = p_spec["y"]
        x_cols = p_spec["features"]
        items = []
        for xc in x_cols:
            reg = run_bivariate_regression(rows, xc, y_col)
            if reg.get("status") == "ok":
                pr = reg["pearson"]
                items.append(
                    {
                        "label": xc,
                        "estimate": pr["r"],
                        "ci_low": pr["ci95"][0],
                        "ci_high": pr["ci95"][1],
                        "p_value": pr["p_value"],
                    }
                )
        items.sort(key=lambda d: abs(d["estimate"]), reverse=True)

    y_pos = np.arange(len(items), dtype=float)[::-1]
    ax.axvline(null_val, color="#333333", linestyle="--", linewidth=0.9, zorder=1)
    for y, item in zip(y_pos, items):
        est = float(item["estimate"])
        lo = float(item["ci_low"])
        hi = float(item["ci_high"])
        sig = (lo > null_val) or (hi < null_val)
        col = colors[0] if sig else "#777777"
        ax.errorbar(
            est, y, xerr=[[max(0.0, est - lo)], [max(0.0, hi - est)]],
            fmt="o", color=col, ecolor=col, elinewidth=1.2, capsize=2.8,
            markersize=max(math.sqrt(preset["marker_size_pt"]), 4.0), zorder=3,
        )

    ax.set_yticks(y_pos)
    ax.set_yticklabels([str(it["label"]) for it in items], fontsize=preset["font_tick_pt"])
    ax.set_xlabel(_label_with_unit(p_spec.get("x_label", "Effect estimate (95% CI)"), p_spec.get("x_unit")), fontsize=preset["font_axis_label_pt"])
    ax.xaxis.grid(True, linestyle="--", alpha=0.28, linewidth=0.5)
    ax.set_axisbelow(True)
    _despine(ax)

    # Right-side text annotations inside slightly expanded xlim
    xl, xr = ax.get_xlim()
    span = max(xr - xl, 1e-6)
    ax.set_xlim(xl - span * 0.05, xr + span * 0.42)
    for y, item in zip(y_pos, items):
        txt = f"{item['estimate']:.2f} [{item['ci_low']:.2f}, {item['ci_high']:.2f}]"
        ax.text(xr + span * 0.04, y, txt, va="center", ha="left", fontsize=max(preset["font_annotation_pt"] - 0.5, 5.5), color="#222222")

    return {
        "chart_type": "forest_effect",
        "x_col": "effect_estimate",
        "y_col": ",".join(str(it["label"]) for it in items),
        "x_unit": p_spec.get("x_unit"),
        "y_unit": "predictor",
        "x_scale": "linear",
        "y_scale": "categorical",
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": False,
        "zero_baseline_enforced": True,
        "n_plotted": len(items),
        "n_excluded_missing": 0,
        "error_bar_type": "95% CI",
        "palette_name": pal_name,
        "plotted_hex_colors": [colors[0], "#777777"],
        "markers_used": ["o"],
        "linestyles_used": ["--"],
        "hatches_used": [],
        "has_redundant_encoding": True,
        "series_labels": [str(it["label"]) for it in items],
        "plotted_series_summaries": {"items": items, "null_value": null_val},
        "statistical_annotation": {"null_value": null_val, "error_bar_type": "95% CI"},
    }


def render_pca_biplot(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    """Standardized z-score PCA via NumPy SVD (no sklearn required)."""
    features = p_spec["features"]
    hue_col = p_spec.get("hue")
    pal_name = p_spec.get("palette", "okabe_ito")
    top_loadings = int(p_spec.get("top_loadings", 5))

    mat_rows = []
    hues = []
    excluded = 0
    for r in rows:
        vec = []
        ok = True
        for f in features:
            v, st = parse_numeric_token(r.get(f))
            if st != "ok" or v is None:
                ok = False
                break
            vec.append(v)
        h = "All" if not hue_col else (str(r.get(hue_col)).strip() if not is_missing(r.get(hue_col)) else None)
        if not ok or h is None:
            excluded += 1
            continue
        mat_rows.append(vec)
        hues.append(h)

    X = np.array(mat_rows, dtype=float)
    means = np.mean(X, axis=0)
    stds = np.std(X, axis=0, ddof=1)
    stds = np.where(stds > 0, stds, 1.0)
    Z = (X - means) / stds

    U, S, Vt = np.linalg.svd(Z, full_matrices=False)
    var_exp = (S ** 2) / np.sum(S ** 2)
    scores = U[:, :2] * S[:2]
    loadings = Vt[:2, :].T  # shape (n_features, 2)

    groups = sorted(set(hues))
    colors, red = _get_palette(pal_name, len(groups))
    markers_used = []
    group_centroids: Dict[str, Any] = {}

    for i, g in enumerate(groups):
        idx = [k for k, hv in enumerate(hues) if hv == g]
        gx, gy = scores[idx, 0], scores[idx, 1]
        mk = red["markers"][i % len(red["markers"])]
        markers_used.append(mk)
        ax.scatter(
            gx, gy, color=colors[i], marker=mk,
            s=max(preset["marker_size_pt"] * 0.85, 8.0), alpha=0.72,
            edgecolors="#FFFFFF", linewidths=0.35, label=f"{g} (n={len(idx)})",
            rasterized=len(X) > 2000, zorder=3,
        )
        group_centroids[g] = {"n": len(idx), "pc1_mean": float(np.mean(gx)), "pc2_mean": float(np.mean(gy))}

    # Plot top feature loading arrows scaled to score range
    if top_loadings > 0:
        scale = 0.65 * min(float(np.max(np.abs(scores[:, 0]))), float(np.max(np.abs(scores[:, 1]))))
        norms = np.linalg.norm(loadings, axis=1)
        top_idx = np.argsort(norms)[::-1][:top_loadings]
        for fi in top_idx:
            lx, ly = loadings[fi, 0] * scale, loadings[fi, 1] * scale
            ax.annotate(
                "", xy=(lx, ly), xytext=(0.0, 0.0),
                arrowprops={"arrowstyle": "->", "color": "#222222", "lw": 0.9, "alpha": 0.8},
                zorder=5,
            )
            ax.text(lx * 1.12, ly * 1.12, features[fi], fontsize=max(preset["font_annotation_pt"] - 0.5, 5.5), color="#111111", ha="center", va="center", zorder=6)

    ax.axhline(0.0, color="#AAAAAA", linestyle=":", linewidth=0.6)
    ax.axvline(0.0, color="#AAAAAA", linestyle=":", linewidth=0.6)
    ax.set_xlabel(f"PC1 ({var_exp[0]*100:.1f}% variance explained)", fontsize=preset["font_axis_label_pt"])
    ax.set_ylabel(f"PC2 ({var_exp[1]*100:.1f}% variance explained)", fontsize=preset["font_axis_label_pt"])
    ax.legend(frameon=True, fontsize=preset["font_legend_pt"], framealpha=0.9)
    _despine(ax)

    return {
        "chart_type": "pca_biplot",
        "x_col": "PC1",
        "y_col": "PC2",
        "hue_col": hue_col,
        "x_unit": "% variance",
        "y_unit": "% variance",
        "x_scale": "linear",
        "y_scale": "linear",
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": False,
        "zero_baseline_enforced": True,
        "n_plotted": len(X),
        "n_excluded_missing": excluded,
        "error_bar_type": "none (z-score standardized PCA)",
        "palette_name": pal_name,
        "plotted_hex_colors": colors,
        "markers_used": markers_used,
        "linestyles_used": [],
        "hatches_used": [],
        "has_redundant_encoding": len(set(markers_used)) >= len(groups) or len(groups) <= 1,
        "series_labels": groups,
        "plotted_series_summaries": {
            "pc1_var_explained": float(var_exp[0]),
            "pc2_var_explained": float(var_exp[1]),
            "features": list(features),
            "group_centroids": group_centroids,
        },
        "statistical_annotation": {
            "standardization": "z-score (mean=0, sd=1 per feature)",
            "cumulative_pc1_pc2_variance": round(float(var_exp[0] + var_exp[1]), 4),
        },
    }


def render_horizontal_ranking(
    ax: Any,
    rows: List[Dict[str, Any]],
    p_spec: Dict[str, Any],
    preset: Dict[str, Any],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    cat_col = p_spec["category"]
    val_col = p_spec["value"]
    agg = p_spec.get("agg", "mean").lower()
    top_k = int(p_spec.get("top_k", 12))
    pal_name = p_spec.get("palette", "okabe_ito")

    buckets: Dict[str, List[float]] = {}
    excluded = 0
    for r in rows:
        cg = r.get(cat_col)
        vv, vst = parse_numeric_token(r.get(val_col))
        if is_missing(cg) or vst != "ok" or vv is None:
            excluded += 1
            continue
        buckets.setdefault(str(cg).strip(), []).append(vv)

    scored = []
    for k, vs in buckets.items():
        arr = np.array(vs, dtype=float)
        val = float(np.sum(arr)) if agg == "sum" else (float(np.median(arr)) if agg == "median" else float(np.mean(arr)))
        scored.append((k, val, len(arr)))
    scored.sort(key=lambda t: t[1], reverse=True)

    other_count = 0
    if len(scored) > top_k:
        tail = scored[top_k:]
        other_count = len(tail)
        tail_val = sum(t[1] for t in tail) if agg == "sum" else float(np.mean([t[1] for t in tail]))
        tail_n = sum(t[2] for t in tail)
        scored = scored[:top_k] + [(f"Other ({other_count} categories)", tail_val, tail_n)]

    labels = [t[0] for t in scored][::-1]
    vals = [t[1] for t in scored][::-1]
    ns = [t[2] for t in scored][::-1]
    y_pos = np.arange(len(labels), dtype=float)

    colors, _ = _get_palette(pal_name, 1)
    ax.barh(y_pos, vals, height=0.62, color=colors[0], alpha=0.82, edgecolor="#222222", linewidth=0.6)
    ax.axvline(0.0, color="#222222", linewidth=0.7)

    max_v = max(vals) if vals else 1.0
    min_v = min(0.0, min(vals) if vals else 0.0)
    span = max(max_v - min_v, 1e-6)
    ax.set_xlim(min_v, max_v + span * 0.2)
    for y, v in zip(y_pos, vals):
        ax.text(v + span * 0.02, y, f"{v:.3g}", va="center", ha="left", fontsize=max(preset["font_annotation_pt"] - 0.5, 5.5))

    ax.set_yticks(y_pos)
    ax.set_yticklabels([f"{lb} (n={n})" for lb, n in zip(labels, ns)], fontsize=preset["font_tick_pt"])
    xl_txt = _label_with_unit(p_spec.get("x_label", f"{agg.title()} of {val_col}"), p_spec.get("x_unit"))
    if len(xl_txt) > 24:
        xl_txt = textwrap.fill(xl_txt, width=22)
    ax.set_xlabel(xl_txt, fontsize=preset["font_axis_label_pt"])
    ax.xaxis.grid(True, linestyle="--", alpha=0.28, linewidth=0.5)
    ax.set_axisbelow(True)
    _despine(ax)

    xl = ax.get_xlim()
    return {
        "chart_type": "horizontal_ranking",
        "x_col": val_col,
        "y_col": cat_col,
        "x_unit": p_spec.get("x_unit"),
        "y_unit": "category",
        "x_scale": "linear",
        "y_scale": "categorical",
        "xlim": [float(v) for v in xl],
        "ylim": [float(v) for v in ax.get_ylim()],
        "zero_baseline_required": True,
        "zero_baseline_enforced": bool(xl[0] <= 0.0 <= xl[1]),
        "n_plotted": int(sum(ns)),
        "n_excluded_missing": excluded,
        "error_bar_type": "none",
        "palette_name": pal_name,
        "plotted_hex_colors": colors,
        "markers_used": [],
        "linestyles_used": [],
        "hatches_used": [],
        "has_redundant_encoding": True,
        "series_labels": labels,
        "plotted_series_summaries": {lb: {"value": v, "n": n} for lb, v, n in zip(labels, vals, ns)},
        "statistical_annotation": {"aggregation": agg, "aggregated_tail_categories": other_count},
    }


PANEL_RENDERERS = {
    "box_violin_strip": render_box_violin_strip,
    "grouped_bar_with_points": render_grouped_bar_with_points,
    "scatter_regression": render_scatter_regression,
    "line_trend_ci": render_line_trend_ci,
    "distribution_hist_kde": render_distribution_hist_kde,
    "correlation_heatmap": render_correlation_heatmap,
    "residual_diagnostic": render_residual_diagnostic,
    "stacked_composition": render_stacked_composition,
    "forest_effect": render_forest_effect,
    "pca_biplot": render_pca_biplot,
    "horizontal_ranking": render_horizontal_ranking,
}


# ---------------------------------------------------------------------------
# Caption & Standalone Script Generators
# ---------------------------------------------------------------------------

def build_standalone_caption(
    spec: Dict[str, Any],
    panel_provs: List[Dict[str, Any]],
    preset: Dict[str, Any],
    source_meta: Dict[str, Any],
) -> str:
    title = spec.get("title", "Scientific Data Visualization")
    fig_id = spec.get("figure_id", "figure_1")
    style = preset.get("panel_label_style", "lower_bold")
    data_note = spec.get("data_note", "")
    lines = [
        f"# Figure Caption ({fig_id})",
        "",
        f"**{title}.** ",
    ]
    panel_sentences = []
    for idx, p in enumerate(panel_provs):
        tag = _format_panel_tag(idx, style)
        p_title = p.get("panel_title") or p.get("chart_type")
        ct = p["chart_type"]
        n_plt = p.get("n_plotted", 0)
        n_exc = p.get("n_excluded_missing", 0)
        err = p.get("error_bar_type", "none")
        sent = f"**({tag})** {p_title} (`{ct}`, n = {n_plt}"
        if n_exc > 0:
            sent += f"; {n_exc} missing/non-numeric observations excluded"
        sent += "). "
        if p.get("x_unit") or p.get("y_unit"):
            sent += f"Axes: {p.get('x_col')} [{p.get('x_unit') or 'dimensionless'}] vs {p.get('y_col')} [{p.get('y_unit') or 'dimensionless'}]. "
        if err and err != "none":
            sent += f"Uncertainty/summary encoding: {err}. "
        sa = p.get("statistical_annotation") or {}
        if isinstance(sa, dict) and sa.get("omnibus"):
            ot = sa["omnibus"]
            mtc = sa.get("multiple_testing_correction", "")
            sent += f"Omnibus test: {ot.get('primary_test')} ({ot.get('primary_p_formatted')}, {ot.get('stars')}); pairwise adjustment: {mtc}. "
        elif isinstance(sa, dict) and sa.get("pearson"):
            pr = sa["pearson"]
            sr = sa["spearman"]
            ols = sa["ols_linear"]
            sent += f"Association: Pearson r = {pr['r']:.3f} ({pr['p_formatted']}), Spearman rho = {sr['rho']:.3f}, OLS R^2 = {ols['r2']:.3f}. "
        panel_sentences.append(sent.strip())

    lines[-1] += " ".join(panel_sentences)
    lines.append("")
    lines.append("## Verification & Export Metadata")
    lines.append(f"- **Source file**: `{source_meta.get('path')}` (SHA-256: `{source_meta.get('sha256', '')[:16]}...`)")
    if source_meta.get("sql"):
        lines.append(f"- **SQL query**: `{source_meta.get('sql')}`")
    lines.append(
        f"- **Export preset**: `{spec.get('journal_preset', 'nature_double')}` "
        f"({preset['width_mm']:.1f} mm wide, {preset['dpi']} DPI PNG + editable SVG + TrueType PDF)"
    )
    lines.append("- **Accessibility**: Colorblind-safe palette with redundant shape/linestyle/hatch encoding and verified grayscale contrast.")
    if data_note:
        lines.append(f"- **Data & anomaly disclosure**: {data_note}")
    lines.append("")
    return "\n".join(lines)


def write_reproducible_script(
    out_path: Path,
    spec_copy_path: Path,
    out_dir: Path,
) -> Path:
    """Write a standalone reproducible Python runner for the exact figure."""
    script_text = f'''#!/usr/bin/env python3
"""Standalone deterministic reproduction script for {spec_copy_path.stem}.

Re-runs the exact declarative figure specification using chart_engine.py.
"""

from pathlib import Path
import subprocess
import sys

SPEC_PATH = Path(r"{spec_copy_path.resolve()}")
OUT_DIR = Path(r"{out_dir.resolve()}")
ENGINE_PATH = Path(r"{(SKILL_ROOT / 'scripts' / 'chart_engine.py').resolve()}")


def main() -> None:
    cmd = [sys.executable, str(ENGINE_PATH), "--spec", str(SPEC_PATH), "--out-dir", str(OUT_DIR)]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
'''
    out_path.write_text(script_text, encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# Main Figure Builder
# ---------------------------------------------------------------------------

def build_figure(spec: Dict[str, Any], out_dir: Path, data_override: Optional[Path] = None) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    fig_id = spec.get("figure_id", "figure_1")
    seed = int(spec.get("seed", 42))
    rng = np.random.default_rng(seed)

    # Load preset
    presets_cfg = load_config("journal_presets.json")["presets"]
    preset_name = spec.get("journal_preset", "nature_double")
    if preset_name not in presets_cfg:
        preset_name = "nature_double"
    preset = dict(presets_cfg[preset_name])
    if "dpi" in spec:
        preset["dpi"] = max(int(spec["dpi"]), 300)

    # Load primary data table
    data_path = data_override or Path(spec["data_path"])
    tbl: TableData = load_table(data_path, table=spec.get("table"), sql=spec.get("sql"))

    # Check if CJK font is needed across spec labels or data
    spec_text = json.dumps(spec, ensure_ascii=False)
    sample_text = " ".join(str(c) for c in tbl.columns) + " " + " ".join(
        str(v) for r in tbl.rows[:30] for v in r.values() if v is not None
    )
    need_cjk = contains_cjk(spec_text) or contains_cjk(sample_text)
    font_report = configure_matplotlib_fonts(require_cjk=need_cjk)

    import matplotlib.pyplot as plt

    plt.rcParams["axes.linewidth"] = preset["axis_linewidth_pt"]
    plt.rcParams["xtick.major.width"] = preset["axis_linewidth_pt"]
    plt.rcParams["ytick.major.width"] = preset["axis_linewidth_pt"]
    plt.rcParams["xtick.labelsize"] = preset["font_tick_pt"]
    plt.rcParams["ytick.labelsize"] = preset["font_tick_pt"]

    panels = spec.get("panels", [])
    if not panels:
        raise ValueError("figure_spec.json must contain a non-empty 'panels' list.")
    layout = spec.get("layout", {})
    nrows = int(layout.get("nrows", 1 if len(panels) <= 2 else math.ceil(len(panels) / 2)))
    ncols = int(layout.get("ncols", len(panels) if len(panels) <= 2 else 2))

    width_mm = float(spec.get("width_mm", preset["width_mm"]))
    if "height_mm" in spec:
        height_mm = float(spec["height_mm"])
    else:
        base_ratio = float(preset["default_aspect_ratio"])
        height_mm = min(preset["max_height_mm"], width_mm * base_ratio * (nrows / max(ncols * 0.5, 1.0)) if nrows > 1 else width_mm * base_ratio)
        height_mm = max(height_mm, 65.0 * nrows)

    fig, axes = plt.subplots(
        nrows=nrows,
        ncols=ncols,
        figsize=(width_mm / MM_PER_INCH, height_mm / MM_PER_INCH),
        squeeze=False,
        constrained_layout=True,
    )
    fig.get_layout_engine().set(w_pad=0.08, h_pad=0.08, wspace=0.07, hspace=0.10)
    flat_axes = [axes[r, c] for r in range(nrows) for c in range(ncols)]

    panel_width_mm = width_mm / max(ncols, 1)
    max_title_chars = max(18, int(panel_width_mm / (preset["font_title_pt"] * 0.34)))

    panel_provs: List[Dict[str, Any]] = []
    for idx, p_spec in enumerate(panels):
        if idx >= len(flat_axes):
            break
        ax = flat_axes[idx]
        ctype = p_spec["chart_type"]
        if ctype not in PANEL_RENDERERS:
            raise ValueError(f"Unsupported chart_type '{ctype}'. Supported: {sorted(PANEL_RENDERERS.keys())}")

        # Allow per-panel data override if specified
        p_rows = tbl.rows
        if p_spec.get("data_path"):
            p_tbl = load_table(p_spec["data_path"], table=p_spec.get("table"), sql=p_spec.get("sql"))
            p_rows = p_tbl.rows

        prov = PANEL_RENDERERS[ctype](ax, p_rows, p_spec, preset, rng)
        prov["panel_index"] = idx
        prov["panel_tag"] = _format_panel_tag(idx, preset["panel_label_style"])
        prov["panel_title"] = p_spec.get("title", "")

        if p_spec.get("title"):
            raw_title = str(p_spec["title"])
            eff_chars = max(14, max_title_chars - (8 if ctype == "horizontal_ranking" and ncols >= 3 else 0))
            wrapped_title = textwrap.fill(raw_title, width=eff_chars) if len(raw_title) > eff_chars else raw_title
            ax.set_title(wrapped_title, fontsize=preset["font_title_pt"], fontweight="semibold", pad=7)

        if len(panels) > 1 or spec.get("show_panel_labels", False):
            tag = prov["panel_tag"]
            ax.text(
                -0.14, 1.07, tag,
                transform=ax.transAxes,
                fontsize=preset["font_panel_label_pt"],
                fontweight="bold",
                va="bottom",
                ha="left",
                color="#111111",
            )

        # Palette accessibility audit per panel
        prov["palette_accessibility"] = audit_palette_accessibility(
            prov.get("plotted_hex_colors", []),
            has_redundant_encoding=bool(prov.get("has_redundant_encoding", False)),
        )
        panel_provs.append(prov)

    # Hide unused grid slots
    for j in range(len(panels), len(flat_axes)):
        flat_axes[j].set_visible(False)

    if spec.get("suptitle"):
        fig.suptitle(spec["suptitle"], fontsize=preset["font_title_pt"] + 1.0, fontweight="bold")

    # Export SVG, PDF, PNG
    exported_files: Dict[str, Dict[str, Any]] = {}
    for fmt in ("svg", "pdf", "png"):
        out_file = out_dir / f"{fig_id}.{fmt}"
        save_kwargs: Dict[str, Any] = {"format": fmt, "facecolor": "#FFFFFF"}
        if fmt == "png":
            save_kwargs["dpi"] = preset["dpi"]
        fig.savefig(out_file, **save_kwargs)
        exported_files[fmt] = {
            "path": str(out_file.resolve()),
            "size_bytes": out_file.stat().st_size,
            "sha256": sha256_file(out_file),
        }
    plt.close(fig)

    # Save exact frozen spec copy + standalone reproducible runner + standalone caption
    spec_copy_path = out_dir / f"{fig_id}_spec.json"
    frozen_spec = dict(spec)
    frozen_spec["data_path"] = str(Path(data_path).resolve())
    write_json(spec_copy_path, frozen_spec)

    repro_path = write_reproducible_script(out_dir / f"{fig_id}_reproduce.py", spec_copy_path, out_dir)
    caption_text = build_standalone_caption(spec, panel_provs, preset, tbl.source_meta)
    caption_path = out_dir / f"{fig_id}_caption.md"
    caption_path.write_text(caption_text, encoding="utf-8")

    provenance = {
        "schema_version": "1.0.0",
        "figure_id": fig_id,
        "title": spec.get("title", ""),
        "seed": seed,
        "journal_preset": preset_name,
        "preset_details": preset,
        "canvas_mm": {"width_mm": width_mm, "height_mm": round(height_mm, 2)},
        "source_meta": tbl.source_meta,
        "font_report": font_report,
        "exported_files": exported_files,
        "reproducible_script": str(repro_path.resolve()),
        "frozen_spec_path": str(spec_copy_path.resolve()),
        "caption_path": str(caption_path.resolve()),
        "panels": panel_provs,
    }
    prov_path = out_dir / f"{fig_id}_provenance.json"
    write_json(prov_path, provenance)

    print(f"=== FIGURE BUILT: {fig_id} ===")
    print(f"Canvas : {width_mm:.1f} x {height_mm:.1f} mm | Preset: {preset_name} | DPI: {preset['dpi']}")
    print(f"Panels : {len(panel_provs)} ({', '.join(p['chart_type'] for p in panel_provs)})")
    for fmt, info in exported_files.items():
        print(f"  [{fmt.upper()}] {info['path']} ({info['size_bytes']} bytes)")
    print(f"  [PY ] {repro_path}")
    print(f"  [MD ] {caption_path}")
    print(f"  [PRV] {prov_path}")
    return provenance


def main() -> None:
    parser = argparse.ArgumentParser(description="Build publication-grade scientific figures from declarative JSON spec.")
    parser.add_argument("--spec", type=Path, required=True, help="Path to figure_spec.json")
    parser.add_argument("--data", type=Path, default=None, help="Optional override for data_path")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for SVG/PDF/PNG/code/caption/provenance")
    args = parser.parse_args()

    spec = read_json(args.spec)
    build_figure(spec, args.out_dir, data_override=args.data)


if __name__ == "__main__":
    main()
