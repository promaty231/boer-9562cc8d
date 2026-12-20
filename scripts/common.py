#!/usr/bin/env python3
"""Shared utilities for the scientific-data-visualization Skill.

Provides deterministic I/O, SHA-256 hashing, universal tabular/SQLite loading,
missing/mixed-token parsing, CJK font discovery, perceptual CVD/grayscale
color auditing, and statistical formatting helpers.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import math
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

SKILL_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = SKILL_ROOT / "configs"

MISSING_TOKENS = {
    "",
    "na",
    "n/a",
    "nan",
    "null",
    "none",
    "nil",
    "--",
    "-",
    "?",
    "missing",
    "unknown",
    "缺失",
    "无",
}

NUMERIC_CLEAN_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
NUMERIC_COMMA_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
MIXED_NUMERIC_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([%a-zA-Z\u00b0\u00b5\u03bc\u4e00-\u9fff/]+)\s*$")
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")

DATE_PATTERNS = [
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m",
]


@dataclass
class TableData:
    columns: List[str]
    rows: List[Dict[str, Any]]
    source_meta: Dict[str, Any]


def sha256_file(path: Path | str) -> str:
    p = Path(path)
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_config(filename: str) -> Dict[str, Any]:
    path = CONFIG_DIR / filename
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def sanitize_json(obj: Any) -> Any:
    """Recursively convert numpy types and replace non-finite floats with None."""
    if isinstance(obj, dict):
        return {str(k): sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_json(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        val = float(obj)
        if not math.isfinite(val):
            return None
        return val
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, np.ndarray):
        return sanitize_json(obj.tolist())
    if isinstance(obj, Path):
        return str(obj)
    return obj


def write_json(path: Path | str, data: Any, indent: int = 2) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = sanitize_json(data)
    text = json.dumps(clean, ensure_ascii=False, indent=indent, allow_nan=False)
    p.write_text(text + "\n", encoding="utf-8")
    return p


def read_json(path: Path | str) -> Any:
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)


def is_missing(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, (float, np.floating)):
        return math.isnan(float(val))
    s = str(val).strip()
    return s.lower() in MISSING_TOKENS


def parse_numeric_token(val: Any) -> Tuple[Optional[float], str]:
    """Return (float_value_or_None, status) where status in {'ok','missing','mixed','non_numeric'}."""
    if val is None:
        return None, "missing"
    if isinstance(val, bool):
        return None, "non_numeric"
    if isinstance(val, (int, float, np.integer, np.floating)):
        f = float(val)
        if not math.isfinite(f):
            return None, "missing"
        return f, "ok"
    s = str(val).strip()
    if s.lower() in MISSING_TOKENS:
        return None, "missing"
    if NUMERIC_CLEAN_RE.match(s):
        return float(s), "ok"
    if NUMERIC_COMMA_RE.match(s):
        return float(s.replace(",", "")), "ok"
    m = MIXED_NUMERIC_RE.match(s)
    if m:
        return None, "mixed"
    return None, "non_numeric"


def extract_mixed_numeric(val: Any) -> Tuple[Optional[float], Optional[str]]:
    """Extract (number, unit_suffix) from mixed strings like '12.5 MPa' or '45%'."""
    if val is None:
        return None, None
    s = str(val).strip()
    m = MIXED_NUMERIC_RE.match(s)
    if m:
        return float(m.group(1)), m.group(2)
    return None, None


def try_parse_datetime(val: Any) -> Optional[dt.datetime]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in MISSING_TOKENS:
        return None
    for fmt in DATE_PATTERNS:
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def contains_cjk(text: Any) -> bool:
    return bool(CJK_RE.search(str(text)))


def detect_encoding(path: Path) -> str:
    raw = path.read_bytes()[:65536]
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "utf-8"


def detect_delimiter(sample: str, default: str = ",") -> str:
    lines = [ln for ln in sample.splitlines()[:20] if ln.strip()]
    if not lines:
        return default
    candidates = [",", "\t", ";", "|"]
    best = default
    best_score = -1.0
    for delim in candidates:
        counts = [ln.count(delim) for ln in lines]
        if max(counts) == 0:
            continue
        consistency = 1.0 / (1.0 + float(np.std(counts)))
        score = float(np.mean(counts)) * consistency
        if score > best_score:
            best_score = score
            best = delim
    return best


def list_sqlite_tables(path: Path | str) -> List[Dict[str, Any]]:
    conn = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT name, type, sql FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
            "ORDER BY type, name"
        )
        items = []
        for name, obj_type, ddl in cur.fetchall():
            cur.execute(f'PRAGMA table_info("{name}")')
            cols = [
                {
                    "cid": r[0],
                    "name": r[1],
                    "type": r[2],
                    "notnull": bool(r[3]),
                    "default": r[4],
                    "pk": bool(r[5]),
                }
                for r in cur.fetchall()
            ]
            try:
                cur.execute(f'SELECT COUNT(*) FROM "{name}"')
                n_rows = int(cur.fetchone()[0])
            except sqlite3.Error:
                n_rows = -1
            items.append(
                {
                    "name": name,
                    "type": obj_type,
                    "row_count": n_rows,
                    "columns": cols,
                    "ddl": ddl,
                }
            )
        return items
    finally:
        conn.close()


def load_table(
    path: Path | str,
    table: Optional[str] = None,
    sql: Optional[str] = None,
    encoding: Optional[str] = None,
    delimiter: Optional[str] = None,
) -> TableData:
    """Load CSV/TSV/JSON/JSONL/SQLite into a uniform TableData with SHA-256 metadata."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Data source not found: {p}")
    ext = p.suffix.lower()
    digest = sha256_file(p)

    if ext in {".sqlite", ".sqlite3", ".db"}:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            executed_sql = sql
            chosen_table = table
            if not executed_sql:
                if not chosen_table:
                    tables = list_sqlite_tables(p)
                    if not tables:
                        raise ValueError(f"SQLite database has no user tables: {p}")
                    chosen_table = tables[0]["name"]
                executed_sql = f'SELECT * FROM "{chosen_table}"'
            cur.execute(executed_sql)
            fetched = cur.fetchall()
            columns = [d[0] for d in (cur.description or [])]
            rows = [{col: row[col] for col in columns} for row in fetched]
            meta = {
                "path": str(p.resolve()),
                "format": "sqlite",
                "sha256": digest,
                "table": chosen_table,
                "sql": executed_sql,
                "raw_row_count": len(rows),
                "raw_col_count": len(columns),
            }
            return TableData(columns=columns, rows=rows, source_meta=meta)
        finally:
            conn.close()

    if ext in {".json", ".jsonl"}:
        enc = encoding or detect_encoding(p)
        text = p.read_text(encoding=enc)
        if ext == ".jsonl":
            records = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
        else:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                records = parsed
            elif isinstance(parsed, dict):
                # Support {"data": [...]} or columnar {"col": [...]}
                if "data" in parsed and isinstance(parsed["data"], list):
                    records = parsed["data"]
                elif "rows" in parsed and isinstance(parsed["rows"], list):
                    records = parsed["rows"]
                elif all(isinstance(v, list) for v in parsed.values()) and parsed:
                    cols = list(parsed.keys())
                    n = len(next(iter(parsed.values())))
                    records = [{c: parsed[c][i] if i < len(parsed[c]) else None for c in cols} for i in range(n)]
                else:
                    records = [parsed]
            else:
                raise ValueError(f"Unsupported JSON tabular structure in {p}")
        columns: List[str] = []
        seen = set()
        for rec in records:
            if isinstance(rec, dict):
                for k in rec.keys():
                    if k not in seen:
                        seen.add(k)
                        columns.append(str(k))
        rows = [{c: rec.get(c, None) for c in columns} for rec in records if isinstance(rec, dict)]
        meta = {
            "path": str(p.resolve()),
            "format": ext.lstrip("."),
            "sha256": digest,
            "encoding": enc,
            "raw_row_count": len(rows),
            "raw_col_count": len(columns),
        }
        return TableData(columns=columns, rows=rows, source_meta=meta)

    # Default: delimited text (CSV/TSV/TXT)
    enc = encoding or detect_encoding(p)
    text = p.read_text(encoding=enc)
    delim = delimiter or ("\t" if ext == ".tsv" else detect_delimiter(text))
    reader = csv.DictReader(text.splitlines(), delimiter=delim)
    raw_cols = [c.strip() if c is not None else "" for c in (reader.fieldnames or [])]
    # Deduplicate blank or repeated headers safely
    columns = []
    col_counts: Dict[str, int] = {}
    for idx, c in enumerate(raw_cols):
        base = c if c else f"unnamed_col_{idx}"
        if base in col_counts:
            col_counts[base] += 1
            columns.append(f"{base}_{col_counts[base]}")
        else:
            col_counts[base] = 0
            columns.append(base)
    rows = []
    for raw_row in reader:
        row: Dict[str, Any] = {}
        for orig, clean_name in zip(reader.fieldnames or [], columns):
            row[clean_name] = raw_row.get(orig, "")
        rows.append(row)
    meta = {
        "path": str(p.resolve()),
        "format": ext.lstrip(".") or "csv",
        "sha256": digest,
        "encoding": enc,
        "delimiter": delim,
        "raw_row_count": len(rows),
        "raw_col_count": len(columns),
    }
    return TableData(columns=columns, rows=rows, source_meta=meta)


