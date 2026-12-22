# -*- coding: utf-8 -*-
"""
congestion.py — 拥堵判定器
配合 YOLO26 检测结果(车辆框 + 跟踪ID)判断：畅通 / 缓行 / 拥堵

除了判定结果，每次 analyze() 还会产出一份完整的调试明细（last_debug）：
每辆车的速度/位移/是否停车/是否在 ROI、状态平滑窗口的原始投票、阈值对照等，
供预览画面叠加标注与分析大屏使用。
协议: AGPL-3.0 (本项目走"路线A"，源码需公开)
"""
import time

import numpy as np
import cv2

STATUS_OK, STATUS_SLOW, STATUS_JAM = "畅通", "缓行", "拥堵"
_SIVERRITY = {STATUS_OK: 0, STATUS_SLOW: 1, STATUS_JAM: 2}

# 判定模式：对应现场几种常见的「怎么算堵车」说法
MODE_COUNT = "count"                 # 只看车数：区域内超过 jamCount 辆就算堵
MODE_STOPPED = "stoppedCount"        # 只看停着的车：停车数 >= stopCount 就算堵
MODE_RATIO = "stopRatio"             # 只看停车占比：占比 >= stopRatio 就算堵
MODE_COUNT_RATIO = "countAndRatio"   # 车够多 且 停车占比够高（默认，抗误检）
MODE_SPEED = "avgSpeed"              # 只看平均速度：平均速度 <= jamSpeed 就算堵
DEFAULT_MODE = MODE_COUNT_RATIO
MODE_CHOICES = (MODE_COUNT, MODE_STOPPED, MODE_RATIO, MODE_COUNT_RATIO, MODE_SPEED)
MODE_LABELS = {
    MODE_COUNT: "只看车数（超几辆就堵）",
    MODE_STOPPED: "只看停着的车数（多少辆不动算堵）",
    MODE_RATIO: "只看停车占比（多少比例不动算堵）",
    MODE_COUNT_RATIO: "车数 + 停车占比（默认）",
    MODE_SPEED: "只看平均速度（车流速度低于阈值算堵）",
}


