# -*- coding: utf-8 -*-
"""
edge_agent.py — 边缘盒子主程序

每题电脑跑一份：摄像头取帧 → YOLO26 检测/跟踪 → 拥堵判定 → HTTP 上报后端。
协议: AGPL-3.0 (Ultralytics YOLO26) → 本项目走"路线A"，源码需公开。

用法:
    python edge_agent.py                      # 读 config.yaml
    python edge_agent.py -c other.yaml        # 指定配置
    python edge_agent.py --probe              # 只检摄像头/模型能不能打开，不上报
"""
from __future__ import annotations

import os
import sys
import threading
import time

import base64
import cv2
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont
from ultralytics import YOLO

from config_store import ConfigStore
from congestion import CongestionDetector, STATUS_JAM, STATUS_OK, STATUS_SLOW
from stream_server import HUB, start_stream_server

DEFAULT_CONFIG_PATH = "config.yaml"
STATUS_COLORS = {   # BGR
    STATUS_OK: (130, 220, 130),
    STATUS_SLOW: (70, 180, 255),
    STATUS_JAM: (70, 70, 240),
}
HEALTY_DEVICE = "cpu"

# 画面叠加用中文：OpenCV 内置 HERSHEY 字体画不了中文，改用 Pillow + 系统中文字体
_FONT_CACHE = {}
_FONT_BOLD = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    r"/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
)
_FONT_REGULAR = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    r"/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
)
_CLASS_CN = {
    "car": "小车",
    "motorcycle": "摩托",
    "bus": "公交",
    "truck": "卡车",
    "bicycle": "自行车",
    "person": "行人",
    "coal_truck": "煤车",
}
_SMOOTH_CN = {STATUS_OK: "畅", STATUS_SLOW: "缓", STATUS_JAM: "堵"}
_WINDOW_H1, _WINDOW_H2 = 40, 28     # 顶部两行状态栏高度


def _rgb(bgr):
    return (int(bgr[2]), int(bgr[1]), int(bgr[0]))


def _get_font(size, bold=True):
    key = (int(size), bool(bold))
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    font = None
    for path in (_FONT_BOLD if bold else _FONT_REGULAR):
        if not os.path.isfile(path):
            continue
        try:
            font = ImageFont.truetype(path, int(size))
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
        if not _FONT_CACHE.get("_warned"):
            _FONT_CACHE["_warned"] = True
            log("font", "未找到系统中文字体，画面上的中文可能显示异常")
    _FONT_CACHE[key] = font
    return font


def _class_cn(name):
    text = str(name or "")
    return _CLASS_CN.get(text.lower(), text[:4])


def resolve_class_labels(store, model_names):
    """构建「类别编号 → 显示名」映射：配置 model.classLabels 优先，模型 names / 内置中文名兜底。"""
    labels = {}
    for cls_id, name in dict(model_names or {}).items():
        try:
            labels[int(cls_id)] = _class_cn(name)
        except Exception:
            continue
    try:
        if store is not None:
            labels.update(store.class_labels())
    except Exception:
        pass
    return labels


def _text_wh(draw, text, font):
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    return right - left, bottom - top


def _draw_text(draw, xy, text, font, fill):
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text((xy[0] - left, xy[1] - top), text, font=font, fill=fill)


MODLE_LOCK = threading.Lock()   # 多路轮流推理（CPU 上避免同时抢核）
MODLE_WEIGHTS = "yolo26n.pt"    # 每路各自加载一份模型，保证 ByteTrack 状态互不串
MODLE_STATIC_KWARGS = {}        # device/tracker/persist 这类改完要重启的参数


def log(tag, message):
    stamp = time.strftime("%H:%M:%S", time.localtime())
    print(f"[{stamp}] [{tag}] {message}", flush=True)


# ============ 配置 ============

