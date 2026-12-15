# Issue #1 方案设计：CAD 图纸自动解析与报价流水线

## 1. 总体架构

```
          ┌──────────── 输入层 ────────────┐
          │ 单个 / 批量 ASCII DXF 文件      │
          └───────────────┬────────────────┘
                          │  cad_quote/dxf.py（$ACADVER/$INSUNITS 校验，统一 mm）
          ┌───────────────▼────────────────┐
          │  解析层：ENTITIES → Entity 列表 │
          └───────────────┬────────────────┘
                          │  cad_quote/features.py
          ┌───────────────▼────────────────┐
          │  特征层：计数 / 长度 / 面积 / bbox│
          └───────┬───────────────┬────────┘
                  │               │        （两阶段相互独立 → 并行）
      cad_quote/costing.py   cad_quote/labor.py
                  │               │
          ┌───────▼───────────────▼────────┐
          │  汇总层：cad_quote/quote.py     │
          │  JSON / Markdown / PDF(pdf.py) │
          └───────────────┬────────────────┘
                          │  cad_quote/orchestrator.py（批量 + 并行 + StageExecutor seam）
                          │  cad_quote/cli.py（命令行入口）
```

## 2. 关键设计决策

### 2.1 cad-operations-skill 的替代与可替换性

本仓无 `cad-operations-skill` 实现（Issue 待确认项 1），因此本次提供**自研纯标准库 DXF 解析器**，并把解析入口收敛为单一函数：

```python
from cad_quote.dxf import read_dxf      # (path) -> DxfDocument
```

`DxfDocument.entities`（`Entity(type, layer, attrs)`）是下游特征层唯一输入契约。若后续接入外部 `cad-operations-skill`，只需提供同签名适配函数（读取其输出并构造 `DxfDocument`），特征 / 成本 / 工时 / 报价层无需改动。

### 2.2 单位口径

`$INSUNITS` → 换算系数（inch=25.4, mm=1, cm=10, m=1000, feet=304.8 …），解析时就地转换，下游统一按 **mm** 计算，避免单位混用导致报价数量级错误。

### 2.3 材料用量口径（可追溯）

- 板材：`用量(kg) = 净面积(m²) × 板厚(m) × 密度(kg/m³) × (1 + 损耗率)`
- 型材：`用量(kg) = 切割长度(m) × 线密度(kg/m) × (1 + 损耗率)`
- 净面积 = **外轮廓面积 − 孔洞面积**。闭合多段线/POLYLINE 按**嵌套奇偶规则**分类：
  被另一条面积更大的闭合轮廓包含时嵌套深度 +1；深度为偶数 = 外轮廓（计材料面积），
  深度为奇数 = 内孔（扣减，不累加成材料）。孔洞面积 = 圆面积之和 + 内孔轮廓面积之和。
  这样「闭合多段线画的内孔」不会被重复累加，通孔内的小岛仍计为材料。
- 圆同样参与嵌套判定：默认视为孔；仅当圆被**偶数个（且至少一个）**闭合轮廓包含
  （即位于内孔之内，属材料岛）时，计入外轮廓面积、不再从孔洞面积重复扣减。
- **净面积被夹到 0 时输出 warning**（分两种：未检出闭合外轮廓、孔洞面积 ≥ 外轮廓面积），
  告警同时说明「板材按净面积计的用量/成本为 0；型材按切割长度计量，不受净面积影响」，
  并随 `features.warnings` 进入报价单 `notes`，避免 0 材料成本静默出单。

每条成本行带 `formula`（含实际数字）与 `provenance`（配置键路径），满足「计算过程可追溯」。

### 2.4 工时口径

`工时 = 工程量 × 定额`，金额 = `工时 × 时薪`。工程量单位支持 `m` / `piece` / `fixed`；
**不支持的单位在配置加载期（`load_processes`）直接抛 `ConfigError`**，错误信息指到
`processes[{id}].unit`——不进入计价、也不以「计 0 + warning」的方式静默通过
（`compute_labor_cost` 无 warning 通道，未知单位是配置错误而非运行时降级）。

### 2.5 并行编排与 hermes 接入 seam

`hermes` 调用协议未定义（Issue 待确认项 1），因此定义最小协议：

```python
class StageExecutor(Protocol):
    def run_stage(self, stage: str, payload: dict) -> dict: ...
```

