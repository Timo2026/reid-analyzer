"""批量编排：单文件三阶段流水线 + 批量并行 + 子代理（hermes）接入 seam。

阶段协议（``StageExecutor.run_stage(stage, payload) -> dict``，payload 与返回值均为
JSON 可序列化字典，便于替换为跨进程/远程子代理实现）：

* ``features``：``{"path": str}`` → ``{"features": <FeatureSummary dict>,
  "source": {"path", "file_name", "dxf_version", "units"}}``
* ``material_cost``：``{"path": str, "features": <dict>, "material_id": str,
  "scrap_rate": float}`` → ``{"line": <材料成本行 dict>}``
* ``labor``：``{"path": str, "features": <dict>, "part_count": float}`` →
  ``{"lines": [<工时行 dict>]}``

默认实现 :class:`InlineStageExecutor` 在进程内执行；批量按文件并发（线程池）。
接入外部 hermes 子代理时，实现同协议并通过 ``run_batch(..., stage_executor=...)``
注入即可，其余层无需改动。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable, Protocol, Sequence, runtime_checkable

from .costing import MaterialSpec, compute_material_cost, load_materials, resolve_material
from .dxf import read_dxf
from .features import FeatureSummary, extract_features
from .labor import compute_labor_cost, load_processes
from .quote import build_quote

__all__ = [
    "default_config_paths",
    "StageExecutor",
    "InlineStageExecutor",
    "process_file",
    "run_batch",
]

_REPO_ROOT = Path(__file__).resolve().parent.parent


def default_config_paths() -> tuple[Path, Path]:
    """返回仓库内默认的材料单价表与工时定额表路径。"""
    return (_REPO_ROOT / "config" / "materials.json", _REPO_ROOT / "config" / "labor_rates.json")


@runtime_checkable
class StageExecutor(Protocol):
    """子代理阶段执行协议（hermes 接入点）。"""

    def run_stage(self, stage: str, payload: dict) -> dict:  # pragma: no cover - protocol
        ...


class InlineStageExecutor:
    """进程内阶段执行器（默认实现，零依赖）。"""

    def __init__(
        self,
        *,
        material_id: str | None = None,
        scrap_rate: float = 0.15,
        part_count: float = 1.0,
        materials: dict[str, MaterialSpec] | None = None,
        processes=None,
    ) -> None:
        self.material_id = material_id
        self.scrap_rate = scrap_rate
        self.part_count = part_count
        self._materials = materials
        self._processes = processes

    def _materials_map(self) -> dict[str, MaterialSpec]:
        if self._materials is None:
            materials_path, _ = default_config_paths()
            self._materials = load_materials(materials_path)
        return self._materials

    def _process_list(self):
        if self._processes is None:
            _, labor_path = default_config_paths()
            self._processes = load_processes(labor_path)
        return self._processes

    def run_stage(self, stage: str, payload: dict) -> dict:
        if stage == "features":
            doc = read_dxf(payload["path"])
            features = extract_features(doc)
            return {
                "features": features.as_dict(),
                "source": {
                    "path": doc.source,
                    "file_name": Path(doc.source).name,
                    "dxf_version": doc.version,
                    "units": doc.units,
                },
            }

        if stage == "material_cost":
            features = FeatureSummary.from_dict(payload["features"])
            material_id = payload.get("material_id") or self.material_id
            if not material_id:
                raise ValueError("material_cost 阶段缺少 material_id")
            spec = resolve_material(self._materials_map(), material_id)
            line = compute_material_cost(
                features, spec, scrap_rate=float(payload.get("scrap_rate", self.scrap_rate))
            )
            return {"line": line}

        if stage == "labor":
            features = FeatureSummary.from_dict(payload["features"])
            lines = compute_labor_cost(
                features,
                self._process_list(),
                part_count=float(payload.get("part_count", self.part_count)),
            )
            return {"lines": lines}

        raise ValueError(f"未知阶段: {stage}（支持 features / material_cost / labor）")


def _features_stage(executor: StageExecutor, path: Path) -> tuple[dict, dict]:
    result = executor.run_stage("features", {"path": str(path)})
    if not isinstance(result, dict) or "features" not in result:
        raise ValueError(f"features 阶段返回缺少 features 字段: {result!r}")
    source = result.get("source") or {"path": str(path), "file_name": path.name}
    return result["features"], source


def _quote_from_features(
    *,
    executor: StageExecutor,
    path: Path,
    feature_payload: dict,
    source: dict,
    material_id: str,
    scrap_rate: float,
    tax_rate: float,
    currency: str,
    part_count: float,
    generated_at: str | None,
    extra_notes: Iterable[str] | None,
) -> dict[str, Any]:
    material_result = executor.run_stage(
        "material_cost",
        {
            "path": str(path),
            "features": feature_payload,
            "material_id": material_id,
            "scrap_rate": scrap_rate,
        },
    )
    if not isinstance(material_result, dict) or "line" not in material_result:
        raise ValueError(f"material_cost 阶段返回缺少 line 字段: {material_result!r}")
    labor_result = executor.run_stage(
        "labor",
        {"path": str(path), "features": feature_payload, "part_count": part_count},
    )
    if not isinstance(labor_result, dict) or "lines" not in labor_result:
        raise ValueError(f"labor 阶段返回缺少 lines 字段: {labor_result!r}")
    return build_quote(
        source=source,
        features=FeatureSummary.from_dict(feature_payload),
        material=material_result["line"],
        labor=labor_result["lines"],
        tax_rate=tax_rate,
        currency=currency,
        generated_at=generated_at,
        extra_notes=extra_notes,
    )


def process_file(
    path: str | Path,
    *,
    material_id: str,
    materials: dict[str, MaterialSpec] | None = None,
    processes=None,
    scrap_rate: float = 0.15,
    tax_rate: float = 0.13,
    currency: str = "CNY",
    part_count: float = 1.0,
    generated_at: str | None = None,
    stage_executor: StageExecutor | None = None,
    extra_notes: Iterable[str] | None = None,
) -> dict[str, Any]:
    """对单个 DXF 产出报价单字典（三阶段顺序执行：特征 → 材料 → 工时）。"""
    executor = stage_executor or InlineStageExecutor(
        material_id=material_id,
        scrap_rate=scrap_rate,
        part_count=part_count,
        materials=materials,
        processes=processes,
    )
    file_path = Path(path)
    feature_payload, source = _features_stage(executor, file_path)
    return _quote_from_features(
        executor=executor,
        path=file_path,
        feature_payload=feature_payload,
        source=source,
        material_id=material_id,
        scrap_rate=scrap_rate,
        tax_rate=tax_rate,
        currency=currency,
        part_count=part_count,
        generated_at=generated_at,
        extra_notes=extra_notes,
    )


def run_batch(
    paths: Sequence[str | Path],
    *,
    material_id: str,
    materials: dict[str, MaterialSpec] | None = None,
    processes=None,
    scrap_rate: float = 0.15,
    tax_rate: float = 0.13,
    currency: str = "CNY",
    part_count: float = 1.0,
    max_workers: int | None = None,
    generated_at: str | None = None,
    stage_executor: StageExecutor | None = None,
    extra_notes: Iterable[str] | None = None,
) -> dict[str, Any]:
    """批量处理：先并行解析全部文件，再并行计算各文件成本/工时；失败按文件隔离。"""
    file_paths = [Path(item) for item in paths]
    if not file_paths:
        return {"quotes": [], "errors": []}

    materials_map = materials
    if materials_map is None:
        materials_path, _ = default_config_paths()
        materials_map = load_materials(materials_path)
    process_list = processes
    if process_list is None:
        _, labor_path = default_config_paths()
        process_list = load_processes(labor_path)

    resolve_material(materials_map, material_id)  # 未知材料在批量开始前即失败

    executor = stage_executor or InlineStageExecutor(
        material_id=material_id,
        scrap_rate=scrap_rate,
        part_count=part_count,
        materials=materials_map,
        processes=process_list,
    )
    workers = max_workers if max_workers and max_workers > 0 else min(8, len(file_paths))

    # 阶段一：解析 + 特征（文件级并行）
    feature_payloads: list[dict | None] = [None] * len(file_paths)
    sources: list[dict | None] = [None] * len(file_paths)
    quotes: list[dict[str, Any] | None] = [None] * len(file_paths)
    errors: list[dict[str, str]] = []

    def _parse(index: int) -> None:
        target = file_paths[index]
        try:
            feature_payloads[index], sources[index] = _features_stage(executor, target)
        except Exception as exc:  # noqa: BLE001 - 单文件失败必须被隔离
            errors.append({"path": str(target), "error": f"{type(exc).__name__}: {exc}"})

    def _cost(index: int) -> None:
        target = file_paths[index]
        feature_payload = feature_payloads[index]
        if feature_payload is None:
            return
        try:
            quotes[index] = _quote_from_features(
                executor=executor,
                path=target,
                feature_payload=feature_payload,
                source=sources[index] or {"path": str(target), "file_name": target.name},
                material_id=material_id,
                scrap_rate=scrap_rate,
                tax_rate=tax_rate,
                currency=currency,
                part_count=part_count,
                generated_at=generated_at,
                extra_notes=extra_notes,
            )
        except Exception as exc:  # noqa: BLE001 - 单文件失败必须被隔离
            errors.append({"path": str(target), "error": f"{type(exc).__name__}: {exc}"})

    def _run(function) -> None:
        if workers == 1:
            for index in range(len(file_paths)):
                function(index)
            return
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(function, range(len(file_paths))))

    _run(_parse)
    _run(_cost)

    return {
        "quotes": [quote for quote in quotes if quote is not None],
        "errors": sorted(errors, key=lambda item: item["path"]),
    }
