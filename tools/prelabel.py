# -*- coding: utf-8 -*-
"""tools/prelabel.py — 用现成车辆模型给煤车图片做预标注（truck -> coal_truck 单类）

输出目录（扁平结构，可直接整包上传 Roboflow 再修正）：
    datasets/coal_truck/prelabel/
        xxx.jpg
        xxx.txt     # 每行: 0 cx cy w h（已归一化，类别 0 = coal_truck）

用法示例（在 yolo26-edge 目录下运行）：
    .venv\\Scripts\\python.exe tools\\prelabel.py
    .venv\\Scripts\\python.exe tools\\prelabel.py --source D:\\pics --conf 0.2

说明：预标注只是省手工拉框的起点，模型漏检的煤车、框歪的都要在 Roboflow 里补齐/修正。
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np

from common import IMAGE_EXTS, PROJECT_ROOT, resolve_path

DEFAULT_SOURCE_DIR = PROJECT_ROOT / "datasets" / "coal_truck" / "raw"
DEFAULT_OUT_DIR = PROJECT_ROOT / "datasets" / "coal_truck" / "prelabel"
DEFAULT_WEIGHTS = PROJECT_ROOT / "vehicle_yolov8s.pt"
TARGET_CLASS_ID = 0   # 与 data.yaml 的 names 顺序一致：0 = coal_truck


def choose_truck_class_ids(names: dict, override: list[int] | None) -> list[int]:
    if override:
        return override
    return [int(index) for index, name in names.items() if "truck" in str(name).lower()]


def list_images(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    return sorted(
        path for path in source.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS
    )


def load_bgr(path: Path):
    data = np.fromfile(str(path), dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def format_label(xywhn) -> str:
    lines: list[str] = []
    for cx, cy, width, height in xywhn:
        if width <= 0 or height <= 0:
            continue
        cx = min(max(float(cx), 0.0), 1.0)
        cy = min(max(float(cy), 0.0), 1.0)
        width = min(float(width), 1.0)
        height = min(float(height), 1.0)
        lines.append(f"{TARGET_CLASS_ID} {cx:.6f} {cy:.6f} {width:.6f} {height:.6f}")
    return "\n".join(lines) + ("\n" if lines else "")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="用 vehicle_yolov8s.pt 把图片里的 truck 预标成 coal_truck（YOLO txt）"
    )
    parser.add_argument("--source", default=str(DEFAULT_SOURCE_DIR), help="图片目录或单张图片")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="预标注输出目录（图片+txt 扁平存放）")
    parser.add_argument("--weights", default=str(DEFAULT_WEIGHTS), help="用于预标注的权重")
    parser.add_argument("--conf", type=float, default=0.25, help="预标注置信度阈值（默认 0.25）")
    parser.add_argument("--imgsz", type=int, default=640, help="预标注推理尺寸（默认 640）")
    parser.add_argument("--device", default=None, help="cpu / 0（默认自动）")
    parser.add_argument(
        "--class-ids",
        default=None,
        help="手动物体类别编号，逗号分隔；不传则自动选类别名里含 truck 的类",
    )
    parser.add_argument("--include-empty", action="store_true", help="没有检出卡车的图也保留（空 txt = 背景负样本）")
    parser.add_argument("--overwrite", action="store_true", help="覆盖输出目录里已有的同名标签")
    args = parser.parse_args()

    source = resolve_path(args.source)
    out_dir = resolve_path(args.out)
    weights = resolve_path(args.weights)
    if not source.exists():
        print(f"[错误] 找不到输入: {source}")
        return 1
    if not weights.is_file():
        print(f"[错误] 找不到预标注权重: {weights}")
        return 1
    images = list_images(source)
    if not images:
        print(f"[错误] {source} 下没有图片（支持 {', '.join(IMAGE_EXTS)}）")
        return 1

    import torch
    from ultralytics import YOLO

    device = args.device or ("0" if torch.cuda.is_available() else "cpu")
    model = YOLO(str(weights))
    names = dict(getattr(model, "names", {}) or {})
    override = None
    if args.class_ids:
        try:
            override = [int(part) for part in args.class_ids.split(",") if part.strip() != ""]
        except ValueError:
            print(f"[错误] --class-ids 必须是逗号分隔的整数: {args.class_ids}")
            return 1
    truck_ids = choose_truck_class_ids(names, override)
    if not truck_ids:
        print(f"[错误] 模型 {weights.name} 的类别里没有名字含 truck 的类: {names}")
        print("       可用 --class-ids 手动指定类别编号")
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[预标注] 权重={weights.name}  设备={device}  阈值={args.conf}")
    print(f"         选用类别: {', '.join(f'{index}={names.get(index)}' for index in truck_ids)} -> 写入类别 0")
    print(f"         输入 {len(images)} 张 -> 输出 {out_dir}")

    used_stems: set[str] = set()
    processed = skipped = saved_with_boxes = saved_empty = 0
    total_boxes = 0
    for index, image_path in enumerate(images, 1):
        stem = image_path.stem
        if stem in used_stems:
            stem = f"{stem}_{index}"
        used_stems.add(stem)
        label_path = out_dir / f"{stem}.txt"
        image_out = out_dir / f"{stem}{image_path.suffix.lower()}"
        if label_path.exists() and not args.overwrite:
            skipped += 1
            continue
        image_bgr = load_bgr(image_path)
        if image_bgr is None:
            print(f"[跳过] 读图失败: {image_path}")
            skipped += 1
            continue
        processed += 1
        results = model.predict(
            source=image_bgr,
            conf=args.conf,
            imgsz=args.imgsz,
            device=device,
            classes=truck_ids,
            verbose=False,
        )
        boxes = results[0].boxes if results else None
        if boxes is not None and len(boxes):
            xywhn = boxes.xywhn.cpu().numpy()
        else:
            xywhn = np.zeros((0, 4), dtype=np.float32)
        label_text = format_label(xywhn)
        box_count = label_text.count("\n")
        if box_count == 0 and not args.include_empty:
            saved_empty += 1
            continue
        label_path.write_text(label_text, encoding="utf-8")
        shutil.copy2(image_path, image_out)
        total_boxes += box_count
        if box_count:
            saved_with_boxes += 1
        else:
            saved_empty += 1
        if index % 20 == 0 or index == len(images):
            print(f"  进度 {index}/{len(images)}  已保存 {saved_with_boxes} 张(有框)  框 {total_boxes}")

    print(
        f"[完成] 处理 {processed} 张 | 跳过(已存在) {skipped} 张 | "
        f"保存 {saved_with_boxes} 张有框 + {saved_empty} 张空图 | 共 {total_boxes} 个框"
    )
    print(f"       输出目录: {out_dir}")
    print("       下一步: 把该目录下的图片和 txt 一起打包成 zip，上传到 Roboflow 项目后人工修正")
    return 0


if __name__ == "__main__":
    sys.exit(main())