- 默认 `InlineStageExecutor`：进程内直接执行（零依赖），配置（材料表 / 定额表 / 报价级口径）**在构造期一次性读入**，`run_stage` 期间只读
- 批量：`ThreadPoolExecutor`（`max_workers` 可配），**并行粒度为文件级**——先一轮并发跑全部文件的 `features`，再一轮并发跑各文件的 `material_cost` → `labor`；**单文件内的三个阶段顺序执行**（非并发）
- 线程安全契约：`run_stage` 会被线程池并发调用（同一 executor 实例同时服务多个文件），实现方必须无共享可变状态或自带锁，不得依赖调用顺序或实例内累积状态（协议 docstring 已声明）
- 接入 hermes：实现同协议并通过 `run_batch(..., stage_executor=...)` 注入；payload/返回 schema 见 `cad_quote/orchestrator.py` 模块 docstring
- 失败隔离：单文件失败不影响其余文件，失败信息进入结果集 `errors`，CLI 退出码非 0；`analyze` 子命令同口径按文件隔离，且**输出恒为 `{files, errors}` 单一信封**（单文件成功也走 `files[0]`，不再有两态）

### 2.6 PDF 生成（零依赖）

`cad_quote/pdf.py` 手写 PDF 1.4 结构（Catalog / Pages / Page / Font / ContentStream + xref），A4 595×842pt，内置 Helvetica。

已知限制（写入 SKILL.md 与报价单 notes）：Helvetica 无中文字形，PDF 正文使用英文标签 + 实数 + 物料编码；中文全量口径见 Markdown 版本。

备注按**语义分区**渲染（不做位置切片、不把中文压成 ASCII 残片）：

* `notes_en`：默认口径英文 + 每条告警的 `message_en`（告警带稳定 `code`，英文模板集中在 `cad_quote/warnings.py`），PDF 逐条渲染；
* `notes_localized`：只有中文的备注（调用方 `extra_notes` + 无英文模板的历史告警），PDF 不逐条渲染，只在末尾汇总一行「N localized note(s) omitted … see the Markdown quote」。

理由是中文若按 ASCII 过滤只剩 mm 数值与实体类型名（整改前实测 `- 0 LWPOLYLINE/POLYLINE 0.000 mm`），读者无法判断告警内容——零净面积这类「防静默 0 成本」告警在 PDF 侧必须可读。当前接口为 `render_pdf(quote, path)`（**未预留 `font_path` 参数**）；中文模板/字体接入时按需扩展签名或新增 `render_pdf_cjk`，不假装接口已就绪。

### 2.7 报价级配置（损耗率 / 税率外置）

损耗率与税率属商务口径，**不得**写进函数默认值（与 spec §五「代码内不硬编码商务数值」一致），
统一外置在报价级配置 `config/quote_policy.json`：

```json
{"schema": "cad_quote.policy/v1", "currency": "CNY",
 "scrap_rate": 0.15, "tax_rate": 0.13, "part_count": 1.0}
```

- 读取入口 `cad_quote/policy.py::load_policy(path=None)`，缺省取 `default_policy_path()`；负值 / 缺键 / `tax_rate ≥ 1` 均在加载期抛 `ConfigError`
- 函数签名默认值一律为 `None`（`compute_material_cost` / `build_quote` / `process_file` / `run_batch` / `InlineStageExecutor`），`None` → 回落配置
- 覆盖优先级：CLI 显式参数 > `--policy-config` 指定配置 > 仓库默认配置
- 出处落库：`material.scrap_rate_provenance`、`totals.tax_rate_provenance`（配置来源写 `config/quote_policy.json#scrap_rate|#tax_rate`，入参覆盖写「调用方入参」）
- **币种口径统一（fail-closed，无静默改写）**：
  - 计价层：`config/materials.json#currency` / `config/labor_rates.json#currency` 是**单价所在币种**，读到 `MaterialSpec.currency` / `ProcessSpec.currency`；成本行的 `currency` 缺省即取它，出处写 `currency_provenance`（`config/materials.json#currency` / `config/labor_rates.json#currency`）。报价级配置的 `currency` **不覆盖**单价币种（单价表与展示币种是两个口径）。
  - 报价层：`totals.currency` 是整张报价单唯一币种，优先级 CLI `--currency` > `quote_policy.json#currency`；`currency_provenance` 写明来源。
  - 一致性：本工具不含汇率换算，任一行币种与 `totals.currency` 不一致即 `ConfigError`（不再回写 `formula` 文案）——否则「USD 单价算出的 14.08」会被标注成 CNY 出单。要换币种就换单价表/配置，而不是改标签。

## 3. 数据契约

### 3.1 特征集合（`FeatureSummary`）

