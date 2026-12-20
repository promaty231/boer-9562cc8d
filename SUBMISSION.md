# 提交说明：`scientific-data-visualization`（科研数据可视化 Skill）

本作品围绕 Bohrium Playground **科研数据可视化（`challenge-9562cc8d`）** 赛题，构建了一套面向 Agent 的、端到端可复核科研数据分析与发表级绘图 Skill 包（`scientific-data-visualization`）。

---

## 一、好任务：解决什么真实问题，为什么值得做

科研数据可视化远不只是"调一下 Matplotlib 画张图"，而是一条从**原始数据表 / SQLite 数据库与数据字典**出发，经过**数据清洗口径确认、统计假设检验、图表选型与视觉编码、标注与独立图注生成、发表级矢量/高分辨率导出、再到数据-图形一致性核验**的完整科学证据链。链条中任意一环出现疏漏，图像即便外观"精美"，也可能悄然扭曲科学结论。

现有通用 Agent 与基础绘图方案在科研场景中反复出现六类高频失误：
1. **数据口径隐蔽失真**：静默丢弃缺失值（如 `"N/A"`、`"--"`)、忽略完全重复记录或混杂单位字符串（如 `"12.5 mg/L"`）、未做异常值敏感性检查，导致重跑口径不可复核。
2. **图表选型与结构错配**：将无序分类比较画成饼图或折线图、用仅含均值柱的"炸药柱状图（dynamite plot）"掩盖偏态/双峰分布、用并列柱状图割裂时间序列、用双 Y 轴人为制造相关性假象。
3. **统计与标注缺失**：未检验正态性与方差齐性就直接套用参数检验；误差线未写明是 `SD`、`SEM`、`95% CI` 还是 `IQR`；多组显著性星号缺失多重比较校正说明（Holm-Bonferroni / BH-FDR）与分组样本量 `n`。
4. **色觉障碍与灰度可读性失效**：使用非感知均匀的 `jet`/`rainbow` 彩虹色标或仅靠红绿区分系列，在色觉障碍读者或黑白打印中完全无法辨识。
5. **发表级导出不可用**：低于 300 DPI 位图、SVG 文字被转为不可编辑路径（`<path>`）、PDF 未嵌入 TrueType 字体、中文标签乱码或静默出现豆腐块、画布栏宽与最小字号未按期刊规范控制。
6. **交付物无法独立核验**：缺少原始快照 SHA-256、SQL 查询语句、变更日志、元素级数据-图形溯源表与可复跑脚本，他人无法逐元素回查图上每个数值是否忠实于源数据。

因此，把"从原始数据到可投稿图件"的关键环节沉淀为一套**声明式、可复跑、可自动审计**的 Agent Skill，具有高频、刚需、可量化核验的真实科研价值。

---

## 二、好作品：核心架构、使用方式与适用边界

### 1. 端到端 5 步流水线与核心资源

本 Skill 仅依赖标准 Python 科学计算栈（`numpy`、`scipy`、`matplotlib`、`Pillow` 与标准库 `sqlite3`/`csv`/`json`/`xml`），无需 `pandas`/`seaborn`/`scikit-learn`，启动快、移植性强，适配评估 Agent 的轮次与时间预算：

