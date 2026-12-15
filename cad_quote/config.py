"""配置读取的公共工具（单价表 / 工时定额表）。

口径统一：配置值一律外置 JSON，代码内不硬编码商务数值；读取时校验字段类型与
取值范围，错误信息指到具体键，便于按 `provenance` 追溯。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

__all__ = ["ConfigError", "load_json", "require_number", "require_text"]


class ConfigError(ValueError):
    """配置缺失/字段非法（含未知物料、未知工序、单位不支持等）。"""


def load_json(path: str | Path) -> tuple[dict[str, Any], str]:
    """读取 JSON 配置文件，返回 ``(内容, 可用于 provenance 的短路径)``。"""
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"无法读取配置文件 {file_path}: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件 {file_path} 不是合法 JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ConfigError(f"配置文件 {file_path} 顶层必须是 JSON 对象")
    try:
        display = file_path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        display = file_path.name
    return payload, display


def require_text(payload: dict[str, Any], key: str, context: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{context} 缺少字符串字段 {key}")
    return value.strip()


def require_number(
    payload: dict[str, Any],
    key: str,
    context: str,
    *,
    minimum: float | None = None,
    allow_zero: bool = True,
) -> float:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{context} 缺少数值字段 {key}")
    number = float(value)
    if minimum is not None and number < minimum:
        raise ConfigError(f"{context} 的 {key} 不得小于 {minimum}，实际 {number}")
    if not allow_zero and number == 0:
        raise ConfigError(f"{context} 的 {key} 不得为 0")
    return number