| 字段 | 含义 |
|---|---|
| `counts` | 各实体类型计数 |
| `entities` | 逐实体明细（index/type/layer/length_mm/area_mm2/closed/point_count/contour_role；`contour_role` 为 `outer`/`inner`/空） |
| `cut_length_mm` | 总切割长度（线 + 弧 + 圆周 + 多段线折线长） |
| `closed_area_mm2` | **外轮廓**（嵌套深度为偶数的闭合轮廓）面积之和 |
| `inner_contour_area_mm2` | 内孔闭合轮廓（嵌套深度为奇数）面积之和 |
| `hole_area_mm2` | 圆面积之和（**排除材料岛圆**：被偶数个嵌套轮廓包含的圆按材料计，不再扣减）+ 内孔轮廓面积之和 |
| `net_material_area_mm2` | `closed_area − hole_area`，下限 0；被夹到 0 时写 `warnings` |
| `bbox_mm` | 包围盒 `[minx, miny, maxx, maxy]` |
| `warnings` | 结构化告警数组，元素为 `{code, message, message_en}`：`code` 稳定标识（如 `zero_net_area_no_outer_contour` / `insert_not_expanded`），`message` 中文（进 Markdown 与 `notes`），`message_en` 英文（进 `notes_en` 与 PDF）；`from_dict` 兼容历史纯文本告警 |

### 3.2 报价单（`schema: cad_quote/v1`）

```json
{
  "schema": "cad_quote/v1",
  "source": {"path": "...", "dxf_version": "R2000", "units": "mm"},
  "features": {"counts": {...}, "cut_length_mm": 0.0, ...},
  "material": {"material_id": "...", "material_name": "...", "material_name_en": "...",
                "usage_quantity": 0.0, "usage_unit": "kg",
                "scrap_rate": 0.15, "scrap_rate_provenance": "config/quote_policy.json#scrap_rate",
                "unit_price": 0.0, "price_unit": "kg", "amount": 0.0,
                "currency": "CNY", "currency_provenance": "config/materials.json#currency",
                "formula": "...", "provenance": "..."},
  "labor": [{"process_id": "...", "process_name": "...", "process_name_en": "...",
             "quantity": 0.0, "quantity_unit": "m", "norm_hours_per_unit": 0.0,
             "hours": 0.0, "hourly_rate": 0.0, "amount": 0.0,
             "currency": "CNY", "currency_provenance": "config/labor_rates.json#currency",
             "formula": "...", "provenance": "..."}],
  "totals": {"material_cost": 0.0, "labor_cost": 0.0, "subtotal": 0.0,
             "tax_rate": 0.13, "tax_rate_provenance": "config/quote_policy.json#tax_rate",
             "tax": 0.0, "total": 0.0, "currency": "CNY",
             "currency_provenance": "config/quote_policy.json#currency"},
  "notes": ["中文备注（默认口径 + 告警 message + extra_notes）", "..."],
  "notes_en": ["English notes (defaults + warning message_en)", "..."],
  "notes_localized": ["只有中文、PDF 不逐条渲染的备注（extra_notes 等）", "..."],
  "generated_at": "ISO-8601"
}
```

## 4. 测试策略（TDD，按竖切片）

| 切片 | 测试 | 断言要点 |
|---|---|---|
| S1 解析 + 特征 | `tests/test_dxf_parser.py`、`tests/test_features.py` | 实体计数 / 长度 / 面积精确值、单位换算、不支持版本报错、二进制 DXF 报错、INSERT 计入 warnings；闭合轮廓嵌套内外区分、净面积为 0 告警、ARC 起止角相同按 0 弧长、bulge 零值不误报 |
| S2 成本 + 工时 | `tests/test_costing.py`、`tests/test_labor.py`、`tests/test_policy.py` | 用量公式自洽、损耗因子、未知材料报错、定额与金额计算、`m/piece/fixed` 三种工程量单位；报价级配置默认值 / 覆盖优先级 / 负值与缺键报错 / 签名默认值为 `None`（不硬编码） |
| S3 汇总 + PDF + 编排 + CLI | `tests/test_quote.py`、`tests/test_pdf.py`、`tests/test_orchestrator.py`、`tests/test_cli.py` | 合计自洽、Markdown 章节齐全、PDF 头/尾/页数/文本、批量与单文件一致、并行与串行结果一致、CLI 产物落盘 |

验收命令：`python3 -m unittest discover -s tests -p "test_*.py"`（要求 `Ran N tests, N>0, OK`）。

## 5. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 商务单价 / 定额 / 损耗率 / 税率未确认 | 全部外置 JSON 配置（`materials.json` / `labor_rates.json` / `quote_policy.json`）+ 报价单 `provenance` 标注；确认后仅改配置不动代码 |
| 图纸以直线画外轮廓导致净面积为 0 | 净面积为 0 时输出 `warnings` 并进入报价单 `notes`，避免 0 材料成本静默出单 |
| 块引用（INSERT）未展开 | 计入 `warnings` 并在报价单 notes 明示「存在未展开块，材料用量可能偏低」 |
| PDF 无中文字形 | Markdown 为中文权威版本；PDF 用英文标签，待模板确认后替换 |
| 复杂多段线（bulge 圆弧段）近似为直线 | 检测到 `42` bulge 非零时记 warning，长度按弦长计（偏差可观测） |
| 大图纸性能 | 解析为 O(n) 单遍；批量用线程池并行；单文件实测 1.2 万实体无显著延迟（测试内不设性能门禁） |