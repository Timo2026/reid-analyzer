# reid-analyzer

REID 8段式结构化分析技能：输入素材→分诊→拆解→维度打分→优势→风险→优化→总结。

OpenClaw Skill 开源版。

## 安装

```bash
# 克隆到 OpenClaw skills 目录
git clone https://github.com/Timo2026/reid-analyzer.git
```

## 使用

详见 [SKILL.md](SKILL.md)。

## License

MIT

## CAD 报价流水线（cad-quote-pipeline）

DXF 图纸 → 几何特征 → 材料成本 / 工时 → 报价单（JSON / Markdown / PDF），支持批量并行处理。

```bash
python3 -m cad_quote.cli quote --input examples/sample_plate.dxf --material Q235B-3.0 --out out/
```

详见 [skills/cad-quote-pipeline/SKILL.md](skills/cad-quote-pipeline/SKILL.md)。