| 步骤 | 核心脚本 / 配置 | 关键能力与产出 |
|---|---|---|
| **Step 1：输入与数据结构探查** | `scripts/inspect_case.py` + `configs/chart_rules.json` | 一次命令完整解析 `/input/case.json`（自动提取 `case_id` 与 `output_contract` 必填字段）、`task.md`、数据字典、CSV/TSV/JSON/JSONL 及 **SQLite 全表 DDL/行数/空值**；自动识别宽表/长表、缺失标记、混杂单位、完全重复行、IQR/MAD 异常值、偏度/对数尺度候选与中文字符；输出 `case_summary.json`、`data_profile.json` 与含"推荐理由 + 明确拒绝反模式"的 `chart_recommendations.json`。 |
| **Step 2：口径留痕清洗与假设门控统计** | `scripts/clean_and_analyze.py` | 支持 SQLite 自定义 SQL（查询失败时如实记录 `query_error.json`，绝不静默掩盖）与声明式清洗规则（保留原始 SHA-256、默认不静默删重复与异常值、通过安全 AST 计算衍生列），输出 `cleaned_data.csv` 与逐条可审计的 `change_records.json`；统计模块先跑 Shapiro-Wilk 正态性与 Brown-Forsythe Levene 方差齐性检验，自动在参数检验（Welch t / ANOVA + Cohen's d / $\eta^2$）与非参数检验（Mann-Whitney U / Kruskal-Wallis H + Cliff's $\delta$ / $\varepsilon^2$）间切换，输出 Holm-Bonferroni / BH-FDR 多重比较校正、精确 95% CI、异常值敏感性检查及 Pearson/Spearman 回归与相关矩阵（`stats_summary.json`）。 |
| **Step 3：声明式发表级多面板绘图引擎** | `scripts/chart_engine.py` + `configs/palettes.json` + `configs/journal_presets.json` | 内置 **11 类高频科研面板**（`box_violin_strip`、`grouped_bar_with_points`、`scatter_regression`、`line_trend_ci`、`distribution_hist_kde`、`correlation_heatmap`、`residual_diagnostic`、`stacked_composition`、`forest_effect`、`pca_biplot`、`horizontal_ranking`），支持 Nature/Science/Cell/IEEE/Report 等 9 种期刊栏宽预设、Okabe-Ito/Tol/Viridis/RdBu_r 色盲友好色板与**冗余形状/线型/阴影填充编码**、柱状图零基线硬约束、自动长标题换行防裁切、大样本（$n>2000$）散点防过绘与系统 CJK 字体自动发现。同步产出 7 项联动交付物：可编辑 `.svg`（`svg.fonttype='none'`）、TrueType 嵌入 `.pdf`（`pdf.fonttype=42`）、$\ge 300\text{ DPI}$ `.png`、独立复现脚本 `_reproduce.py`、冻结配置 `_spec.json`、可脱离正文阅读的独立图注 `_caption.md` 与元素级溯源表 `_provenance.json`。 |
| **Step 4：6 层确定性质量与忠实度审计** | `scripts/audit_figure.py` + `references/publication_audit_rubric.md` | 自动独立重读源数据进行 6 层核验：(1) **数据-图形数值忠实度**（误差容限 $10^{-5}$）；(2) **视觉编码与科学规范**（零基线、禁用 `jet`/`rainbow`、误差线定义、显著性元数据）；(3) **色觉障碍与灰度对比度**（Machado 2009 红/绿/蓝色盲模拟 $\Delta E$ + BT.709 灰度 $\Delta L^*$）；(4) **SVG 可编辑性与字体下限**（XML 解析验证 `<text>` 节点、字号与 CJK 字体警告）；(5) **PNG/PDF 导出质量**（Pillow 校验 $\ge 300\text{ DPI}$、毫米尺寸匹配、非空白率、2px 边界裁切检测与 PDF 文件头）；(6) **哈希与可复现性**（SHA-256 核对 + `--verify-rerun` 独立重跑一致校验）。 |
| **Step 5：Harbor 契约打包校验** | `scripts/package_result.py` | 自动对照 `/input/case.json` 校验 `case_id` 与全部 `output_contract` 必填键，汇总 `status`、`sources`、`change_records`、`uncertainty`、审计摘要与 `/app/output/` 实际文件清单及 SHA-256，杜绝 `NaN`/`Infinity` 或漏字段。 |

### 2. 适用边界与不适用场景

- **适用范围**：结构化表格与关系型（SQLite）科研数据（十行至十万行量级）的清洗留痕、假设门控统计、多面板发表级图表生成、无障碍配色审计与全链条复现交付。
- **不适用范围**：不负责实验设计、统计方法创新、整篇论文撰写、艺术化图像后期修图、GIS 地图投影或交互式网页大屏，亦绝不依据标签补造缺失数据。
- **配套参考与最小示例**：`references/` 沉淀了 5 份可独立复用的科研可视化规范与 20 项发表级自查评分表；`examples/minimal_example/` 提供标注清晰的合成最小调用示例（`run_example.sh` 与 `EXAMPLE_OUTPUT_SUMMARY.md`）。

---

## 三、好效果：能力增益与本地可核验测试证据

