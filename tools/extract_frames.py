# -*- coding: utf-8 -*-
"""tools/extract_frames.py — 把视频按固定帧率抽成图片（煤车数据集的素材入口）

用法示例（在 yolo26-edge 目录下运行）：
    .venv\\Scripts\\python.exe tools\\extract_frames.py --source demo-highway.mp4 --fps 1
    .venv\\Scripts\\python.exe tools\\extract_frames.py --source D:\\videos --fps 1 --recursive

默认输出到 datasets/coal_truck/raw/，文件名形如 <视频名>_00000.jpg。
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import cv2

from common import PROJECT_ROOT, VIDEO_EXTS, resolve_path

DEFAULT_OUT_DIR = PROJECT_ROOT / "datasets" / "coal_truck" / "raw"


def collect_videos(sources: list[str], recursive: bool) -> list[Path]:
    videos: list[Path] = []
    for raw in sources:
        source = resolve_path(raw)
        if source.is_dir():
            iterator = source.rglob("*") if recursive else source.iterdir()
            videos.extend(sorted(
                path for path in iterator
                if path.is_file() and path.suffix.lower() in VIDEO_EXTS
            ))
        elif source.is_file():
            videos.append(source)
        else:
            print(f"[跳过] 找不到: {source}")
    unique: list[Path] = []
    seen: set[str] = set()
    for video in videos:
        key = str(video.resolve()).lower()
        if key not in seen:
            seen.add(key)
            unique.append(video)
    return unique


def save_frame(frame, out_path: Path, quality: int) -> bool:
    ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        return False
    out_path.write_bytes(buffer.tobytes())
    return True


def extract_one(
    video: Path,
    out_dir: Path,
    target_fps: float,
    every: int | None,
    max_frames: int,
    quality: int,
    stem: str,
) -> int:
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        print(f"[失败] 打不开视频: {video}")
        return 0
    source_fps = cap.get(cv2.CAP_PROP_FPS)
    if not source_fps or math.isnan(source_fps) or source_fps <= 0:
        source_fps = 30.0
        print(f"[提示] {video.name} 读不到帧率，按 {source_fps:.0f}fps 估算")
    step = every if every and every > 0 else max(1, int(round(source_fps / target_fps)))
    saved = 0
    frame_index = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if frame_index % step == 0:
                out_path = out_dir / f"{stem}_{saved:05d}.jpg"
                if save_frame(frame, out_path, quality):
                    saved += 1
                else:
                    print(f"[失败] 写图失败: {out_path}")
                if max_frames > 0 and saved >= max_frames:
                    break
            frame_index += 1
    finally:
        cap.release()
    print(f"[完成] {video.name}: 源 {source_fps:.2f}fps，每 {step} 帧取 1 张 -> 保存 {saved} 张")
    return saved


def main() -> int:
    parser = argparse.ArgumentParser(
        description="把视频按固定帧率抽帧为 JPG（默认输出到 datasets/coal_truck/raw）"
    )
    parser.add_argument("--source", nargs="+", required=True, help="视频文件或视频所在目录，可传多个")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="输出图片目录")
    parser.add_argument("--fps", type=float, default=1.0, help="每秒抽几帧（默认 1.0）")
    parser.add_argument(
        "--every",
        type=int,
        default=0,
        help="按固定帧间隔抽帧（优先于 --fps，如 30 表示每 30 帧取 1 张）",
    )
    parser.add_argument("--max-frames", type=int, default=0, help="每个视频最多保存多少张（0=不限）")
    parser.add_argument("--quality", type=int, default=92, help="JPG 质量 1~100（默认 92）")
    parser.add_argument("--recursive", action="store_true", help="目录递归查找视频")
    args = parser.parse_args()

    if args.every <= 0 and args.fps <= 0:
        parser.error("--fps 必须大于 0")

    out_dir = resolve_path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    videos = collect_videos(args.source, args.recursive)
    if not videos:
        print("没有找到可处理的视频文件")
        return 1

    used_stems: set[str] = set()
    total_saved = 0
    for index, video in enumerate(videos, 1):
        stem = video.stem
        if stem in used_stems:
            stem = f"{stem}_{index}"
        used_stems.add(stem)
        print(f"[{index}/{len(videos)}] {video}")
        total_saved += extract_one(
            video,
            out_dir,
            args.fps,
            args.every if args.every > 0 else None,
            args.max_frames,
            args.quality,
            stem,
        )
    print(f"全部完成：{len(videos)} 个视频 -> 共保存 {total_saved} 张到 {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
