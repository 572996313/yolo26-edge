# -*- coding: utf-8 -*-
"""tools/split_dataset.py — 把 Roboflow 导出或散装标注整理成 YOLO 数据集并校验

用法（在 yolo26-edge 目录下运行）：
  1) Roboflow 导出目录（自动识别 train/valid/images 等结构）：
       .venv\\Scripts\\python.exe tools\\split_dataset.py --export-dir D:\\downloads\\coal_truck.v1i.yolov8
  2) 散装图片 + 标签目录（按 --val-ratio 随机划分 train/val）：
       .venv\\Scripts\\python.exe tools\\split_dataset.py --images-dir D:\\imgs --labels-dir D:\\labels

输出（默认 datasets/coal_truck）：
  images/{train,val,test}/ 与 labels/{train,val,test}/
  data.yaml                 单类：0 -> coal_truck
"""
from __future__ import annotations

import argparse
import random
import shutil
import sys
from pathlib import Path

from common import (
    DEFAULT_CLASS_NAME,
    DEFAULT_DATASET_DIR,
    IMAGE_EXTS,
    PROJECT_ROOT,
    iter_files,
    parse_yolo_box_line,
    resolve_path,
)

SPLIT_DIR_NAMES = ("train", "valid", "val", "test")
CANONICAL_SPLIT = {"train": "train", "valid": "val", "val": "val", "test": "test"}

# 一条样本：(图片路径, 标签路径, 相对图片目录的路径)
Sample = tuple[Path, Path, Path]


def load_samples(images_dir: Path, labels_dir: Path) -> tuple[list[Sample], list[Path]]:
    """扫描 images_dir 下所有图片，返回 (样本列表, 孤立标签列表)"""
    image_paths = iter_files(images_dir, IMAGE_EXTS, recursive=True)
    samples: list[Sample] = []
    expected_labels: set[Path] = set()
    for image_path in image_paths:
        relative = image_path.relative_to(images_dir)
        label_relative = relative.with_suffix(".txt")
        samples.append((image_path, labels_dir / label_relative, relative))
        expected_labels.add(label_relative)

    orphan_labels: list[Path] = []
    if labels_dir.is_dir():
        for label_path in iter_files(labels_dir, (".txt",), recursive=True):
            if label_path.relative_to(labels_dir) not in expected_labels:
                orphan_labels.append(label_path)
    return samples, orphan_labels


def random_split_samples(
    samples: list[Sample], val_ratio: float, seed: int
) -> tuple[list[Sample], list[Sample]]:
    shuffled = list(samples)
    random.Random(seed).shuffle(shuffled)
    if len(shuffled) < 2:
        return shuffled, []
    val_count = int(round(len(shuffled) * val_ratio))
    val_count = max(1, min(val_count, len(shuffled) - 1))
    return shuffled[val_count:], shuffled[:val_count]


def validate_label_file(label_path: Path) -> tuple[int, list[str]]:
    """校验单个 YOLO 标签文件，返回 (框数量, 错误列表)"""
    errors: list[str] = []
    boxes = 0
    try:
        text = label_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return 0, [f"读取失败 {label_path}: {exc}"]
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parsed = parse_yolo_box_line(line)
        where = f"{label_path.name}:{line_no}"
        if parsed is None:
            errors.append(f"{where} 不是合法的 5 列 YOLO 行: {line!r}")
            continue
        cls, cx, cy, width, height = parsed
        if cls != 0:
            errors.append(f"{where} 类别编号是 {cls}，单类数据集必须为 0（coal_truck）")
            continue
        if width <= 0 or height <= 0:
            errors.append(f"{where} 宽高必须大于 0: w={width}, h={height}")
            continue
        if not (-1e-4 <= cx <= 1 + 1e-4 and -1e-4 <= cy <= 1 + 1e-4):
            errors.append(f"{where} 中心点未归一化到 0~1: cx={cx}, cy={cy}")
            continue
        if (
            cx - width / 2 < -0.002
            or cy - height / 2 < -0.002
            or cx + width / 2 > 1.002
            or cy + height / 2 > 1.002
        ):
            errors.append(f"{where} 框超出图片边界: cx={cx}, cy={cy}, w={width}, h={height}")
            continue
        boxes += 1
    return boxes, errors