> **诚实声明**：官方平台在 3 个固定正式案例上的基础 Agent vs Skill Agent 公平对照得分由平台统一运行评测生成，本文不编造任何官方榜单或测试集分数；以下仅报告本 Skill 包在本地独立合成测试集上可完全复跑的验证结果。

### 1. 相对基础 Agent 的核心质量与效率增益

| 关键环节 | 基础 Agent 常见风险 | 加载本 Skill 后的可核验增益 |
|---|---|---|
| **输入探查与契约对齐** | 多次试探读取文件，易遗漏 SQLite 表结构或 `output_contract` 字段 | 单条 `inspect_case.py` 命令输出全量 schema、异常清单、推荐/拒绝图型与必填契约键，显著降低试错轮次 |
| **清洗与统计严谨性** | 静默 `dropna()`、默认用均值柱配未定义误差线、忽略正态性假设与多重比较校正 | 默认非破坏性清洗 + `change_records.json`；自动 Shapiro-Wilk / Levene 门控选检验 + Holm/FDR + 异常值敏感性检查 |
| **图表规范与无障碍** | 偶发截断零基线、彩虹色标、标题裁切或图例遮挡、SVG 文字转路径不可编辑 | 声明式引擎硬约束零基线与色盲友好+冗余编码；导出可编辑 `<text>` SVG + 嵌入式 PDF + 300 DPI PNG + 独立图注与复现代码 |
| **交付前自动质检** | 依赖肉眼或缺少数值核对，交付后才发现图数不符或边沿裁切 | `audit_figure.py` 6 层自动化审计在打包前拦截数值偏差、截断基线、色盲冲突、边沿裁切与重跑不一致 |

### 2. 本地 6 组端到端与对抗缺陷验证结果（合成数据集）

在提交包外部独立工作目录运行完整本地验证套件，6 组测试全部通过：
1. **最小合成示例端到端（`n=36` 含 `"N/A"` 缺失与 IQR 异常值）**：自动检出缺失与异常值、门控切换 Kruskal-Wallis + Holm-Bonferroni、产出 2 面板 Nature 双栏图（SVG/PDF/300 DPI PNG/代码/图注/溯源），6/6 审计层 `PASS` 且 `--verify-rerun` 确定性重跑完全一致（最大数值偏差 `0.0`）。
2. **模拟 Harbor SQLite 工程多表案例（含中文标签、3 行完全重复、1 行缺失、衍生水灰比）**：4 面板组合（`scatter_regression` + `correlation_heatmap` + `residual_diagnostic` + `forest_effect`）与 `package_result.py --strict` 契约打包全部 `PASS`，中文无乱码，SVG 完整保留可编辑 `<text>`。
3. **模拟多类别形态学案例（`n=150`，3 类别）**：4 面板组合（`box_violin_strip` + `grouped_bar_with_points` + `pca_biplot` + `distribution_hist_kde`），6/6 审计层 + 重跑一致全部 `PASS`。
4. **极端与脏数据压力测试**：成功清洗 `"12.5 mg/L"` 混杂单位并留痕；覆盖日期时间趋势带（`line_trend_ci`）、100% 堆叠构成（`stacked_composition`）、16 类高基数自动 Top-10+`Other` 水平排序（`horizontal_ranking`）；$n=2$ 小样本诚实返回 `insufficient_n`；$n=3000$ 散点自动降透明度与栅格化点层并通过 6 层审计。
5. **对抗缺陷注入审计测试（8/8 全部精准拦截）**：人工注入 (1) 篡改组均值、(2) 柱图截断零基线、(3) `jet` 彩虹色标、(4) 无冗余编码红绿冲突、(5) 缺失误差线定义、(6) 无 `<text>` 不可编辑 SVG、(7) 错误 SQLite 查询语句、(8) `result.json` 缺失必填契约键 — 全部被 `audit_figure.py` / `clean_and_analyze.py` / `package_result.py` 100% 确定性捕获并定位具体失败层。
6. **提交包预检合规性**：全包共 **21 个纯 UTF-8 文本文件**（仅含 `.md`/`.json`/`.py`/`.csv`/`.sh`），总计约 **249 KB**（远低于 50 文件与 2 MB 上限），零二进制文件、零 `__pycache__`、零软链接、零敏感凭证。