def parse_source(src):
    """把 config 里的 src 归一化为 (kind, value)"""
    if isinstance(src, int):
        return "camera", src
    text = str(src).strip()
    if text.lower().startswith("mock://"):
        raise ValueError(f"已不再支持 mock:// 数据源，请用本地 mp4 文件或真实摄像头: {text}")
    if text.isdigit():
        return "camera", int(text)
    return "stream", text     # RTSP / http / 本地视频文件


def resolve_device(device):
    """auto / 0 → 不可用时回退 cpu，避免现场一跑就炸"""
    device = str(device or "cpu").lower()
    if device == "cpu":
        return "cpu"
    try:
        import torch
        if torch.cuda.is_available():
            return device
    except Exception:
        pass
    log("model", f"配置 device={device} 但当前环境无 CUDA，回退 cpu（可用 cpu 构建的 torch）")
    return "cpu"


# ============ 上报 ============

class Repoter(threading.Thread):
    """单线程串行上报：多路摄像头共用，网络慢时不把检测线程拖死"""

    def __init__(self, backend):
        super().__init__(daemon=True)
        self.backend = str(backend).rstrip("\\/")
        self._pendings = []
        self._lock = threading.Lock()
        self.unning = True
        self._last_fail_log = 0.0

    def submit(self, path, payload):
        with self._lock:
            self._pendings.append((path, payload))
            self._pendings = self._pendings[-40:]   # 解析不了就丢最旧的，不无限堆积

    def run(self):
        while self.unning:
            with self._lock:
                pendings, self._pendings = self._pendings, []
            if not pendings:
                time.sleep(0.05)
                continue
            for path, payload in pendings:
                try:
                    requests.post(f"{self.backend}{path}", json=payload, timeout=3)
                except Exception as e:
                    now = time.time()
                    if now - self._last_fail_log > 10:
                        self._last_fail_log = now
                        log("reporter", f"上报失败 {self.backend}{path}: {e}")


class Heartbeat(threading.Thread):
    """心跳线程：让后端知道本盒子/各摄像头在线"""

    def __init__(self, backend, agent_id, cams_info):
        super().__init__(daemon=True)
        self.backend = str(backend).rstrip("\\/")
        self.agent_id = agent_id
        self.cams_info = cams_info
        self.unning = True

    def run(self):
        while self.unning:
            try:
                requests.post(f"{self.backend}/api/camera/heartbeat", json={
                    "agentId": self.agent_id,
                    "cameras": self.cams_info,
                    "ts": int(time.time() * 1000),
                }, timeout=3)
            except Exception:
                pass
            time.sleep(10)


# ============ 摄像头工作线程 ============

