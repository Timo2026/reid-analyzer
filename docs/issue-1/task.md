# Issue #1 任务拆解

> 按 TDD 竖切片推进，每个切片「先红（测试）后绿（实现）」分别提交。

## S1 · DXF 解析 + 几何特征

- [x] `examples/sample_plate.dxf`、`examples/sample_bracket.dxf` 样例图纸
- [x] 测试：`tests/test_dxf_parser.py`、`tests/test_features.py`
- [x] 实现：`cad_quote/dxf.py`（组码流解析、$ACADVER/$INSUNITS、LINE/CIRCLE/ARC/LWPOLYLINE/POLYLINE+VERTEX、INSERT 告警、二进制 DXF 报错）
- [x] 实现：`cad_quote/features.py`（计数 / 长度 / 面积 / 净材料面积 / bbox / 逐实体明细）
- 验收：`python3 -m unittest tests.test_dxf_parser tests.test_features -v` 全绿

## S2 · 材料成本 + 工时

- [x] `config/materials.json`、`config/labor_rates.json`、`config/quote_policy.json`（默认占位值，非商务口径）
- [x] 测试：`tests/test_costing.py`、`tests/test_labor.py`、`tests/test_policy.py`
- [x] 实现：`cad_quote/costing.py`（板材/型材用量、损耗、单价、formula、provenance、未知材料报错）
- [x] 实现：`cad_quote/labor.py`（m/piece/fixed 三种工程量单位、定额、金额、formula、provenance）
- 验收：`python3 -m unittest tests.test_costing tests.test_labor -v` 全绿

## S3 · 报价单汇总 + PDF + 并行编排 + CLI

- [x] 测试：`tests/test_quote.py`、`tests/test_pdf.py`、`tests/test_orchestrator.py`、`tests/test_cli.py`
- [x] 实现：`cad_quote/quote.py`（schema v1、JSON/Markdown）
- [x] 实现：`cad_quote/pdf.py`（零依赖 PDF 1.4 写入器，A4，Helvetica）
- [x] 实现：`cad_quote/orchestrator.py`（批量线程池、**文件级并行**（单文件内三阶段顺序执行）、`StageExecutor` seam + 线程安全契约、失败隔离）
- [x] 实现：`cad_quote/cli.py`（`analyze` / `quote` 两个子命令）
- [x] 文档：`skills/cad-quote-pipeline/SKILL.md`（OpenClaw 技能说明 + 已知限制）
- 验收：`python3 -m unittest discover -s tests -p "test_*.py"` → `Ran N tests, OK`

## S4 · 首轮审查整改（PR #2 QA 审查）

- [x] R1：闭合轮廓按嵌套奇偶规则区分外轮廓/内孔；净面积为 0 输出 warning 并进入报价单 `notes`（测试：`tests/test_features.py`、`tests/test_quote.py`）
- [x] R2：损耗率/税率外置 `config/quote_policy.json`（`cad_quote/policy.py`），代码默认取配置（测试：`tests/test_policy.py`）
- [x] Optional：ARC 起止角相同按 0 弧长处理并告警；`StageExecutor` 线程安全契约；`analyze` 按文件失败隔离
- [x] Nit：bulge 零值改浮点判定（`0.00` 不再误报）
- [x] 文档：`docs/issue-1/plan.md` 三处与实现不一致已订正（工程量单位校验、并行口径、`render_pdf` 签名）

## S5 · 复评整改（PR #2 复评）

- [x] Required：币种口径统一（fail-closed）——读取 `config/materials.json` / `config/labor_rates.json` 的 `currency` 作为**单价所在币种**下沉计价层（行 `currency` + `currency_provenance`），`build_quote` 校验行币种与 `totals.currency` 一致；不一致抛 `ConfigError`（无汇率换算，不静默改写行币种/`formula`）；补非 CNY 与失配用例（`tests/test_costing.py`、`tests/test_labor.py`、`tests/test_quote.py`、`tests/test_policy.py`）
- [x] Optional：圆参与嵌套奇偶判定，内孔内圆计为材料岛、不再重复扣减（`tests/test_features.py`）
- [x] Optional：净面积为 0 的告警区分板材/型材口径（板材按净面积、型材按切割长度不受影响）
- [x] Optional：PDF 备注渲染 `notes_en` 英文版，动态中文备注不再降级为成片 `?`（`tests/test_pdf.py`）

## 收尾

- [x] 自审查（5 轴 + 开源前置增量检查）
- [x] 建 PR（base=main）+ Issue 评论 + A2A 通知 QA