def save_csv(path: Path | str, columns: Sequence[str], rows: Sequence[Dict[str, Any]]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            out_r = {}
            for c in columns:
                v = r.get(c, "")
                out_r[c] = "" if v is None else v
            writer.writerow(out_r)
    return p


# ---------------------------------------------------------------------------
# Matplotlib & CJK Font Configuration
# ---------------------------------------------------------------------------

CJK_FONT_CANDIDATES = [
    "Noto Sans CJK SC",
    "Noto Sans SC",
    "Source Han Sans SC",
    "Source Han Sans CN",
    "WenQuanYi Micro Hei",
    "WenQuanYi Zen Hei",
    "Microsoft YaHei",
    "SimHei",
    "PingFang SC",
    "Heiti SC",
    "Hiragino Sans GB",
    "Droid Sans Fallback",
    "Arial Unicode MS",
]

LATIN_FONT_CANDIDATES = [
    "DejaVu Sans",
    "Arial",
    "Helvetica",
    "Liberation Sans",
    "Calibri",
]


def configure_matplotlib_fonts(require_cjk: bool = False) -> Dict[str, Any]:
    """Configure Matplotlib for editable SVG, TrueType PDF, and CJK fallback."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    available = {f.name for f in font_manager.fontManager.ttflist}
    found_cjk = [name for name in CJK_FONT_CANDIDATES if name in available]
    found_latin = [name for name in LATIN_FONT_CANDIDATES if name in available]

    if require_cjk and found_cjk:
        sans_order = found_cjk[:2] + found_latin[:2] + ["DejaVu Sans"]
    else:
        sans_order = found_latin[:2] + found_cjk[:2] + ["DejaVu Sans"]

    # Deduplicate preserving order
    dedup: List[str] = []
    for name in sans_order:
        if name not in dedup:
            dedup.append(name)

    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = dedup
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["svg.fonttype"] = "none"
    plt.rcParams["pdf.fonttype"] = 42
    plt.rcParams["ps.fonttype"] = 42

    warning = None
    if require_cjk and not found_cjk:
        warning = (
            "CJK characters detected in labels/captions, but no CJK system font "
            "was discovered in Matplotlib fontManager. Text may render fallback glyphs."
        )

    return {
        "require_cjk": require_cjk,
        "cjk_font_found": bool(found_cjk),
        "available_cjk_fonts": found_cjk[:5],
        "selected_sans_serif": dedup,
        "svg_fonttype": "none",
        "pdf_fonttype": 42,
        "cjk_warning": warning,
    }


# ---------------------------------------------------------------------------
# Perceptual Color Math: CIE Lab, Grayscale BT.709, Machado (2009) CVD
# ---------------------------------------------------------------------------

# Machado, Oliveira & Fernandes (2009) severity=1.0 sRGB linear approximation matrices
CVD_MATRICES = {
    "protanopia": np.array(
        [
            [0.152286, 1.052583, -0.204868],
            [0.114503, 0.786281, 0.099216],
            [-0.003882, -0.048116, 1.051998],
        ],
        dtype=float,
    ),
    "deuteranopia": np.array(
        [
            [0.367322, 0.860646, -0.227968],
            [0.280085, 0.672501, 0.047413],
            [-0.011820, 0.042940, 0.968881],
        ],
        dtype=float,
    ),
    "tritanopia": np.array(
        [
            [1.255528, -0.076749, -0.178779],
            [-0.078411, 0.930809, 0.147602],
            [0.004733, 0.691367, 0.303900],
        ],
        dtype=float,
    ),
}


def hex_to_rgb01(hex_color: str) -> np.ndarray:
    s = hex_color.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) >= 6:
        s = s[:6]
    return np.array([int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)], dtype=float) / 255.0


def rgb01_to_hex(rgb: np.ndarray) -> str:
    clipped = np.clip(np.round(rgb * 255.0), 0, 255).astype(int)
    return f"#{clipped[0]:02X}{clipped[1]:02X}{clipped[2]:02X}"


def _srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * (c ** (1.0 / 2.4)) - 0.055)


def rgb01_to_lab(rgb: np.ndarray) -> np.ndarray:
    lin = _srgb_to_linear(np.clip(rgb, 0.0, 1.0))
    xyz_mat = np.array(
        [
            [0.4124564, 0.3575761, 0.1804375],
            [0.2126729, 0.7151522, 0.0721750],
            [0.0193339, 0.1191920, 0.9503041],
        ],
        dtype=float,
    )
    xyz = xyz_mat @ lin
    # D65 reference white
    ref = np.array([0.95047, 1.00000, 1.08883], dtype=float)
    scaled = xyz / ref
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0
    f = np.where(scaled > eps, np.cbrt(scaled), (kappa * scaled + 16.0) / 116.0)
    L = 116.0 * f[1] - 16.0
    a = 500.0 * (f[0] - f[1])
    b = 200.0 * (f[1] - f[2])
    return np.array([L, a, b], dtype=float)


def delta_e_cie76(rgb1: np.ndarray, rgb2: np.ndarray) -> float:
    return float(np.linalg.norm(rgb01_to_lab(rgb1) - rgb01_to_lab(rgb2)))


def grayscale_lstar(rgb: np.ndarray) -> float:
    """ITU-R BT.709 relative luminance converted to perceptual L* (0..100)."""
    lin = _srgb_to_linear(np.clip(rgb, 0.0, 1.0))
    y = float(0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2])
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0
    if y > eps:
        return float(116.0 * (y ** (1.0 / 3.0)) - 16.0)
    return float(kappa * y / 116.0 * 116.0)


def simulate_cvd_rgb(rgb: np.ndarray, mode: str) -> np.ndarray:
    lin = _srgb_to_linear(np.clip(rgb, 0.0, 1.0))
    sim_lin = CVD_MATRICES[mode] @ lin
    return _linear_to_srgb(sim_lin)


def audit_palette_accessibility(
    hex_colors: Sequence[str],
    has_redundant_encoding: bool = False,
) -> Dict[str, Any]:
    """Compute pairwise CIE76 Delta-E under normal + 3 CVD modes and grayscale Delta-L*."""
    unique_colors = []
    for c in hex_colors:
        if c and isinstance(c, str) and c.startswith("#"):
            up = c.upper()[:7]
            if up not in unique_colors:
                unique_colors.append(up)

    if len(unique_colors) <= 1:
        return {
            "n_colors": len(unique_colors),
            "colors": unique_colors,
            "has_redundant_encoding": has_redundant_encoding,
            "status": "PASS",
            "note": "Single or zero categorical color; pairwise contrast check trivially satisfied.",
        }

    rgbs = [hex_to_rgb01(c) for c in unique_colors]
    l_stars = [grayscale_lstar(r) for r in rgbs]

    def _min_pair_de(rgb_list: List[np.ndarray]) -> Tuple[float, Tuple[int, int]]:
        best = float("inf")
        pair = (0, 1)
        for i in range(len(rgb_list)):
            for j in range(i + 1, len(rgb_list)):
                d = delta_e_cie76(rgb_list[i], rgb_list[j])
                if d < best:
                    best = d
                    pair = (i, j)
        return best, pair

    normal_min, normal_pair = _min_pair_de(rgbs)
    cvd_results: Dict[str, Dict[str, Any]] = {}
    worst_cvd = float("inf")
    for mode in ("protanopia", "deuteranopia", "tritanopia"):
        sim = [simulate_cvd_rgb(r, mode) for r in rgbs]
        d_min, p_min = _min_pair_de(sim)
        worst_cvd = min(worst_cvd, d_min)
        cvd_results[mode] = {
            "min_delta_e": round(d_min, 2),
            "closest_pair": [unique_colors[p_min[0]], unique_colors[p_min[1]]],
        }

    min_gray = float("inf")
    gray_pair = (0, 1)
    for i in range(len(l_stars)):
        for j in range(i + 1, len(l_stars)):
            diff = abs(l_stars[i] - l_stars[j])
            if diff < min_gray:
                min_gray = diff
                gray_pair = (i, j)

    thresholds = load_config("palettes.json")["accessibility_thresholds"]
    cvd_thresh = (
        thresholds["min_cvd_delta_e_with_redundancy"]
        if has_redundant_encoding
        else thresholds["min_cvd_delta_e_without_redundancy"]
    )
    gray_thresh = thresholds["min_grayscale_delta_l_without_redundancy"]

    issues = []
    if normal_min < thresholds["min_normal_delta_e"]:
        issues.append(f"Low normal-vision color separation (min Delta-E={normal_min:.1f}).")
    if worst_cvd < cvd_thresh:
        issues.append(
            f"Low CVD separation (worst min Delta-E={worst_cvd:.1f} < {cvd_thresh:.1f}; "
            f"redundant encoding={'yes' if has_redundant_encoding else 'no'})."
        )
    if min_gray < gray_thresh and not has_redundant_encoding:
        issues.append(
            f"Grayscale luminance gap is tight (min Delta-L*={min_gray:.1f} < {gray_thresh:.1f}) "
            "without redundant marker/linestyle/hatch encoding."
        )

    if any("Low CVD" in x or "Low normal" in x for x in issues):
        status = "FAIL"
    elif issues:
        status = "WARN"
    else:
        status = "PASS"

    return {
        "n_colors": len(unique_colors),
        "colors": unique_colors,
        "has_redundant_encoding": has_redundant_encoding,
        "normal_min_delta_e": round(normal_min, 2),
        "normal_closest_pair": [unique_colors[normal_pair[0]], unique_colors[normal_pair[1]]],
        "cvd": cvd_results,
        "grayscale_min_delta_l": round(min_gray, 2),
        "grayscale_closest_pair": [unique_colors[gray_pair[0]], unique_colors[gray_pair[1]]],
        "status": status,
        "issues": issues,
    }


# ---------------------------------------------------------------------------
# Statistical Helpers
# ---------------------------------------------------------------------------

def format_p_value(p: Optional[float]) -> str:
    if p is None or not math.isfinite(p):
        return "NA"
    if p < 1e-4:
        return f"p = {p:.2e}"
    if p < 0.001:
        return f"p = {p:.4f}"
    return f"p = {p:.3f}"


def p_to_stars(p: Optional[float]) -> str:
    if p is None or not math.isfinite(p):
        return "NA"
    if p < 1e-4:
        return "****"
    if p < 1e-3:
        return "***"
    if p < 0.01:
        return "**"
    if p < 0.05:
        return "*"
    return "ns"


def holm_bonferroni(p_values: Sequence[float]) -> List[float]:
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, (orig_idx, p) in enumerate(indexed):
        val = min(1.0, p * (m - rank))
        running_max = max(running_max, val)
        adjusted[orig_idx] = running_max
    return adjusted


def bh_fdr(p_values: Sequence[float]) -> List[float]:
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda x: x[1], reverse=True)
    adjusted = [0.0] * m
    running_min = 1.0
    for rev_rank, (orig_idx, p) in enumerate(indexed):
        rank_from_top = m - rev_rank
        val = min(1.0, p * m / rank_from_top)
        running_min = min(running_min, val)
        adjusted[orig_idx] = running_min
    return adjusted
