# -*- coding: utf-8 -*-
"""tools/fetch_mixkit.py — 从 Mixkit 免费素材页抓取卡车/矿场视频并下载 720p MP4

用法（在 yolo26-edge 目录下运行）：
    .venv\\Scripts\\python.exe tools\\fetch_mixkit.py
    .venv\\Scripts\\python.exe tools\\fetch_mixkit.py --slugs dump-truck mining truck --max-per-page 4

输出：
    datasets/coal_truck/videos/mixkit_<id>_<slug>.mp4
    datasets/coal_truck/videos/_sources_mixkit.json

下载后可用 tools/extract_frames.py 对 videos 目录抽帧到 raw/。
Mixkit 许可：免费用于项目，但不要单独再分发视频文件本身。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

from common import PROJECT_ROOT, resolve_path

DEFAULT_OUT_DIR = PROJECT_ROOT / "datasets" / "coal_truck" / "videos"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) coal-truck-learning-dataset/1.0"
DEFAULT_SLUGS = ["dump-truck", "mining", "truck"]
DEFAULT_REQUIRE = ["truck", "lorry", "haul"]
DEFAULT_EXCLUDE = ["rubbish", "garbage", "waste", "trash", "fire", "burning", "excavator"]


def fetch_html(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def walk_video_objects(node, collected: list[dict]) -> None:
    if isinstance(node, dict):
        if node.get("@type") == "VideoObject":
            collected.append(node)
        for value in node.values():
            walk_video_objects(value, collected)
    elif isinstance(node, list):
        for item in node:
            walk_video_objects(item, collected)


def extract_video_objects(html: str) -> list[dict]:
    collected: list[dict] = []
    for match in re.finditer(
        r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S
    ):
        text = match.group(1).strip()
        if not text:
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        walk_video_objects(data, collected)
    return collected


def name_allowed(name: str, require: list[str], exclude: list[str]) -> bool:
    lowered = name.lower()
    if any(word in lowered for word in exclude):
        return False
    return any(word in lowered for word in require)


def download_file(url: str, destination: Path) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response:
        content = response.read()
    destination.write_bytes(content)
    return len(content)


def main() -> int:
    parser = argparse.ArgumentParser(description="下载 Mixkit 上的卡车/矿场视频（720p）")
    parser.add_argument("--slugs", nargs="+", default=DEFAULT_SLUGS, help="Mixkit 分类页 slug")
    parser.add_argument("--max-per-page", type=int, default=5, help="每个分类最多下载几个")
    parser.add_argument("--require", nargs="+", default=DEFAULT_REQUIRE, help="标题必须包含的词")
    parser.add_argument("--exclude", nargs="+", default=DEFAULT_EXCLUDE, help="标题包含则跳过")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="视频输出目录")
    args = parser.parse_args()

    out_dir = resolve_path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "_sources_mixkit.json"
    manifest: dict[str, dict] = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    seen_ids: set[str] = set()
    downloaded = skipped = 0
    for slug in args.slugs:
        page_url = f"https://mixkit.co/free-stock-video/{slug}/"
        print(f"\n[分类] {page_url}")
        try:
            html = fetch_html(page_url)
        except Exception as exc:
            print(f"  [失败] 页面打不开: {exc}")
            continue
        videos = extract_video_objects(html)
        picked = 0
        for video in videos:
            name = str(video.get("name") or "").strip()
            content_url = str(video.get("contentUrl") or "")
            match = re.search(r"/videos/(\d+)/", content_url)
            if not match:
                continue
            video_id = match.group(1)
            if video_id in seen_ids:
                continue
            if not name_allowed(name, args.require, args.exclude):
                skipped += 1
                continue
            if picked >= args.max_per_page:
                break
            seen_ids.add(video_id)
            picked += 1
            target = out_dir / f"mixkit_{video_id}_{slug}.mp4"
            if target.is_file() and target.stat().st_size > 0 and video_id in manifest:
                skipped += 1
                continue
            try:
                size_bytes = download_file(content_url, target)
            except Exception as exc:
                print(f"  [下载失败] {name}: {exc}")
                continue
            manifest[video_id] = {
                "file": target.name,
                "title": name,
                "slug": slug,
                "pageUrl": str(video.get("@id") or "").replace("/#video", "/"),
                "contentUrl": content_url,
                "license": str(video.get("license") or ""),
                "copyrightNotice": str(video.get("copyrightNotice") or ""),
                "thumbnail": str(video.get("thumbnailUrl") or ""),
                "uploadDate": str(video.get("uploadDate") or ""),
                "bytes": size_bytes,
            }
            downloaded += 1
            print(f"  [已下载] {target.name}  {size_bytes // 1024 // 1024}MB  {name}")
            time.sleep(0.4)

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[完成] 新下载 {downloaded} 个视频，跳过 {skipped} 个；来源记录: {manifest_path}")
    print(f"       视频目录: {out_dir}")
    print("       下一步  : .venv\\Scripts\\python.exe tools\\extract_frames.py --source datasets\\coal_truck\\videos --fps 1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