def find_export_layout(export_dir: Path) -> dict[str, tuple[Path, Path]]:
    """识别常见 Roboflow YOLO 导出结构，返回 {拆分名: (images_dir, labels_dir)}"""
    layout: dict[str, tuple[Path, Path]] = {}
    # 结构 A：<export>/<split>/images 与 <export>/<split>/labels
    for raw_name in SPLIT_DIR_NAMES:
        images_dir = export_dir / raw_name / "images"
        if images_dir.is_dir():
            layout[CANONICAL_SPLIT[raw_name]] = (images_dir, export_dir / raw_name / "labels")
    # 结构 B：<export>/images/<split> 与 <export>/labels/<split>
    for raw_name in SPLIT_DIR_NAMES:
        images_dir = export_dir / "images" / raw_name
        if images_dir.is_dir():
            layout.setdefault(CANONICAL_SPLIT[raw_name], (images_dir, export_dir / "labels" / raw_name))
    # 结构 C：散装 <export>/images 与 <export>/labels
    if not layout and (export_dir / "images").is_dir():
        if iter_files(export_dir / "images", IMAGE_EXTS):
            layout["flat"] = (export_dir / "images", export_dir / "labels")
    return layout


def resolve_export_layout(export_dir: Path) -> dict[str, tuple[Path, Path]]:
    layout = find_export_layout(export_dir)
    if layout:
        return layout
    children = [path for path in export_dir.iterdir() if path.is_dir()] if export_dir.is_dir() else []
    if len(children) == 1:
        return find_export_layout(children[0])
    return {}


def build_splits_from_layout(
    layout: dict[str, tuple[Path, Path]], val_ratio: float, seed: int
) -> tuple[dict[str, list[Sample]], list[Path]]:
    splits: dict[str, list[Sample]] = {}
    orphans: list[Path] = []
    if "flat" in layout:
        samples, orphan_labels = load_samples(*layout["flat"])
        train_samples, val_samples = random_split_samples(samples, val_ratio, seed)
        splits["train"] = train_samples
        splits["val"] = val_samples
        orphans.extend(orphan_labels)
        return splits, orphans

    for split_name, (images_dir, labels_dir) in layout.items():
        samples, orphan_labels = load_samples(images_dir, labels_dir)
        splits[split_name] = samples
        orphans.extend(orphan_labels)

    if "train" in splits and "val" not in splits:
        train_samples, val_samples = random_split_samples(splits["train"], val_ratio, seed)
        splits["train"] = train_samples
        splits["val"] = val_samples
    return splits, orphans


def validate_splits(splits: dict[str, list[Sample]]) -> tuple[dict[str, dict[str, int]], list[str]]:
    errors: list[str] = []
    stats: dict[str, dict[str, int]] = {}
    for split_name, samples in splits.items():
        with_label = missing_label = empty_label = boxes = 0
        for _image_path, label_path, _relative in samples:
            if not label_path.is_file():
                missing_label += 1
                continue
            with_label += 1
            box_count, label_errors = validate_label_file(label_path)
            if label_errors:
                errors.extend(label_errors)
                continue
            if box_count == 0:
                empty_label += 1
            boxes += box_count
        stats[split_name] = {
            "images": len(samples),
            "with_label": with_label,
            "missing_label": missing_label,
            "empty_label": empty_label,
            "boxes": boxes,
        }
    return stats, errors


def copy_split(out_dir: Path, split_name: str, samples: list[Sample]) -> None:
    images_out = out_dir / "images" / split_name
    labels_out = out_dir / "labels" / split_name
    images_out.mkdir(parents=True, exist_ok=True)
    labels_out.mkdir(parents=True, exist_ok=True)
    for image_path, label_path, relative in samples:
        target_image = images_out / relative
        target_image.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(image_path, target_image)
        if label_path.is_file():
            target_label = labels_out / relative.with_suffix(".txt")
            target_label.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(label_path, target_label)


def dataset_yaml_path(out_dir: Path) -> str:
    """给 data.yaml 的 path 字段：项目内用相对项目根的路径，项目外用绝对路径"""
    try:
        relative = out_dir.resolve().relative_to(PROJECT_ROOT)
        return "./" + relative.as_posix()
    except ValueError:
        return out_dir.resolve().as_posix()