class CameraWorker(threading.Thread):
    """单路摄像头：取帧 → 检测 → 拥堵判定 → 上报"""

    def __init__(self, camera_cfg, store, reporter):
        super().__init__(daemon=True)
        self.cam_id = camera_cfg["id"]
        self.src = camera_cfg["src"]
        self.roi = camera_cfg.get("roi")
        self.kind, self.src_val = parse_source(self.src)
        self.is_file = (self.kind == "stream") and os.path.isfile(str(self.src_val))
        self.store = store                 # 运行期配置：每帧读，设置页改完立即生效
        self.detector = CongestionDetector.from_config(
            store.effective_congestion(self.cam_id), roi=self.roi)
        self._detector_version = store.version
        self.model = YOLO(MODLE_WEIGHTS)   # 每路独立模型实例 → 每路独立跟踪器状态，互不串路
        self.reporter = reporter
        self.unning = True
        self._last_infer_ms = 0.0
        self._last_jpeg = None   # 本帧画好框的 JPEG 字节：喂实时预览流 + 定时上报复用
        # 本地视频文件的真实时间轴打点：按墙钟时间取帧，播放速度才和播放器一致
        self._file_fps = 25.0
        self._file_frame_count = 0
        self._file_epoch_start = 0.0
        self._file_next_index = 0
        try:
            self.class_names = dict(self.model.names or {})
        except Exception:
            self.class_names = {}
        self.class_labels = resolve_class_labels(self.store, self.class_names)

    # --- 数据源 ---
    def _open_source(self):
        try:
            self.model.predictor = None   # 重开数据源时清掉旧跟踪状态（视频循环/断流重连）
        except Exception:
            pass
        self.detector.reset_tracking()     # 跟踪 ID 会从头编号，停留计时必须一起清掉
        try:
            cap = cv2.VideoCapture(self.src_val)
        except Exception as e:
            log(self.cam_id, f"打开数据源异常: {e}")
            return None
        if not cap or not cap.isOpened():
            return None
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)   # 减 RTSP 延迟
        except Exception:
            pass
        if self.is_file:
            try:
                fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            except Exception:
                fps = 0.0
            if not (0.1 <= fps <= 1000.0):
                fps = 25.0
            try:
                frame_count = int(round(float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)))
            except Exception:
                frame_count = 0
            self._file_fps = fps
            self._file_frame_count = max(0, frame_count)
            self._file_epoch_start = time.time()
            self._file_next_index = 0
        return cap

    def _read_frame(self, src):
        """取下一帧：本地视频文件按墙钟时间跳帧，保证播放速度与播放器一致。

        逐帧顺序 read 时每处理一帧只前进 1/fps 秒的画面；CPU 推理 + frameInterval 会把
        25fps 视频拖成几十倍慢放。这里按「距打开过去了多少秒」算出该显示的帧号，
        处理不过来的中间帧用 grab 丢掉（逐帧解码，避免 HEVC 直接 seek 花屏）。
        """
        if not self.is_file:
            return src.read()
        fps = self._file_fps or 25.0
        total = self._file_frame_count
        elapsed = time.time() - self._file_epoch_start
        target = int(elapsed * fps)
        if total > 0 and target >= total:
            target = total - 1
        skip = target - self._file_next_index
        if skip > 0:
            for _ in range(skip):
                if not src.grab():
                    break
        ret, frame = src.read()
        self._file_next_index = target + 1
        return ret, frame

    def _sync_config(self):
        """配置版本变了就热更新阈值 + ROI（不用重启）"""
        version = self.store.version
        if version == self._detector_version:
            return
        self._detector_version = version
        self.detector.apply_config(self.store.effective_congestion(self.cam_id))
        polygon = None
        for cam in self.store.cameras():
            if str(cam.get("id")) == str(self.cam_id):
                polygon = cam.get("roi")
                break
        self.detector.apply_roi(polygon)

    # --- 推理 ---
    def _track_kwargs(self):
        """每次推理都从运行期配置里取 conf/imgsz/类别，设置页改完下一帧生效"""
        kwargs = dict(MODLE_STATIC_KWARGS)
        kwargs["conf"] = float(self.store.get("model.conf", 0.25))
        kwargs["imgsz"] = int(self.store.get("model.imgsz", 640))
        kwargs["classes"] = self.store.get("model.vehicleClasses", [2, 3, 5, 7])
        # 跨类别去重：YOLO26 是端到端（无 NMS），同一目标可能同时被 car/truck 各标一次；
        # 打开后 top-k 按锚点只保留一个类别。YOLOv8 等普通模型则变成 class-agnostic NMS。
        kwargs["agnostic_nms"] = bool(self.store.get("model.agnosticNms", True))
        return kwargs

    def _infer(self, frame):
        t0 = time.time()
        kwargs = self._track_kwargs()
        with MODLE_LOCK:
            res = self.model.track(frame, **kwargs)
        boxes = res[0].boxes
        xyxy = boxes.xyxy.cpu().numpy() if boxes.xyxy is not None else np.zeros((0, 4), np.float32)
        ids = boxes.id.cpu().numpy() if boxes.id is not None else None
        cls = boxes.cls.cpu().numpy() if boxes.cls is not None else None
        conf = boxes.conf.cpu().numpy() if boxes.conf is not None else None
        del res, boxes
        self._last_infer_ms = (time.time() - t0) * 1000
        return xyxy, ids, cls, conf

    def _draw_overlay(self, frame, detail, confs=None):
        """在画面上叠加中文调试信息：检测区域、每辆车速度/位移/编号、状态栏、平滑窗口"""
        status = detail["status"]
        status_rgb = _rgb(STATUS_COLORS.get(status, (240, 240, 240)))
        vehicles = detail.get("vehicles") or []
        min_label_y = _WINDOW_H1 + _WINDOW_H2 + 4

        canvas = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(canvas)
        width, height = canvas.size
        font_tag = _get_font(12, bold=True)
        font_h1 = _get_font(20, bold=True)
        font_h2 = _get_font(14, bold=False)

        # 检测区域（蓝色多边形）
        roi = detail.get("roi")
        if roi and len(roi) >= 3:
            roi_pts = [(int(p[0]), int(p[1])) for p in roi]
            roi_rgb = _rgb((77, 163, 255))
            draw.line(roi_pts + [roi_pts[0]], fill=roi_rgb, width=2)
            roi_tx = int(roi_pts[0][0]) + 4
            roi_ty = int(roi_pts[0][1]) + 4
            if roi_ty < min_label_y:
                roi_ty = min_label_y
            _draw_text(draw, (roi_tx, min(roi_ty, height - 22)),
                       "检测区域", _get_font(14, bold=True), roi_rgb)

        for v in vehicles:
            x1, y1, x2, y2 = [int(round(val)) for val in v["box"]]
            counted = v.get("counted")
            stopped = v.get("stopped")
            if counted and stopped:
                box_bgr = (70, 70, 240)       # 计入且停车：红
            elif counted:
                box_bgr = (130, 220, 130)     # 计入且在动：绿
            else:
                box_bgr = (140, 140, 140)     # 检测区域外：灰
            box_rgb = _rgb(box_bgr)
            draw.rectangle((x1, y1, x2, y2), outline=box_rgb, width=2)

            # 上一帧中心 → 本帧中心：位移线（灰点=上一帧位置）
            ccx, ccy = int(v["cx"]), int(v["cy"])
            if v.get("prevCx") is not None:
                pcx, pcy = int(v["prevCx"]), int(v["prevCy"])
                draw.line((pcx, pcy, ccx, ccy), fill=_rgb((255, 209, 102)), width=1)
                draw.ellipse((pcx - 2, pcy - 2, pcx + 2, pcy + 2), fill=_rgb((160, 160, 160)))
            draw.ellipse((ccx - 3, ccy - 3, ccx + 3, ccy + 3), fill=box_rgb)

            tid = v.get("id", -1)
            head = ("#" + str(tid)) if tid >= 0 else "无编号"
            labels = getattr(self, "class_labels", None)
            if labels is None:
                labels = resolve_class_labels(getattr(self, "store", None), self.class_names)
            cls_id = v.get("cls")
            try:
                cls_cn = labels.get(int(cls_id), "") if cls_id is not None else ""
            except Exception:
                cls_cn = ""
            if cls_cn:
                head += " " + cls_cn
            if not counted:
                # 区域外的车不参与判定，只标编号和原因，少占地方
                label = head + " 区域外"
            else:
                parts = [head]
                if v.get("speed") is not None:
                    parts.append(f"{v['speed']:.0f}像素/秒")
                    if v.get("disp") is not None:
                        parts.append(f"移{v['disp']:.1f}")
                    if stopped:
                        dwell = v.get("dwellSec")
                        if dwell is not None and dwell >= 1:
                            parts.append(f"停{dwell:.0f}秒")
                        else:
                            parts.append("停")
                else:
                    parts.append("新目标")
                label = " ".join(parts)

            # 标签加深色底；优先贴框上方，顶到状态栏就贴框内顶部
            tw, th = _text_wh(draw, label, font_tag)
            box_w, box_h = tw + 8, th + 6
            tx = max(2, min(x1, width - box_w - 2))
            ty = y1 - box_h - 3
            if ty < min_label_y:
                ty = y1 + 2
            if ty + box_h > height - 2:
                ty = max(min_label_y, height - box_h - 2)
            draw.rectangle((tx, ty, tx + box_w, ty + box_h), fill=(20, 24, 28))
            _draw_text(draw, (tx + 4, ty + 3), label, font_tag, box_rgb)

        # 顶部第一行：状态 + 车数 + 停车占比 + 原始判定 + 跟踪是否生效
        draw.rectangle((0, 0, width, _WINDOW_H1), fill=(24, 28, 32))
        tracked_in_roi = int(detail.get("trackedInRoi", 0))
        if detail.get("trackerOk"):
            tracker_text = f"跟踪生效 {tracked_in_roi}/{int(detail['cnt'])}"
        else:
            tracker_text = f"跟踪失效 0/{int(detail['cnt'])}"
        line1 = (
            f"{status}  |  车辆 {int(detail['cnt'])}  |  停车 {detail['ratio'] * 100:.0f}%"
            f"  |  原始判定 {detail.get('rawStatus', status)}  |  {tracker_text}"
        )
        _draw_text(draw, (10, 8), line1, font_h1, status_rgb)

        # 顶部第二行：平均速度 + 平滑窗口 + 区域外跳过 + 推理耗时
        draw.rectangle((0, _WINDOW_H1, width, _WINDOW_H1 + _WINDOW_H2), fill=(18, 22, 26))
        avg = detail.get("avgSpeed")
        avg_text = "平均 -" if avg is None else f"平均 {avg:.0f}像素/秒"
        window = detail.get("smoothWindow") or []
        win_text = " ".join(_SMOOTH_CN.get(s, "?") for s in window)
        line2 = (
            f"{avg_text}  |  平滑窗口[{detail['smoothN']}] {win_text}"
            f"  |  区域外跳过 {detail.get('inRoiSkipped', 0)}"
            f"  |  推理 {self._last_infer_ms:.0f}毫秒"
        )
        _draw_text(draw, (10, _WINDOW_H1 + 5), line2, font_h2, (200, 210, 220))

        return cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)

    def _push(self, frame, detail, confs=None):
        try:
            draw_overlay = bool(self.store.get("runtime.drawOverlay", True))
            quality = int(self.store.get("runtime.imgQuality", 70))
            if draw_overlay and self._last_jpeg is not None:
                img_b64 = base64.b64encode(self._last_jpeg).decode()
            else:
                out = self._draw_overlay(frame, detail) if draw_overlay else frame
                ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, quality])
                img_b64 = base64.b64encode(bytes(buf)).decode()
        except Exception as e:
            log(self.cam_id, f"编码失败: {e}")
            return
        self.reporter.submit("/api/camera/frame", {
            "agentId": str(self.store.get("agentId", "box-01")),
            "cameraId": self.cam_id,
            "timestamp": int(time.time() * 1000),
            "status": detail["status"],
            "carCount": int(detail["cnt"]),
            "stopRatio": round(float(detail["ratio"]), 2),
            "maxDwellSec": round(float(detail.get("maxDwellSec") or 0.0), 1),
            "longStayVehicles": [
                {
                    "id": int(item.get("id", -1)),
                    "dwellSec": round(float(item.get("dwellSec") or 0.0), 1),
                    "box": item.get("box"),
                }
                for item in (detail.get("longStayVehicles") or [])[:5]
            ],
            "inferMs": round(self._last_infer_ms, 1),
            "image": img_b64,
        })
        max_dwell = float(detail.get("maxDwellSec") or 0.0)
        dwell_note = f"  最久停 {max_dwell:.0f}s" if max_dwell > 0 else ""
        log(self.cam_id, f"{detail['status']}  车 {int(detail['cnt'])}  "
                         f"停 {detail['ratio'] * 100:.0f}%{dwell_note}  推理 {self._last_infer_ms:.0f}ms")

    def run(self):
        src = None
        last_frame = last_push = 0.0
        while self.unning:
            if src is None:
                src = self._open_source()
                if src is None:
                    log(self.cam_id, f"数据源未就绪，2s 后重试: {self.src}")
                    time.sleep(2)
                    continue
                log(self.cam_id, f"数据源已打开: {self.src}")

            self._sync_config()
            now = time.time()
            frame_interval = float(self.store.get("runtime.frameInterval", 1.0))
            push_interval = float(self.store.get("runtime.pushInterval", 5))
            if now - last_frame < frame_interval:
                time.sleep(0.05)
                continue

            ret, frame = self._read_frame(src)
            if not ret or frame is None:
                try:
                    src.release()
                except Exception:
                    pass
                src = None
                if self.is_file:
                    log(self.cam_id, "视频播放到结尾，循环重播")
                else:
                    log(self.cam_id, "读帧失败，重连")
                    time.sleep(0.5)
                continue
            try:
                frame_time = time.time()          # 位置来自这一帧，速度按这一刻打点
                boxes, ids, cls, confs = self._infer(frame)
            except Exception as e:
                log(self.cam_id, f"推理异常: {e}")
                src = None
                continue

            last_frame = now
            detail = self.detector.analyze(boxes, ids, cls, timestamp=frame_time)
            detail["inferMs"] = round(self._last_infer_ms, 1)

            # 每处理一帧就画框 + 编码一次：既喂实时预览流（MJPEG），也缓存给定时上报复用
            try:
                quality = int(self.store.get("runtime.imgQuality", 70))
                annotated = self._draw_overlay(frame, detail)
                ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, quality])
                if ok:
                    self._last_jpeg = bytes(buf)
                    HUB.publish(self.cam_id, self._last_jpeg, {
                        "status": detail["status"],
                        "rawStatus": detail["rawStatus"],
                        "carCount": int(detail["cnt"]),
                        "stopRatio": round(float(detail["ratio"]), 3),
                        "stopped": int(detail["stopped"]),
                        "maxDwellSec": detail.get("maxDwellSec"),
                        "longStayCount": detail.get("longStayCount"),
                        "longStayVehicles": detail.get("longStayVehicles"),
                        "inRoiSkipped": int(detail.get("inRoiSkipped", 0)),
                        "tracked": int(detail["tracked"]),
                        "trackedInRoi": int(detail.get("trackedInRoi", 0)),
                        "trackerOk": bool(detail["trackerOk"]),
                        "avgSpeed": detail.get("avgSpeed"),
                        "maxSpeed": detail.get("maxSpeed"),
                        "minSpeed": detail.get("minSpeed"),
                        "smoothWindow": detail.get("smoothWindow"),
                        "smoothVotes": detail.get("smoothVotes"),
                        "smoothN": detail.get("smoothN"),
                        "thresholds": detail.get("thresholds"),
                        "frame": detail.get("frame"),
                        "vehicles": detail.get("vehicles"),
                        "classNames": self.class_names,
                        "classLabels": self.class_labels,
                        "inferMs": round(self._last_infer_ms, 1),
                    })
            except Exception as e:
                log(self.cam_id, f"编码失败: {e}")

            if now - last_push >= push_interval:
                last_push = now
                self._push(frame, detail)

        if src is not None:
            try:
                src.release()
            except Exception:
                pass