class CongestionDetector:
    """基于车辆数 / 停车数 / 停车占比 / 平均速度的拥堵判定器"""

    _DWELL_SIZE_RATIO = 0.05   # 静止容忍半径 = max(dwellMovePx, 框宽 × 该比例)

    def __init__(self, roi_polygon=None,
                 smooth_n=5,
                 mode=DEFAULT_MODE,
                 jam_count=15, slow_count=8,
                 stop_count=8,
                 stop_speed=3.0, stop_ratio=0.6,
                 jam_speed=6.0, slow_speed=12.0,
                 stay_seconds=60.0,
                 dwell_move_px=8.0,
                 dwell_confirm_frames=3,
                 dwell_missing_sec=2.0):
        self.roi = roi_polygon            # [(x,y),...] 或 None=全画面
        self.smooth_n = max(int(smooth_n), 1)   # 状态平滑窗口(帧)
        self.mode = mode if mode in MODE_CHOICES else DEFAULT_MODE
        self.jam_count = jam_count        # 拥堵车辆数阈值
        self.slow_count = slow_count      # 缓行车辆数阈值
        self.stop_count = stop_count      # 停车车辆数阈值（stoppedCount 模式）
        self.stop_speed = stop_speed      # 视为"停车"的像素速度阈值(像素/秒)
        self.stop_ratio = stop_ratio      # 停车占比阈值
        self.jam_speed = jam_speed        # 拥堵平均速度上限（avgSpeed 模式，像素/秒）
        self.slow_speed = slow_speed      # 缓行平均速度上限（avgSpeed 模式，像素/秒）
        self.stay_seconds = max(float(stay_seconds or 0.0), 0.0)  # 长时间停留阈值(秒)，0=不判定
        try:
            self.dwell_move_px = max(float(dwell_move_px), 0.0)
        except (TypeError, ValueError):
            self.dwell_move_px = 8.0
        try:
            self.dwell_confirm_frames = max(int(dwell_confirm_frames), 1)
        except (TypeError, ValueError):
            self.dwell_confirm_frames = 3
        try:
            self.dwell_missing_sec = max(float(dwell_missing_sec), 0.0)
        except (TypeError, ValueError):
            self.dwell_missing_sec = 2.0
        self._hist = []                   # 最近 N 帧原始状态
        self._prev_centers = {}           # track_id -> (cx, cy, ts)
        self._stay_state = {}             # track_id -> 停留状态（锚点 / 静止起点 / 连续越界帧数 / 最后出现时间）
        self._stay_missing_frames = 2     # 兼容旧属性：漏检宽限已改为按时间 dwell_missing_sec
        self._roi_arr = None
        if roi_polygon:
            self._roi_arr = np.array(roi_polygon, np.float32)
        self.last_debug = None            # 最近一次 analyze() 的完整明细
        self.frame_index = 0

    @classmethod
    def from_config(cls, cfg, roi=None):
        """从 config.yaml 的 congestion 段构造"""
        cfg = cfg or {}
        return cls(roi_polygon=roi,
                   smooth_n=cfg.get("smoothN", 5),
                   mode=cfg.get("mode", DEFAULT_MODE),
                   jam_count=cfg.get("jamCount", 15),
                   slow_count=cfg.get("slowCount", 8),
                   stop_count=cfg.get("stopCount", 8),
                   stop_speed=cfg.get("stopSpeed", 3.0),
                   stop_ratio=cfg.get("stopRatio", 0.6),
                   jam_speed=cfg.get("jamSpeed", 6.0),
                   slow_speed=cfg.get("slowSpeed", 12.0),
                   stay_seconds=cfg.get("staySeconds", 60.0),
                   dwell_move_px=cfg.get("dwellMovePx", 8.0),
                   dwell_confirm_frames=cfg.get("dwellConfirmFrames", 3),
                   dwell_missing_sec=cfg.get("dwellMissingSec", 2.0))

    def apply_config(self, cfg):
        """热更新阈值（设置页面保存后调用），不影响已有跟踪状态"""
        cfg = cfg or {}
        mode = cfg.get("mode", self.mode)
        self.mode = mode if mode in MODE_CHOICES else DEFAULT_MODE
        self.smooth_n = max(int(cfg.get("smoothN", self.smooth_n)), 1)
        self.jam_count = cfg.get("jamCount", self.jam_count)
        self.slow_count = cfg.get("slowCount", self.slow_count)
        self.stop_count = cfg.get("stopCount", self.stop_count)
        self.stop_speed = cfg.get("stopSpeed", self.stop_speed)
        self.stop_ratio = cfg.get("stopRatio", self.stop_ratio)
        self.jam_speed = cfg.get("jamSpeed", self.jam_speed)
        self.slow_speed = cfg.get("slowSpeed", self.slow_speed)
        try:
            self.stay_seconds = max(float(cfg.get("staySeconds", self.stay_seconds)), 0.0)
        except (TypeError, ValueError):
            pass
        try:
            self.dwell_move_px = max(float(cfg.get("dwellMovePx", self.dwell_move_px)), 0.0)
        except (TypeError, ValueError):
            pass
        try:
            self.dwell_confirm_frames = max(int(cfg.get("dwellConfirmFrames", self.dwell_confirm_frames)), 1)
        except (TypeError, ValueError):
            pass
        try:
            self.dwell_missing_sec = max(float(cfg.get("dwellMissingSec", self.dwell_missing_sec)), 0.0)
        except (TypeError, ValueError):
            pass
        self._hist = self._hist[-self.smooth_n:]

    def reset_tracking(self):
        """清空跟踪相关状态：数据源重开/视频循环时调用，避免旧 ID 的停留计时串到新画面"""
        self._prev_centers = {}
        self._stay_state = {}
        self._hist = []

    def apply_roi(self, roi_polygon):
        """热更新检测区域（ROI），None=全画面；不重置跟踪状态"""
        self.roi = roi_polygon
        self._roi_arr = np.array(roi_polygon, np.float32) if roi_polygon else None

    def _in_roi(self, box_xyxy):
        if self._roi_arr is None:
            return True
        x1, y1, x2, y2 = box_xyxy
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        return cv2.pointPolygonTest(self._roi_arr, (cx, cy), False) >= 0

    def thresholds(self):
        """当前阈值快照（给分析大屏画对照线、给前端试算器）"""
        return {
            "mode": self.mode,
            "jamCount": self.jam_count,
            "slowCount": self.slow_count,
            "stopCount": self.stop_count,
            "stopSpeed": self.stop_speed,
            "stopRatio": self.stop_ratio,
            "jamSpeed": self.jam_speed,
            "slowSpeed": self.slow_speed,
            "smoothN": self.smooth_n,
            "staySeconds": self.stay_seconds,
            "dwellMovePx": self.dwell_move_px,
            "dwellConfirmFrames": self.dwell_confirm_frames,
            "dwellMissingSec": self.dwell_missing_sec,
        }

    def decide(self, cnt, stopped, ratio, avg_speed):
        """按当前模式给出原始判定（不含平滑）。抽成独立方法，方便前端试算复用同一套规则。"""
        if self.mode == MODE_COUNT:
            if cnt >= self.jam_count:
                return STATUS_JAM
            if cnt >= self.slow_count:
                return STATUS_SLOW
            return STATUS_OK
        if self.mode == MODE_STOPPED:
            if stopped >= self.stop_count:
                return STATUS_JAM
            if cnt >= self.slow_count:
                return STATUS_SLOW
            return STATUS_OK
        if self.mode == MODE_RATIO:
            if cnt > 0 and ratio >= self.stop_ratio:
                return STATUS_JAM
            if cnt >= self.slow_count:
                return STATUS_SLOW
            return STATUS_OK
        if self.mode == MODE_SPEED:
            if cnt <= 0 or avg_speed is None:
                return STATUS_OK
            if avg_speed <= self.jam_speed:
                return STATUS_JAM
            if avg_speed < self.slow_speed:
                return STATUS_SLOW
            return STATUS_OK
        # 默认：车数够多 且 停车占比够高
        if cnt >= self.jam_count and ratio >= self.stop_ratio:
            return STATUS_JAM
        if cnt >= self.slow_count:
            return STATUS_SLOW
        return STATUS_OK

    def update(self, boxes_xyxy, track_ids=None, classes=None):
        """兼容旧调用：返回 (状态, 车辆数, 停车占比)"""
        detail = self.analyze(boxes_xyxy, track_ids, classes)
        return detail["status"], detail["cnt"], detail["ratio"]

    def analyze(self, boxes_xyxy, track_ids=None, classes=None, timestamp=None):
        """完整分析：返回判定结果 + 每辆车的速度/位移等调试明细

        timestamp 用「读帧时刻」而不是「推理结束时刻」：位置来自那一帧，
        时间也要取同一时刻，否则推理耗时抖动会让速度忽高忽低。
        """
        now = float(timestamp) if timestamp is not None else time.time()
        self.frame_index += 1
        cnt, stopped, in_roi_skipped = 0, 0, 0
        vehicles = []
        cur_centers = {}

        for i, b in enumerate(boxes_xyxy):
            try:
                x1, y1, x2, y2 = [float(v) for v in b]
            except Exception:
                continue
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            inside = self._in_roi((x1, y1, x2, y2))
            tid = int(track_ids[i]) if track_ids is not None and i < len(track_ids) else -1
            cls_id = int(classes[i]) if classes is not None and i < len(classes) else -1

            speed = None
            disp = None
            dt = None
            is_stopped = None
            prev_center = None
            dwell_sec = None
            if tid >= 0:
                cur_centers[tid] = (cx, cy, now)
                prev = self._prev_centers.get(tid)
                if prev is not None:
                    px, py, pt = prev
                    prev_center = (round(px, 1), round(py, 1))
                    dt = max(now - pt, 1e-3)
                    disp = float(((cx - px) ** 2 + (cy - py) ** 2) ** 0.5)
                    speed = disp / dt
                    is_stopped = speed < self.stop_speed

                stay = self._stay_state.get(tid)
                if stay is not None and (now - stay.get("last_seen", now)) > self.dwell_missing_sec:
                    stay = None
                stationary_since = stay.get("stationary_since") if stay is not None else None
                anchor = stay.get("anchor") if stay is not None else None
                anchor_box_w = stay.get("anchor_box_w") if stay is not None else None
                moving_streak = int(stay.get("moving_streak", 0)) if stay is not None else 0

                if stationary_since is not None and anchor is not None:
                    # 锚点位移 + 容忍半径：框中心在半径内抖动不算移动，连续越界才确认开走
                    anchor_dist = float(((cx - anchor[0]) ** 2 + (cy - anchor[1]) ** 2) ** 0.5)
                    tolerance = max(
                        self.dwell_move_px,
                        (anchor_box_w or max(x2 - x1, 1.0)) * self._DWELL_SIZE_RATIO,
                    )
                    if anchor_dist <= tolerance:
                        moving_streak = 0
                    else:
                        moving_streak += 1
                        if moving_streak >= self.dwell_confirm_frames:
                            stationary_since = None
                            anchor = None
                            anchor_box_w = None
                            moving_streak = 0
                else:
                    moving_streak = 0
                    if is_stopped is True:
                        # 确认静止：静止起点取上一帧时刻，锚点记当前位置
                        stationary_since = (now - dt) if dt is not None else now
                        anchor = (cx, cy)
                        anchor_box_w = max(x2 - x1, 1.0)
                    else:
                        stationary_since = None
                        anchor = None
                        anchor_box_w = None

                if stationary_since is not None:
                    dwell_sec = max(now - stationary_since, 0.0)
                self._stay_state[tid] = {
                    "stationary_since": stationary_since,
                    "anchor": anchor,
                    "anchor_box_w": anchor_box_w,
                    "moving_streak": moving_streak,
                    "last_seen": now,
                }

            record = {
                "id": tid, "cls": cls_id,
                "box": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
                "cx": round(cx, 1), "cy": round(cy, 1),
                "prevCx": None if prev_center is None else prev_center[0],
                "prevCy": None if prev_center is None else prev_center[1],
                "speed": None if speed is None else round(speed, 2),
                "disp": None if disp is None else round(disp, 2),
                "dt": None if dt is None else round(dt, 3),
                "dwellSec": None if dwell_sec is None else round(dwell_sec, 1),
                "stopped": is_stopped, "inRoi": bool(inside), "counted": bool(inside),
            }

            if not inside:
                in_roi_skipped += 1
                if tid >= 0:
                    vehicles.append(record)
                continue

            cnt += 1
            if is_stopped:
                stopped += 1
            vehicles.append(record)

        self._prev_centers = cur_centers

        # 丢弃超过宽限时间没再出现的跟踪目标，避免旧 ID 的停留计时残留/串号
        stale_ids = [
            stay_tid for stay_tid, stay_state in self._stay_state.items()
            if now - stay_state.get("last_seen", now) > self.dwell_missing_sec
        ]
        for stay_tid in stale_ids:
            del self._stay_state[stay_tid]

        ratio = stopped / max(cnt, 1)
        in_roi_speeds = [v["speed"] for v in vehicles
                         if v["speed"] is not None and v["inRoi"]]
        avg_speed = (sum(in_roi_speeds) / len(in_roi_speeds)) if in_roi_speeds else None
        raw_status = self.decide(cnt, stopped, ratio, avg_speed)

        # 状态平滑：窗口内取众数，防抖动；票数相同时取更严重的一档
        self._hist.append(raw_status)
        self._hist = self._hist[-self.smooth_n:]
        votes = {STATUS_OK: 0, STATUS_SLOW: 0, STATUS_JAM: 0}
        for s in self._hist:
            votes[s] = votes.get(s, 0) + 1
        status = max(set(self._hist),
                     key=lambda s: (self._hist.count(s), _SIVERRITY[s]))

        tracked = sum(1 for v in vehicles if v["id"] >= 0)
        tracked_in_roi = sum(1 for v in vehicles if v["id"] >= 0 and v["inRoi"])
        speeds = in_roi_speeds

        # 长时间停留：只统计 ROI 内、已静止的车；只作为证据上报，不改变三值拥堵状态
        counted_dwells = [
            v["dwellSec"] for v in vehicles
            if v["counted"] and v.get("dwellSec") is not None
        ]
        max_dwell_sec = max(counted_dwells) if counted_dwells else 0.0
        long_stay = []
        if self.stay_seconds > 0:
            long_stay = [
                v for v in vehicles
                if v["counted"] and v.get("dwellSec") is not None
                and v["dwellSec"] >= self.stay_seconds
            ]
            long_stay.sort(key=lambda item: item["dwellSec"], reverse=True)
        long_stay_vehicles = [
            {
                "id": v["id"], "cls": v["cls"], "dwellSec": v["dwellSec"],
                "box": v["box"], "cx": v["cx"], "cy": v["cy"],
            }
            for v in long_stay
        ]

        detail = {
            "ts": int(now * 1000),
            "frame": self.frame_index,
            "mode": self.mode,
            "status": status,
            "rawStatus": raw_status,
            "cnt": cnt,
            "stopped": stopped,
            "ratio": round(ratio, 4),
            "inRoiSkipped": in_roi_skipped,
            "tracked": tracked,
            "trackedInRoi": tracked_in_roi,
            "trackerOk": tracked > 0,
            "avgSpeed": round(sum(speeds) / len(speeds), 2) if speeds else None,
            "maxSpeed": round(max(speeds), 2) if speeds else None,
            "minSpeed": round(min(speeds), 2) if speeds else None,
            "maxDwellSec": round(float(max_dwell_sec), 1),
            "longStayCount": len(long_stay_vehicles),
            "longStayVehicles": long_stay_vehicles,
            "smoothWindow": list(self._hist),
            "smoothVotes": votes,
            "smoothN": self.smooth_n,
            "thresholds": self.thresholds(),
            "roi": self.roi,
            "vehicles": vehicles,
        }
        self.last_debug = detail
        return detail
