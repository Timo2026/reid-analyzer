"""命令行入口：``python3 -m cad_quote.cli {analyze|quote} ...``。

示例：

```bash
# 只提取特征（便于人工核对图纸）
python3 -m cad_quote.cli analyze --input examples/sample_plate.dxf

# 生成报价单（JSON + Markdown + PDF）
python3 -m cad_quote.cli quote \\
  --input examples/sample_plate.dxf examples/sample_bracket.dxf \\
  --material Q235B-3.0 --out out/
```
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .costing import ConfigError, load_materials
from .dxf import DxfError, read_dxf
from .features import extract_features
from .labor import load_processes
from .orchestrator import default_config_paths, run_batch
from .policy import default_policy_path, load_policy
from .pdf import render_pdf
from .quote import render_markdown

__all__ = ["main"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cad-quote",
        description="DXF 图纸 → 几何特征 → 材料成本/工时 → 报价单（JSON/Markdown/PDF）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze = subparsers.add_parser(
        "analyze", help="只输出几何特征清单（统一信封 {files, errors}）"
    )
    analyze.add_argument("--input", nargs="+", required=True, help="一个或多个 DXF 文件")
    analyze.add_argument("--out", help="特征 JSON 输出路径（缺省打印到标准输出）")

    quote = subparsers.add_parser("quote", help="生成报价单")
    quote.add_argument("--input", nargs="+", required=True, help="一个或多个 DXF 文件")
    quote.add_argument("--out", required=True, help="产物输出目录")
    quote.add_argument("--material", default="Q235B-3.0", help="材料 id（见材料配置）")
    quote.add_argument("--materials-config", help="材料单价表路径（缺省 config/materials.json）")
    quote.add_argument("--labor-config", help="工时定额表路径（缺省 config/labor_rates.json）")
    quote.add_argument(
        "--policy-config",
        help="报价级配置路径（缺省 config/quote_policy.json：scrap_rate / tax_rate / currency / part_count）",
    )
    quote.add_argument("--scrap-rate", type=float, default=None, help="材料损耗率（缺省取报价级配置）")
    quote.add_argument("--tax-rate", type=float, default=None, help="税率（缺省取报价级配置）")
    quote.add_argument("--currency", default=None, help="币种（缺省取报价级配置）")
    quote.add_argument("--part-count", type=float, default=None, help="件数（缺省取报价级配置）")
    quote.add_argument("--workers", type=int, default=None, help="批量并发数")
    quote.add_argument("--no-pdf", action="store_true", help="跳过 PDF 生成")
    return parser


def _cmd_analyze(args: argparse.Namespace) -> int:
    payloads = []
    errors: list[dict[str, str]] = []
    for item in args.input:
        try:
            document = read_dxf(item)
            features = extract_features(document)
        except (DxfError, ValueError, OSError) as exc:  # 与 run_batch 同口径：按文件隔离失败
            errors.append({"path": str(Path(item)), "error": f"{type(exc).__name__}: {exc}"})
            continue
        payload = features.as_dict()
        payload["source"] = {
            "path": str(Path(item)),
            "file_name": Path(item).name,
            "dxf_version": document.version,
            "units": document.units,
        }
        payloads.append(payload)

    # 统一信封（不再有「单文件成功 = 顶层特征对象 / 含失败 = {files,errors}」两态）：
    # 调用方不必按成功/失败分支解析，单文件与批量、成功与失败都是同一形状。
    payload: dict = {"files": payloads, "errors": errors}

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"特征已写入 {target}")
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))

    for error in errors:
        print(f"错误: {error['path']}: {error['error']}", file=sys.stderr)
    return 0 if not errors else 1


def _cmd_quote(args: argparse.Namespace) -> int:
    materials_path = Path(args.materials_config) if args.materials_config else default_config_paths()[0]
    labor_path = Path(args.labor_config) if args.labor_config else default_config_paths()[1]
    policy_path = Path(args.policy_config) if args.policy_config else default_policy_path()
    materials = load_materials(materials_path)
    processes = load_processes(labor_path)
    policy = load_policy(policy_path)

    inputs = [Path(item) for item in args.input]
    missing = [str(item) for item in inputs if not item.is_file()]
    if missing:
        print(f"错误: 输入文件不存在: {', '.join(missing)}", file=sys.stderr)
        return 1

    result = run_batch(
        inputs,
        material_id=args.material,
        materials=materials,
        processes=processes,
        scrap_rate=args.scrap_rate,
        tax_rate=args.tax_rate,
        currency=args.currency,
        part_count=args.part_count,
        max_workers=args.workers,
        policy=policy,
    )

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    used_stems: dict[str, int] = {}
    for quote in result["quotes"]:
        stem = Path(quote["source"]["path"]).stem
        if stem in used_stems:
            used_stems[stem] += 1
            stem = f"{stem}-{used_stems[stem]}"
        else:
            used_stems[stem] = 1
        json_path = out_dir / f"{stem}.quote.json"
        md_path = out_dir / f"{stem}.quote.md"
        json_path.write_text(json.dumps(quote, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(render_markdown(quote), encoding="utf-8")
        print(f"报价单已生成 {json_path}（{md_path.name}）")
        if not args.no_pdf:
            pdf_path = render_pdf(quote, out_dir / f"{stem}.pdf")
            print(f"PDF 已生成 {pdf_path}")

    for error in result["errors"]:
        print(f"错误: {error['path']}: {error['error']}", file=sys.stderr)
    return 0 if not result["errors"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "analyze":
            return _cmd_analyze(args)
        return _cmd_quote(args)
    except (ConfigError, DxfError, ValueError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())