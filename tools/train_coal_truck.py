# -*- coding: utf-8 -*-
"""tools/train_coal_truck.py — 用 yolo26n 训练单类煤车检测模型

默认参数优先“先跑通”：yolo26n.pt + epochs=50 + 输入尺寸 512 + batch=8，自动选 GPU/CPU。
输出：runs/detect/coal_truck/weights/best.pt

用法（在 yolo26-edge 目录下运行）：
    .venv\\Scripts\\python.exe tools\\train_coal_truck.py
    .venv\\Scripts\\python.exe tools\\train_coal_truck.py --epochs 100 --imgsz 640 --device cpu
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from common import DEFAULT_DATASET_DIR, PROJECT_ROOT, resolve_path


def resolve_model_path(model_arg: str) -> str:
    candidate = Path(model_arg).expanduser()
    if candidate.is_file():
        return str(candidate.resolve())
    project_candidate = PROJECT_ROOT / model_arg
    if project_candidate.is_file():
        return str(project_candidate)
    return model_arg


def pick_device(device_arg: str | None) -> str:
    if device_arg:
        return device_arg
    try:
        import torch
        return "0" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def main() -> int:
    parser = argparse.ArgumentParser(description="训练单类煤车检测模型（YOLO26）")
    parser.add_argument("--data", default=str(DEFAULT_DATASET_DIR / "data.yaml"), help="data.yaml 路径")
    parser.add_argument(
        "--model", default="yolo26n.pt", help="起点权重（默认项目内 yolo26n.pt；也可用 yolo26s.pt 等）"
    )
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--imgsz", type=int, default=512)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--device", default=None, help="cpu / 0 / 0,1（默认自动：有 CUDA 用 0，否则 cpu）")
    parser.add_argument("--workers", type=int, default=2, help="DataLoader 线程数（Windows/CPU 建议 1~2）")
    parser.add_argument("--name", default="coal_truck", help="runs/detect 下的实验名")
    parser.add_argument("--exist-ok", action="store_true", help="允许覆盖同名实验目录（默认自动递增 name2/name3）")
    parser.add_argument("--cache", action="store_true", help="把图片缓存到内存/磁盘，加速但占内存")
    parser.add_argument("--patience", type=int, default=30, help="早停耐心轮数")
    parser.add_argument("--export-onnx", action="store_true", help="训练完顺带把 best.pt 导出 ONNX")
    parser.add_argument("--opset", type=int, default=12)
    args = parser.parse_args()

    data_yaml = resolve_path(args.data)
    if not data_yaml.is_file():
        print(f"[错误] 找不到数据集配置: {data_yaml}")
        print("请先运行 tools/split_dataset.py 生成 data.yaml（步骤见 tools/README.md）")
        return 1

    model_arg = resolve_model_path(args.model)
    device = pick_device(args.device)

    import torch
    if device == "cpu":
        print(f"[提示] 当前使用 CPU 训练（torch {torch.__version__}, cuda={torch.cuda.is_available()}）。")
        print("       CPU 训练较慢：建议先用默认 50 轮 / imgsz 512 试跑；或换有 GPU 的机器 / 免费云 GPU。")
    elif not torch.cuda.is_available():
        print(f"[警告] 指定了 device={device}，但当前 torch 无 CUDA（{torch.__version__}），训练会失败或回退 CPU。")

    os.chdir(PROJECT_ROOT)   # data.yaml 里的 path 相对项目根目录
    from ultralytics import YOLO

    project_dir = PROJECT_ROOT / "runs" / "detect"
    print(f"[训练] model={model_arg}  data={data_yaml}  device={device}")
    print(f"       epochs={args.epochs}  imgsz={args.imgsz}  batch={args.batch}  project={project_dir}")
    model = YOLO(model_arg)
    model.train(
        data=str(data_yaml),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=device,
        workers=args.workers,
        project=str(project_dir),
        name=args.name,
        exist_ok=args.exist_ok,
        cache=args.cache,
        patience=args.patience,
        pretrained=True,
        verbose=True,
    )

    trainer = getattr(model, "trainer", None)
    save_dir = Path(getattr(trainer, "save_dir", project_dir / args.name))
    best_weight = save_dir / "weights" / "best.pt"
    print("\n[完成] 训练结束")
    print(f"  实验目录: {save_dir}")
    print(f"  best.pt : {best_weight}  (存在={best_weight.is_file()})")
    print("  接入边缘程序：把 config.coal-truck.yaml 里的 model.weights 指到上面的 best.pt，")
    print("  然后运行: .venv\\Scripts\\python.exe edge_agent.py -c config.coal-truck.yaml")

    if args.export_onnx and best_weight.is_file():
        print("\n[导出] ONNX ...")
        export_model = YOLO(str(best_weight))
        exported = export_model.export(
            format="onnx", imgsz=args.imgsz, opset=args.opset, simplify=True
        )
        print(f"  ONNX: {exported}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
