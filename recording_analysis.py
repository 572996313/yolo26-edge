# -*- coding: utf-8 -*-
"""
recording_analysis.py — 录像分析：把本地视频的一段时间截取成独立文件，再逐帧分析。

流程：
1. 选一个 src 为本地视频文件的摄像头，按开始/结束秒数截取片段，写入
   runs/analysis/<sessionId>/clip.mp4（本地文件，不占内存缓存）
2. 对 clip.mp4 按 runtime.frameInterval 采样逐帧检测/跟踪/判定，画面与明细
   落在同一会话目录（frames/*.jpg、details/*.json、index.json、session.json）
3. 前端只读磁盘上的会话文件，阈值试算完全在前端模拟，不写配置

只在 src 是本地视频文件时可用；摄像头/RTSP 源不会创建会话。
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import threading
import time
import uuid

import cv2
import numpy as np

from congestion import CongestionDetector

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ANALYSIS_ROOT = os.path.join(BASE_DIR, "runs", "analysis")
MAX_SEGMENTS = 60
MIN_SEGMENT_SECONDS = 0.2
_SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_URL_PREFIXES = ("rtsp://", "rtsps://", "http://", "https://", "udp://", "tcp://")
_WRITE_LOCK = threading.Lock()
_JOB_QUEUE = queue.Queue()
_WORKER_STARTED = False
_WORKER_LOCK = threading.Lock()


def _log(message):
    stamp = time.strftime("%H:%M:%S", time.localtime())
    print(f"[{stamp}] [recording] {message}", flush=True)


def _resolve_source_path(src, store=None):
    text = str(src or "").strip().strip('"').strip("'")
    if not text:
        return ""
    if os.path.isabs(text):
        return os.path.normpath(text)
    candidates = []
    if store is not None and getattr(store, "path", None):
        config_dir = os.path.dirname(os.path.abspath(store.path))
        candidates.append(os.path.normpath(os.path.join(config_dir, text)))
    candidates.append(os.path.abspath(text))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return candidates[0]


def describe_source(src, store=None):
    """判断 src 是不是本地视频文件；返回展示与校验所需信息。"""
    if isinstance(src, int) or (isinstance(src, str) and src.strip().isdigit()):
        return {"kind": "camera", "raw": src, "isLocalPath": False, "exists": False, "path": ""}
    text = str(src or "").strip()
    if text.lower().startswith(_URL_PREFIXES):
        return {"kind": "network", "raw": src, "isLocalPath": False, "exists": False, "path": ""}
    path = _resolve_source_path(text, store)
    exists = bool(path) and os.path.isfile(path)
    return {"kind": "local_file", "raw": src, "isLocalPath": True, "exists": exists, "path": path}


def probe_video(path):
    info = {
        "ok": False, "path": path, "width": 0, "height": 0,
        "fps": 25.0, "frameCount": 0, "duration": 0.0, "error": "",
    }
    if not path or not os.path.isfile(path):
        info["error"] = "文件不存在"
        return info
    capture = cv2.VideoCapture(path)
    try:
        if not capture or not capture.isOpened():
            info["error"] = "无法打开视频文件"
            return info
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        if not fps or fps != fps or fps < 0.1 or fps > 1000.0:
            fps = 25.0
        frame_count = int(round(float(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)))
        width = int(round(float(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0.0)))
        height = int(round(float(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0.0)))
        if frame_count < 0:
            frame_count = 0
        duration = (frame_count / fps) if frame_count > 0 else 0.0
        info.update({
            "ok": True, "width": width, "height": height,
            "fps": round(fps, 3), "frameCount": frame_count,
            "duration": round(duration, 3),
        })
        return info
    finally:
        try:
            capture.release()
        except Exception:
            pass


def camera_source_info(store, camera_id):
    if store is None:
        return None
    for camera in store.cameras():
        if str(camera.get("id")) == str(camera_id):
            desc = describe_source(camera.get("src"), store)
            desc["cameraId"] = str(camera_id)
            desc["src"] = camera.get("src")
            return desc
    return None


def local_video_cameras(store):
    """列出配置里 src 指向本地文件的摄像头（含文件是否存在 / 探测结果）。"""
    entries = []
    if store is None:
        return entries
    for camera in store.cameras():
        camera_id = str(camera.get("id"))
        desc = describe_source(camera.get("src"), store)
        if not desc["isLocalPath"]:
            continue
        exists = bool(desc["exists"])
        entries.append({
            "id": camera_id,
            "src": str(camera.get("src")),
            "path": desc["path"],
            "exists": exists,
            "name": os.path.basename(desc["path"]) if desc["path"] else "",
            "probe": probe_video(desc["path"]) if exists else None,
        })
    return entries


# ============ 会话持久化（磁盘，不使用内存帧缓存） ============

def _session_dir(session_id):
    sid = str(session_id or "")
    if not _SESSION_ID_PATTERN.match(sid):
        raise ValueError("非法会话 ID")
    return os.path.join(ANALYSIS_ROOT, sid)


def _write_json_atomic(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_path = path + ".tmp"
    with _WRITE_LOCK:
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(temp_path, path)


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return default


def read_session(session_id):
    try:
        directory = _session_dir(session_id)
    except ValueError:
        return None
    data = _read_json(os.path.join(directory, "session.json"))
    return data if isinstance(data, dict) else None


def _save_session(session):
    directory = _session_dir(session["id"])
    session["updatedAt"] = int(time.time() * 1000)
    _write_json_atomic(os.path.join(directory, "session.json"), session)


def _update_session(session_id, **changes):
    session = read_session(session_id)
    if session is None:
        return None
    session.update(changes)
    _save_session(session)
    return session


def _read_index(session_id):
    try:
        directory = _session_dir(session_id)
    except ValueError:
        return []
    data = _read_json(os.path.join(directory, "index.json"), [])
    return data if isinstance(data, list) else []


def list_sessions():
    if not os.path.isdir(ANALYSIS_ROOT):
        return []
    sessions = []
    for entry in os.listdir(ANALYSIS_ROOT):
        if not _SESSION_ID_PATTERN.match(entry):
            continue
        data = _read_json(os.path.join(ANALYSIS_ROOT, entry, "session.json"))
        if isinstance(data, dict):
            sessions.append(data)
    sessions.sort(key=lambda item: item.get("createdAt", 0), reverse=True)
    return sessions


def get_session_detail(session_id):
    session = read_session(session_id)
    if session is None:
        return None
    detail = dict(session)
    detail["frames"] = _read_index(session_id)
    return detail


def get_frame_detail(session_id, seq):
    try:
        directory = _session_dir(session_id)
    except ValueError:
        return None
    return _read_json(os.path.join(directory, "details", "%06d.json" % int(seq)))


def get_frame_image_path(session_id, seq):
    try:
        directory = _session_dir(session_id)
    except ValueError:
        return None
    path = os.path.join(directory, "frames", "%06d.jpg" % int(seq))
    return path if os.path.isfile(path) else None


_RAW_FRAME_LOCK = threading.Lock()


def get_raw_frame_image_path(session_id, seq):
    """取分析帧的原始画面（不带状态栏/检测框叠加，避免顶部信息条挡住画面边缘）。

    新会话分析时直接落盘在 frames_raw/；老会话没有该目录时，按采样帧号从
    clip 文件里补抽一帧并缓存到 frames_raw/。取不到返回 None（调用方回退标注图）。
    """
    try:
        directory = _session_dir(session_id)
    except ValueError:
        return None
    seq = int(seq)
    if seq <= 0:
        return None
    raw_path = os.path.join(directory, "frames_raw", "%06d.jpg" % seq)
    if os.path.isfile(raw_path):
        return raw_path
    with _RAW_FRAME_LOCK:
        if os.path.isfile(raw_path):
            return raw_path
        session = read_session(session_id)
        if session is None:
            return None
        clip_path = ""
        for name in ("clip.mp4", "clip.avi"):
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate):
                clip_path = candidate
                break
        if not clip_path:
            return None
        frame_interval = float((session.get("analysis") or {}).get("frameInterval") or 0.5)
        capture = cv2.VideoCapture(clip_path)
        try:
            if not capture or not capture.isOpened():
                return None
            clip_fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
            if clip_fps <= 0.1:
                clip_fps = float(
                    (session.get("clipVideo") or {}).get("fps")
                    or (session.get("video") or {}).get("fps") or 25.0)
            step = max(1, int(round(clip_fps * max(0.05, frame_interval))))
            target_index = (seq - 1) * step
            capture.set(cv2.CAP_PROP_POS_FRAMES, target_index)
            ret, frame = capture.read()
            if not ret or frame is None:
                return None
            ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                return None
            os.makedirs(os.path.dirname(raw_path), exist_ok=True)
            temp_path = raw_path + ".tmp"
            with open(temp_path, "wb") as handle:
                handle.write(buffer.tobytes())
            os.replace(temp_path, raw_path)
            return raw_path
        finally:
            try:
                capture.release()
            except Exception:
                pass


def delete_session(session_id):
    session = read_session(session_id)
    if session is None:
        return False
    if session.get("status") in ("queued", "extracting", "analyzing"):
        raise ValueError("分析还在进行中，暂不能删除")
    directory = _session_dir(session_id)
    if os.path.isdir(directory):
        try:
            shutil.rmtree(directory)
        except OSError as error:
            raise ValueError("删除失败（文件可能仍被占用，请稍后重试）: " + str(error))
    return True


def create_sessions(store, camera_id, start_sec, end_sec, segment_sec=0.0):
    """按开始/结束秒数把本地视频切片成 1..N 个本地片段，并排队分析。"""
    if store is None:
        raise ValueError("配置中心未初始化")
    camera = None
    for item in store.cameras():
        if str(item.get("id")) == str(camera_id):
            camera = item
            break
    if camera is None:
        raise ValueError("没有这个摄像头: " + str(camera_id))
    source = describe_source(camera.get("src"), store)
    if not source["isLocalPath"]:
        raise ValueError("只有 src 是本地视频文件时才支持录像分析")
    if not source["exists"]:
        raise ValueError("本地视频文件不存在: " + str(source["path"]))
    probe = probe_video(source["path"])
    if not probe["ok"]:
        raise ValueError("无法读取视频: " + probe["error"])

    try:
        start = float(start_sec)
        end = float(end_sec)
        segment = float(segment_sec or 0.0)
    except Exception:
        raise ValueError("开始/结束/分段长度必须是数字")
    if start != start or end != end or segment != segment:
        raise ValueError("时间参数无效")
    if start < 0:
        raise ValueError("开始时间不能小于 0")
    duration = float(probe.get("duration") or 0.0)
    if duration > 0:
        if start >= duration - 0.01:
            raise ValueError("开始时间超出视频时长（%.2f 秒）" % duration)
        end = min(end, duration)
    if end <= start:
        raise ValueError("结束时间必须大于开始时间")
    if end - start < MIN_SEGMENT_SECONDS:
        raise ValueError("片段太短（至少 %.1f 秒）" % MIN_SEGMENT_SECONDS)
    if segment < 0:
        raise ValueError("分段长度不能小于 0")

    ranges = []
    if segment > 0:
        if segment < MIN_SEGMENT_SECONDS:
            raise ValueError("分段长度至少 %.1f 秒" % MIN_SEGMENT_SECONDS)
        cursor = start
        while cursor < end - 1e-6:
            ranges.append((cursor, min(cursor + segment, end)))
            cursor += segment
    else:
        ranges.append((start, end))
    if len(ranges) > MAX_SEGMENTS:
        raise ValueError("分段太多（最多 %d 段），请加大分段长度" % MAX_SEGMENTS)

    frame_interval = 0.5
    try:
        frame_interval = float(store.get("runtime.frameInterval", 0.5) or 0.5)
    except Exception:
        pass
    if frame_interval < 0.05:
        frame_interval = 0.05
    thresholds = store.effective_congestion(camera_id)

    created = []
    for range_start, range_end in ranges:
        camera_slug = re.sub(r"[^A-Za-z0-9]", "", str(camera_id))[:12] or "cam"
        session_id = "rec_%s_%s_%s" % (
            time.strftime("%Y%m%d_%H%M%S"), camera_slug, uuid.uuid4().hex[:4])
        directory = _session_dir(session_id)
        os.makedirs(os.path.join(directory, "frames"), exist_ok=True)
        os.makedirs(os.path.join(directory, "details"), exist_ok=True)
        session = {
            "id": session_id,
            "cameraId": str(camera_id),
            "source": str(camera.get("src")),
            "sourcePath": source["path"],
            "sourceName": os.path.basename(source["path"]),
            "startSec": round(range_start, 3),
            "endSec": round(range_end, 3),
            "durationSec": round(range_end - range_start, 3),
            "clipPath": "",
            "clipName": "",
            "clipVideo": {},
            "status": "queued",
            "progress": {"stage": "queued", "percent": 0, "message": "排队中"},
            "createdAt": int(time.time() * 1000),
            "updatedAt": int(time.time() * 1000),
            "video": {
                "fps": probe["fps"], "width": probe["width"],
                "height": probe["height"], "frameCount": probe["frameCount"],
                "duration": probe["duration"],
            },
            "analysis": {
                "frameInterval": frame_interval, "sampledFrames": 0,
                "processedFrames": 0, "totalClipFrames": 0, "clipDuration": 0.0,
            },
            "thresholds": thresholds,
            "classNames": {},
            "classLabels": {},
            "summary": {},
            "error": "",
        }
        _save_session(session)
        _write_json_atomic(os.path.join(directory, "index.json"), [])
        _JOB_QUEUE.put({"store": store, "sessionId": session_id})
        created.append(session)
    _ensure_worker()
    return created


# ============ 后台任务：先截取本地片段，再分析本地文件 ============

class _OverlayShim:
    def __init__(self, class_names, class_labels, infer_ms):
        self.class_names = class_names
        self.class_labels = class_labels
        self._last_infer_ms = infer_ms


def _extract_clip(session_id, session):
    source_path = session["sourcePath"]
    start_sec = float(session["startSec"])
    end_sec = float(session["endSec"])
    video_info = session.get("video") or {}
    capture = cv2.VideoCapture(source_path)
    writer = None
    try:
        if not capture or not capture.isOpened():
            raise RuntimeError("无法打开源视频: " + source_path)
        fps = float(video_info.get("fps") or capture.get(cv2.CAP_PROP_FPS) or 25.0)
        if fps <= 0.1:
            fps = 25.0
        frame_count = int(round(float(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)))
        if frame_count <= 0:
            frame_count = int(video_info.get("frameCount") or 0)
        start_frame = max(0, int(round(start_sec * fps)))
        if frame_count > 0:
            end_frame = min(frame_count, int(round(end_sec * fps)))
        else:
            end_frame = int(round(end_sec * fps))
        if end_frame <= start_frame:
            raise RuntimeError("所选时间段内没有可读取的帧")
        if start_frame > 0:
            capture.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
        ret, first_frame = capture.read()
        if not ret or first_frame is None:
            raise RuntimeError("从开始时间读取画面失败")
        height, width = first_frame.shape[:2]
        directory = _session_dir(session_id)
        clip_path = os.path.join(directory, "clip.mp4")
        writer = cv2.VideoWriter(
            clip_path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
        if not writer.isOpened():
            try:
                writer.release()
            except Exception:
                pass
            clip_path = os.path.join(directory, "clip.avi")
            writer = cv2.VideoWriter(
                clip_path, cv2.VideoWriter_fourcc(*"MJPG"), fps, (width, height))
        if not writer.isOpened():
            raise RuntimeError("无法创建本地片段文件")
        writer.write(first_frame)
        written = 1
        total = max(1, end_frame - start_frame)
        last_update = time.time()
        while written < total:
            ret, frame = capture.read()
            if not ret or frame is None:
                break
            writer.write(frame)
            written += 1
            now = time.time()
            if now - last_update >= 0.4:
                percent = min(99, int(written * 100 / total))
                _update_session(session_id, progress={
                    "stage": "extracting", "percent": percent,
                    "message": "正在把所选片段录入本地文件… %d / %d 帧" % (written, total),
                })
                last_update = now
        writer.release()
        writer = None
        if written <= 0 or not os.path.isfile(clip_path) or os.path.getsize(clip_path) <= 0:
            raise RuntimeError("片段文件写入失败")
        clip_probe = probe_video(clip_path)
        if not clip_probe["ok"]:
            raise RuntimeError("片段文件无法回读: " + clip_probe["error"])
        relative_clip = os.path.relpath(clip_path, BASE_DIR).replace("\\", "/")
        _log("%s 截取完成 %s -> %s (%d 帧)" % (
            session_id, session["sourceName"], relative_clip, written))
        return clip_path, clip_probe, written
    finally:
        if writer is not None:
            try:
                writer.release()
            except Exception:
                pass
        try:
            capture.release()
        except Exception:
            pass


def _analyze_clip(store, session_id, session, clip_path, clip_probe):
    import edge_agent as edge_module
    from ultralytics import YOLO

    camera_id = session["cameraId"]
    start_sec = float(session["startSec"])
    camera_config = {}
    for item in store.cameras():
        if str(item.get("id")) == str(camera_id):
            camera_config = item
            break
    threshold_config = store.effective_congestion(camera_id)
    detector = CongestionDetector.from_config(
        threshold_config, roi=camera_config.get("roi"))

    frame_interval = 0.5
    try:
        frame_interval = float(store.get("runtime.frameInterval", 0.5) or 0.5)
    except Exception:
        pass
    if frame_interval < 0.05:
        frame_interval = 0.05
    try:
        jpeg_quality = int(store.get("runtime.imgQuality", 70) or 70)
    except Exception:
        jpeg_quality = 70
    jpeg_quality = max(30, min(95, jpeg_quality))

    weights = str(store.get("model.weights", "yolo26n.pt"))
    device = edge_module.resolve_device(store.get("model.device", "cpu"))
    tracker = str(store.get("runtime.tracker", "bytetrack.yaml"))
    classes = store.get("model.vehicleClasses", [2, 3, 5, 7])
    track_kwargs = {
        "device": device,
        "verbose": False,
        "tracker": tracker,
        "persist": True,
        "conf": float(store.get("model.conf", 0.25)),
        "imgsz": int(store.get("model.imgsz", 640)),
        # 与实时检测保持一致：跨类别去重（YOLO26 端到端模型尤其需要）
        "agnostic_nms": bool(store.get("model.agnosticNms", True)),
    }
    if classes:
        track_kwargs["classes"] = classes

    _update_session(session_id, progress={
        "stage": "analyzing", "percent": 0, "message": "正在加载模型…"})
    model = YOLO(weights)
    class_names = dict(model.names or {})
    class_labels = edge_module.resolve_class_labels(store, class_names)
    try:
        model.predictor = None
    except Exception:
        pass

    clip_fps = float(clip_probe.get("fps") or (session.get("video") or {}).get("fps") or 25.0)
    if clip_fps <= 0.1:
        clip_fps = 25.0
    clip_frame_count = int(clip_probe.get("frameCount") or 0)
    clip_duration = float(clip_probe.get("duration") or 0.0)
    step = max(1, int(round(clip_fps * frame_interval)))

    directory = _session_dir(session_id)
    frames_dir = os.path.join(directory, "frames")
    raw_frames_dir = os.path.join(directory, "frames_raw")
    details_dir = os.path.join(directory, "details")
    os.makedirs(frames_dir, exist_ok=True)
    os.makedirs(raw_frames_dir, exist_ok=True)
    os.makedirs(details_dir, exist_ok=True)
    index_path = os.path.join(directory, "index.json")

    capture = cv2.VideoCapture(clip_path)
    if not capture or not capture.isOpened():
        raise RuntimeError("无法打开本地片段: " + clip_path)
    frames_index = []
    processed = 0
    frame_number = 0
    next_sample_index = 0
    last_update = time.time()
    last_index_write = time.time()
    try:
        while True:
            ret, frame = capture.read()
            if not ret or frame is None:
                break
            if frame_number >= next_sample_index:
                clip_time = frame_number / clip_fps
                source_time = start_sec + clip_time
                infer_start = time.time()
                with edge_module.MODLE_LOCK:
                    results = model.track(frame, **track_kwargs)
                boxes = results[0].boxes
                xyxy = (boxes.xyxy.cpu().numpy()
                        if boxes.xyxy is not None else np.zeros((0, 4), np.float32))
                track_ids = boxes.id.cpu().numpy() if boxes.id is not None else None
                class_ids = boxes.cls.cpu().numpy() if boxes.cls is not None else None
                del results, boxes
                infer_ms = (time.time() - infer_start) * 1000.0
                detail = detector.analyze(xyxy, track_ids, class_ids, timestamp=source_time)
                detail["inferMs"] = round(infer_ms, 1)
                processed += 1
                seq = processed

                annotated = frame
                try:
                    annotated = edge_module.CameraWorker._draw_overlay(
                        _OverlayShim(class_names, class_labels, infer_ms), frame, detail)
                except Exception as overlay_error:
                    _log("%s 第 %d 帧叠加标注失败，改存原图: %s" % (
                        session_id, seq, overlay_error))
                ok, buffer = cv2.imencode(
                    ".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
                if ok:
                    with open(os.path.join(frames_dir, "%06d.jpg" % seq), "wb") as handle:
                        handle.write(buffer.tobytes())
                # 同时存一份不带叠加的原始画面：前端自己画框/高亮，顶部状态栏不会挡住画面
                raw_ok, raw_buffer = cv2.imencode(
                    ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
                if raw_ok:
                    with open(os.path.join(raw_frames_dir, "%06d.jpg" % seq), "wb") as handle:
                        handle.write(raw_buffer.tobytes())

                meta = dict(detail)
                vehicles = meta.pop("vehicles", []) or []
                meta["classNames"] = class_names
                meta["classLabels"] = class_labels
                frame_payload = {
                    "ok": True, "seq": seq,
                    "t": round(clip_time, 3), "srcT": round(source_time, 3),
                    "ts": int(source_time * 1000),
                    "meta": meta, "vehicles": vehicles,
                }
                _write_json_atomic(
                    os.path.join(details_dir, "%06d.json" % seq), frame_payload)

                speeds = [
                    round(float(vehicle["speed"]), 2)
                    for vehicle in vehicles
                    if vehicle.get("inRoi") and vehicle.get("speed") is not None
                ]
                frames_index.append({
                    "seq": seq,
                    "t": round(clip_time, 3),
                    "srcT": round(source_time, 3),
                    "ts": int(source_time * 1000),
                    "status": detail.get("status"),
                    "rawStatus": detail.get("rawStatus"),
                    "cnt": detail.get("cnt"),
                    "stopped": detail.get("stopped"),
                    "ratio": detail.get("ratio"),
                    "avgSpeed": detail.get("avgSpeed"),
                    "maxDwellSec": detail.get("maxDwellSec"),
                    "longStayCount": detail.get("longStayCount"),
                    "inferMs": round(infer_ms, 1),
                    "speeds": speeds,
                })
                next_sample_index += step
            frame_number += 1
            now = time.time()
            if now - last_update >= 0.5:
                if clip_frame_count > 0:
                    percent = min(99, int(frame_number * 100 / clip_frame_count))
                elif clip_duration > 0:
                    percent = min(99, int((frame_number / clip_fps) * 100 / clip_duration))
                else:
                    percent = 50
                _update_session(session_id, progress={
                    "stage": "analyzing", "percent": percent,
                    "message": "正在分析本地文件… 已处理 %d 帧" % processed,
                }, analysis={
                    "frameInterval": frame_interval,
                    "sampledFrames": processed,
                    "processedFrames": processed,
                    "totalClipFrames": clip_frame_count,
                    "clipDuration": clip_duration,
                }, thresholds=detector.thresholds(), classNames=class_names)
                last_update = now
                if now - last_index_write >= 1.0:
                    _write_json_atomic(index_path, frames_index)
                    last_index_write = now
    finally:
        try:
            capture.release()
        except Exception:
            pass
        try:
            model.predictor = None
        except Exception:
            pass

    if not frames_index:
        raise RuntimeError("片段中没有可分析的帧")

    counts = {"畅通": 0, "缓行": 0, "拥堵": 0}
    raw_diff = 0
    count_values = []
    ratio_values = []
    speed_values = []
    dwell_values = []
    long_stay_frames = 0
    for item in frames_index:
        status = item.get("status")
        if status in counts:
            counts[status] += 1
        if item.get("status") != item.get("rawStatus"):
            raw_diff += 1
        count_values.append(float(item.get("cnt") or 0))
        ratio_values.append(float(item.get("ratio") or 0))
        if item.get("avgSpeed") is not None:
            speed_values.append(float(item["avgSpeed"]))
        if item.get("maxDwellSec") is not None:
            dwell_values.append(float(item["maxDwellSec"]))
        if (item.get("longStayCount") or 0) > 0:
            long_stay_frames += 1
    span = (frames_index[-1]["srcT"] - frames_index[0]["srcT"]
            if len(frames_index) > 1 else 0.0)
    summary = {
        "frameCount": len(frames_index),
        "durationSec": round(span, 3),
        "statusCounts": counts,
        "rawDiff": raw_diff,
        "cntMin": min(count_values) if count_values else None,
        "cntMax": max(count_values) if count_values else None,
        "cntAvg": round(sum(count_values) / len(count_values), 1) if count_values else None,
        "ratioMin": min(ratio_values) if ratio_values else None,
        "ratioMax": max(ratio_values) if ratio_values else None,
        "ratioAvg": round(sum(ratio_values) / len(ratio_values), 3) if ratio_values else None,
        "speedMin": min(speed_values) if speed_values else None,
        "speedMax": max(speed_values) if speed_values else None,
        "speedAvg": round(sum(speed_values) / len(speed_values), 1) if speed_values else None,
        "maxDwellSec": max(dwell_values) if dwell_values else None,
        "longStayFrames": long_stay_frames,
    }
    _write_json_atomic(index_path, frames_index)
    _update_session(
        session_id,
        status="done",
        progress={"stage": "done", "percent": 100, "message": "分析完成"},
        analysis={
            "frameInterval": frame_interval, "sampledFrames": processed,
            "processedFrames": processed, "totalClipFrames": clip_frame_count,
            "clipDuration": clip_duration,
        },
        thresholds=detector.thresholds(),
        classNames=class_names,
        summary=summary,
        error="",
    )
    _log("%s 分析完成，共 %d 帧" % (session_id, processed))


def _run_job(store, session_id):
    session = read_session(session_id)
    if session is None:
        return
    try:
        _update_session(
            session_id, status="extracting", error="",
            progress={"stage": "extracting", "percent": 0,
                      "message": "准备截取片段…"})
        session = read_session(session_id)
        clip_path, clip_probe, _written = _extract_clip(session_id, session)
        relative_clip = os.path.relpath(clip_path, BASE_DIR).replace("\\", "/")
        _update_session(
            session_id, clipPath=relative_clip, clipName=os.path.basename(clip_path),
            clipVideo=clip_probe, status="analyzing",
            progress={"stage": "analyzing", "percent": 0,
                      "message": "准备分析本地文件…"})
        session = read_session(session_id)
        _analyze_clip(store, session_id, session, clip_path, clip_probe)
    except Exception as error:
        _log("%s 失败: %s" % (session_id, error))
        _update_session(
            session_id, status="error", error=str(error),
            progress={"stage": "error", "percent": 0,
                      "message": "失败：" + str(error)})


def _worker_loop():
    while True:
        job = _JOB_QUEUE.get()
        try:
            _run_job(job["store"], job["sessionId"])
        except Exception as error:
            _log("队列任务异常: %s" % error)
        finally:
            _JOB_QUEUE.task_done()


def _ensure_worker():
    global _WORKER_STARTED
    with _WORKER_LOCK:
        if _WORKER_STARTED:
            return
        worker = threading.Thread(
            target=_worker_loop, name="recording-analysis-worker", daemon=True)
        worker.start()
        _WORKER_STARTED = True