# ============ 启动 ============

def build_model(store):
    """解析模型参数；每个摄像头线程各自加载一份模型（独立 tracker 状态，互不串路）"""
    global MODLE_WEIGHTS, MODLE_STATIC_KWARGS
    MODLE_WEIGHTS = store.get("model.weights", "yolo26n.pt")
    device = resolve_device(store.get("model.device", "cpu"))
    MODLE_STATIC_KWARGS = {
        "device": device,
        "verbose": False,
        "tracker": store.get("runtime.tracker", "bytetrack.yaml"),
        "persist": True,
    }
    log("model", f"模型 {MODLE_WEIGHTS} (device={device})，每路摄像头独立加载实例 + 独立跟踪器")
    explicit_labels = store.class_labels()
    missing_labels = []
    for cls_id in (store.get("model.vehicleClasses", []) or []):
        try:
            if int(cls_id) not in explicit_labels:
                missing_labels.append(int(cls_id))
        except Exception:
            continue
    if missing_labels:
        log("model", f"提示：model.classLabels 缺少类别 {missing_labels} 的显示名，将回退到模型 names / 内置中文名")


# ============ 启动 ============

def prebe_cameras(store):
    """--probe: 逐路试开数据源（不推理不上报），告诉你现在的电脑能跑哪几路"""
    for cam in store.cameras():
        kind, val = parse_source(cam["src"])
        cam_id = cam["id"]
        try:
            cap = cv2.VideoCapture(val)
            opend = cap is not None and cap.isOpened()
            shape = ""
            if opend:
                ret, frame = cap.read()
                shape = f" 首帧={frame.shape}" if ret and frame is not None else " 首帧读取失败"
            log("probe", f"{cam_id}  {cam['src']}  -> {'可用' if opend else '不可用'}{shape}")
            if cap:
                cap.release()
        except Exception as e:
            log("probe", f"{cam_id}  {cam['src']}  -> 异常: {e}")