def main() -> int:
    parser = argparse.ArgumentParser(description="整理并校验 YOLO 煤车数据集（单类 coal_truck）")
    parser.add_argument("--export-dir", help="Roboflow 导出的 YOLO 目录（含 train/valid/images 等）")
    parser.add_argument("--images-dir", help="散装图片目录（与 --labels-dir 搭配）")
    parser.add_argument("--labels-dir", help="散装标签目录（.txt 与图片同名）")
    parser.add_argument(
        "--out", default=str(DEFAULT_DATASET_DIR), help="输出数据集目录（默认 datasets/coal_truck）"
    )
    parser.add_argument("--val-ratio", type=float, default=0.2, help="随机划分时验证集比例（默认 0.2）")
    parser.add_argument("--seed", type=int, default=42, help="随机划分种子")
    parser.add_argument("--class-name", default=DEFAULT_CLASS_NAME, help="单类名称（默认 coal_truck）")
    parser.add_argument("--clean", action="store_true", help="先清空输出目录下的 images/ 与 labels/ 再写入")
    args = parser.parse_args()

    if not (0 < args.val_ratio < 1):
        parser.error("--val-ratio 必须在 0~1 之间")

    layout: dict[str, tuple[Path, Path]] = {}
    if args.export_dir:
        export_dir = resolve_path(args.export_dir)
        if not export_dir.is_dir():
            print(f"[错误] 导出目录不存在: {export_dir}")
            return 1
        layout = resolve_export_layout(export_dir)
        if not layout:
            print(f"[错误] 没有在 {export_dir} 识别出 YOLO 数据集结构")
            print("       期望看到 train/images（以及 valid/images 或 val/images）")
            return 1
    elif args.images_dir and args.labels_dir:
        images_dir = resolve_path(args.images_dir)
        labels_dir = resolve_path(args.labels_dir)
        if not images_dir.is_dir() or not labels_dir.is_dir():
            print(f"[错误] 图片或标签目录不存在: {images_dir} / {labels_dir}")
            return 1
        layout = {"flat": (images_dir, labels_dir)}
    else:
        parser.error("请提供 --export-dir，或同时提供 --images-dir 与 --labels-dir")

    splits, orphan_labels = build_splits_from_layout(layout, args.val_ratio, args.seed)
    if not splits.get("train"):
        print("[错误] 训练集为空，请检查导出目录 / 图片目录")
        return 1
    if not splits.get("val"):
        print("[错误] 验证集为空：请确认图片至少 2 张，或导出目录里有 valid/val 划分")
        return 1

    stats, errors = validate_splits(splits)
    total_with_label = sum(item["with_label"] for item in stats.values())
    if total_with_label == 0:
        errors.append("所有图片都没有找到同名 .txt 标签，请检查 labels 路径是否放对")
    if orphan_labels:
        print(f"[提示] 发现 {len(orphan_labels)} 个没有对应图片的孤立标签（不会复制）：")
        for path in orphan_labels[:5]:
            print(f"       {path}")
    if errors:
        print(f"[失败] 标签校验发现 {len(errors)} 个问题，未写入数据集。前 20 条：")
        for message in errors[:20]:
            print(f"  - {message}")
        if len(errors) > 20:
            print(f"  ... 其余 {len(errors) - 20} 条省略")
        return 1

    out_dir = resolve_path(args.out)
    if args.clean:
        for sub_name in ("images", "labels"):
            shutil.rmtree(out_dir / sub_name, ignore_errors=True)
    else:
        existing = iter_files(out_dir / "images", IMAGE_EXTS, recursive=True)
        if existing:
            print(f"[提示] {out_dir / 'images'} 已有 {len(existing)} 张图，本次为覆盖写入；要彻底清理可加 --clean")

    for split_name in ("train", "val", "test"):
        if splits.get(split_name):
            copy_split(out_dir, split_name, splits[split_name])

    data_yaml = out_dir / "data.yaml"
    yaml_lines = [
        "# 煤车检测数据集（单类）—— 由 tools/split_dataset.py 生成",
        f"path: {dataset_yaml_path(out_dir)}",
        "train: images/train",
        "val: images/val",
    ]
    if splits.get("test"):
        yaml_lines.append("test: images/test")
    yaml_lines += ["", "names:", f"  0: {args.class_name}"]
    data_yaml.write_text("\n".join(yaml_lines) + "\n", encoding="utf-8")

    print("[完成] 数据集已整理：")
    for split_name in ("train", "val", "test"):
        if split_name in stats:
            item = stats[split_name]
            print(
                f"  {split_name:<5} 图片 {item['images']:>4} 张 | 有标签 {item['with_label']:>4} 张"
                f" | 无标签(背景) {item['missing_label']:>3} 张 | 空标签 {item['empty_label']:>3} 张"
                f" | 框 {item['boxes']:>5}"
            )
    print(f"  data.yaml: {data_yaml}")
    print(f"  输出目录 : {out_dir}")
    print("  下一步  : .venv\\Scripts\\python.exe tools\\train_coal_truck.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
