# -*- coding: utf-8 -*-
"""tools/package_prelabel.py — 把预标注目录打成 Roboflow 上传用的 zip

产物（默认 datasets/coal_truck/）：
    coal_truck_images.zip                 只含图片，先上传图片用
    coal_truck_prelabel_annotations.zip   只含 txt + data.yaml，再上传标注用
    coal_truck_prelabel_bundle.zip        图片 + txt + data.yaml（一次性导入/备份）

用法（在 yolo26-edge 目录下运行）：
    .venv\\Scripts\\python.exe tools\\package_prelabel.py
    .venv\\Scripts\\python.exe tools\\package_prelabel.py --source datasets\\coal_truck\\prelabel

说明：预标注来自现有车辆模型（truck -> 0 coal_truck），只是手工修框的起点；
上传 Roboflow 后需人工修正/补框，再导出 YOLOv8 格式交给 tools/split_dataset.py。
"""
from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

from common import (
    DEFAULT_CLASS_NAME,
    DEFAULT_DATASET_DIR,
    IMAGE_EXTS,
    iter_files,
    parse_yolo_box_line,
    resolve_path,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="把预标注目录（图片+txt）打包成 Roboflow 上传用 zip")
    parser.add_argument(
        "--source", default=str(DEFAULT_DATASET_DIR / "prelabel"), help="预标注目录（图片与同名 txt 同目录）"
    )
    parser.add_argument("--out", default=str(DEFAULT_DATASET_DIR), help="zip 输出目录")
    parser.add_argument("--prefix", default="coal_truck", help="zip 文件名前缀")
    parser.add_argument("--class-name", default=DEFAULT_CLASS_NAME, help="类别名（默认 coal_truck）")
    args = parser.parse_args()

    source = resolve_path(args.source)
    out_dir = resolve_path(args.out)
    if not source.is_dir():
        print(f"[错误] 预标注目录不存在: {source}")
        return 1
    images = iter_files(source, IMAGE_EXTS)
    if not images:
        print(f"[错误] {source} 下没有图片")
        return 1

    labeled: list[tuple[Path, Path, int]] = []
    unlabeled_images: list[Path] = []
    error_files: list[str] = []
    total_boxes = 0
    for image_path in images:
        label_path = image_path.with_suffix(".txt")
        if not label_path.is_file():
            unlabeled_images.append(image_path)
            continue
        box_count = 0
        for line in label_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            parsed = parse_yolo_box_line(line)
            if parsed is None:
                error_files.append(f"{label_path.name}: {line!r}")
            else:
                box_count += 1
        labeled.append((image_path, label_path, box_count))
        total_boxes += box_count

    data_yaml_text = (
        "# 预标注上传辅助文件（Roboflow 导入 YOLO 标注用于识别类别名）\n"
        "train: images\n"
        "val: images\n"
        "names:\n"
        f"  0: {args.class_name}\n"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    images_zip = out_dir / f"{args.prefix}_images.zip"
    annotations_zip = out_dir / f"{args.prefix}_prelabel_annotations.zip"
    bundle_zip = out_dir / f"{args.prefix}_prelabel_bundle.zip"

    with zipfile.ZipFile(images_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for image_path in images:
            zf.write(image_path, image_path.name)
    with zipfile.ZipFile(annotations_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("data.yaml", data_yaml_text)
        for _image_path, label_path, _box_count in labeled:
            zf.write(label_path, label_path.name)
    with zipfile.ZipFile(bundle_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("data.yaml", data_yaml_text)
        for image_path in images:
            zf.write(image_path, image_path.name)
        for _image_path, label_path, _box_count in labeled:
            zf.write(label_path, label_path.name)

    print(f"[完成] 图片 {len(images)} 张 | 有标签 {len(labeled)} 张 | 无同名 txt {len(unlabeled_images)} 张 | 共 {total_boxes} 个框")
    if unlabeled_images:
        print("  没有 txt 的图片（可在 Roboflow 里手动补框）:")
        for path in unlabeled_images[:10]:
            print(f"    - {path.name}")
    if error_files:
        print(f"[警告] {len(error_files)} 行标签格式不合法（已保留原 txt，Roboflow 导入会跳过/报错）:")
        for message in error_files[:10]:
            print(f"    - {message}")
    print(f"  {images_zip.name}")
    print(f"  {annotations_zip.name}")
    print(f"  {bundle_zip.name}")
    print(f"  输出目录: {out_dir}")
    print("  Roboflow 用法：新建 Object Detection 项目，类别 coal_truck；先上传 images.zip，")
    print("  再用 prelabel_annotations.zip 上传标注（类别 0=coal_truck），人工修正/补框后导出。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