def main():
    argv = [x for x in sys.argv[1:]]
    probe = "--probe" in argv or "--test" in argv
    cfg_path = DEFAULT_CONFIG_PATH
    if "-c" in argv and argv.index("-c") + 1 < len(argv):
        cfg_path = argv[argv.index("-c") + 1]
    if "--config" in argv and argv.index("--config") + 1 < len(argv):
        cfg_path = argv[argv.index("--config") + 1]

    if not os.path.isabs(cfg_path):
        cfg_path = os.path.join(os.getcwd(), cfg_path)
    store = ConfigStore(cfg_path)      # 运行期配置中心：检测线程每帧读它，设置页直接改它
    log("main", f"配置已加载: {cfg_path}  backend={store.get('backend')}")

    if probe:
        prebe_cameras(store)
        return

    cameras = store.cameras()
    if not cameras:
        raise ValueError("配置里没有摄像头(cameras)")

    build_model(store)

    stream_port = int(store.get("runtime.streamPort", 0) or 0)
    stream_host = str(store.get("runtime.streamHost", "0.0.0.0") or "0.0.0.0")
    if stream_port > 0:
        start_stream_server(stream_host, stream_port, store)
        log("main", f"实时预览已开启: http://<本机IP>:{stream_port}/  (设置页: /settings)")

    reporter = Repoter(store.get("backend"))
    reporter.start()

    cams_info = [
        {
            "id": c["id"],
            "src": str(c["src"]),
            "roi": c.get("roi"),
            "congestion": store.effective_congestion(c["id"]),
        }
        for c in cameras
    ]
    backend_url = str(store.get("backend") or "").rstrip("\\/")
    try:
        requests.post(f"{backend_url}/api/camera/register", json={
            "agentId": store.get("agentId", "box-01"),
            "cameras": cams_info,
            "congestion": store.section("congestion"),
            "streamPort": stream_port,
            "ts": int(time.time() * 1000),
        }, timeout=3)
    except Exception as e:
        log("main", f"注册失败（后端未起也行）: {e}")

    heart = Heartbeat(store.get("backend"), store.get("agentId", "box-01"), cams_info)
    heart.start()

    workers = [CameraWorker(cam, store, reporter) for cam in cameras]
    for w in workers:
        w.start()
    log("main", f"边缘程序启动，管理 {len(workers)} 路摄像头：{', '.join(w.cam_id for w in workers)}")

    try:
        for w in workers:
            w.join()
    except KeyBoardInterrupt:
        log("main", "收到打断信号，正在停止…")
        for w in workers:
            w.unning = False
        heart.unning = False
        reporter.unning = False


if __name__ == "__main__":
    main()
