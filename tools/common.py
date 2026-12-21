# -*- coding: utf-8 -*-
"""tools/common.py — 煤车数据集工具共用的路径与 YOLO 标签解析"""
from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET_DIR = PROJECT_ROOT / "datasets" / "coal_truck"
DEFAULT_CLASS_NAME = "coal_truck"

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
VIDEO_EXTS = (".mp4", ".avi", ".mov", ".mkv", ".flv", ".wmv", ".m4v", ".ts", ".webm")


def resolve_path(value: str | Path) -> Path:
    """把命令行里的相对路径按当前工作目录补全为绝对路径"""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    return path


def iter_files(directory: Path, exts: tuple[str, ...], recursive: bool = False) -> list[Path]:
    if not directory.is_dir():
        return []
    iterator = directory.rglob("*") if recursive else directory.iterdir()
    return sorted(
        path for path in iterator
        if path.is_file() and path.suffix.lower() in exts
    )


def parse_yolo_box_line(line: str) -> tuple[int, float, float, float, float] | None:
    """解析一行 YOLO 检测标签 -> (cls, cx, cy, w, h)；格式不对返回 None"""
    parts = line.split()
    if len(parts) != 5:
        return None
    try:
        cls = int(float(parts[0]))
        cx, cy, width, height = (float(value) for value in parts[1:])
    except ValueError:
        return None
    return cls, cx, cy, width, height
