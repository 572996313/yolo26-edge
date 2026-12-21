# -*- coding: utf-8 -*-
"""tools/fetch_commons.py — 从 Wikimedia Commons 搜索并下载煤车/自卸车图片（记录来源与许可）

用法（在 yolo26-edge 目录下运行）：
    .venv\\Scripts\\python.exe tools\\fetch_commons.py
    .venv\\Scripts\\python.exe tools\\fetch_commons.py --terms "coal truck" "dump truck" --limit 10 --width 1280

输出：
    datasets/coal_truck/raw/commons_<pageid>.jpg|png
    datasets/coal_truck/raw/_sources_commons.json  （文件名、标题、页面地址、许可、作者）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from common import PROJECT_ROOT, resolve_path

DEFAULT_OUT_DIR = PROJECT_ROOT / "datasets" / "coal_truck" / "raw"
API_URL = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "coal-truck-learning-dataset/1.0 (personal study; contact: local user)"

DEFAULT_TERMS = [
    "coal truck",
    "coal dump truck",
    "coal hauling truck",
    "coal transport truck",
    "coal lorry",
    "coal tipper",
    "coal delivery truck",
    "dump truck mine",
    "quarry truck",
    "mine truck",
    "haul truck",
    "tipper truck coal",
    "mining dump truck",
    "煤车",
    "运煤车",
    "自卸车",
]

DEFAULT_EXCLUDE_TITLES = [
    "mural", "painting", "drawing", "sketch", "map", "diagram", "logo", "stamp",
    "coin", "poster", "exhibit", "museum", "wooden", "locomotive", "railway",
    "train", "wagon", "ship", "sign", "statue", "toy", "illustration", "book",
    "cover", "advertisement", "postcard", "banknote", "engine", "motor",
]

ALLOWED_MIME_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


def strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def api_get(params: dict) -> dict:
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(f"{API_URL}?{query}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def search_files(term: str, limit: int) -> list[dict]:
    data = api_get({
        "action": "query",
        "generator": "search",
        "gsrsearch": f"{term} filetype:bitmap",
        "gsrnamespace": "6",
        "gsrlimit": str(limit),
        "prop": "imageinfo",
        "iiprop": "url|mime|size|extmetadata",
        "iiurlwidth": "1280",
        "format": "json",
    })
    pages = (data.get("query") or {}).get("pages") or {}
    return [pages[page_id] for page_id in pages]


def download_file(url: str, destination: Path) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        content = response.read()
    destination.write_bytes(content)
    return len(content)


def main() -> int:
    parser = argparse.ArgumentParser(description="从 Wikimedia Commons 下载煤车/自卸车图片到 datasets/coal_truck/raw")
    parser.add_argument("--terms", nargs="+", default=DEFAULT_TERMS, help="搜索关键词列表")
    parser.add_argument("--limit", type=int, default=12, help="每个关键词最多取多少张（默认 12）")
    parser.add_argument("--width", type=int, default=1280, help="缩略图宽度（默认 1280；原图更小时用原图）")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="输出目录")
    parser.add_argument("--min-width", type=int, default=640, help="跳过宽度小于该值的图（默认 640）")
    parser.add_argument(
        "--exclude-titles", nargs="+", default=DEFAULT_EXCLUDE_TITLES, help="标题包含这些词则跳过"
    )
    args = parser.parse_args()

    out_dir = resolve_path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "_sources_commons.json"
    manifest: dict[str, dict] = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    seen_page_ids: set[str] = set()
    downloaded = skipped = 0
    for term in args.terms:
        print(f"\n[搜索] {term}")
        try:
            pages = search_files(term, args.limit)
        except Exception as exc:
            print(f"  [失败] 搜索出错: {exc}")
            continue
        for page in pages:
            page_id = str(page.get("pageid"))
            if page_id in seen_page_ids:
                continue
            seen_page_ids.add(page_id)
            title = str(page.get("title") or "")
            if any(word in title.lower() for word in args.exclude_titles):
                skipped += 1
                continue
            image_info = (page.get("imageinfo") or [{}])[0]
            mime = str(image_info.get("mime") or "")
            ext = ALLOWED_MIME_EXT.get(mime)
            if not ext:
                skipped += 1
                continue
            width = int(image_info.get("width") or 0)
            height = int(image_info.get("height") or 0)
            if width < args.min_width or height < args.min_width // 2:
                skipped += 1
                continue
            filename = f"commons_{page_id}{ext}"
            target = out_dir / filename
            if page_id in manifest:
                skipped += 1
                continue
            url = str(image_info.get("thumburl") or image_info.get("url") or "")
            if not url:
                skipped += 1
                continue
            meta = image_info.get("extmetadata") or {}
            license_name = strip_html((meta.get("LicenseShortName") or {}).get("value", ""))
            license_url = strip_html((meta.get("LicenseUrl") or {}).get("value", ""))
            artist = strip_html((meta.get("Artist") or {}).get("value", ""))[:120]
            description = strip_html((meta.get("ImageDescription") or {}).get("value", ""))[:200]
            try:
                size_bytes = download_file(url, target)
            except Exception as exc:
                print(f"  [下载失败] {title}: {exc}")
                continue
            manifest[page_id] = {
                "file": filename,
                "title": title,
                "term": term,
                "sourcePage": image_info.get("descriptionurl") or "",
                "license": license_name,
                "licenseUrl": license_url,
                "artist": artist,
                "description": description,
                "width": width,
                "height": height,
                "bytes": size_bytes,
            }
            downloaded += 1
            print(f"  [已下载] {filename}  {width}x{height}  {size_bytes // 1024}KB  {license_name}  {title}")
            time.sleep(0.5)

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[完成] 新下载 {downloaded} 张，跳过 {skipped} 张；来源记录: {manifest_path}")
    print(f"       图片目录: {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
