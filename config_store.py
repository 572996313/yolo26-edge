# -*- coding: utf-8 -*-
"""
config_store.py — 运行期配置中心

- 启动时读 config.yaml
- 提供线程安全的读取（检测线程每帧都读，所以只做轻量 dict 访问）
- 设置页面保存时：校验 → 回写 config.yaml（保留原注释与排版）→ 更新内存
- 区分「可热更新」与「需重启」参数

热更新（立即生效，无需重启）：
    model.conf / model.imgsz / model.vehicleClasses
    runtime.pushInterval / frameInterval / imgQuality / drawOverlay
    congestion.*（全部阈值）

需重启：
    backend / agentId / model.weights / model.device
    runtime.tracker / streamPort / streamHost / cameras
"""
import copy
import os
import re
import threading

from ultralytics.utils import YAML

# 热更新字段（点分路径）
LIVE_KEYS = {
    "model.conf",
    "model.imgsz",
    "model.vehicleClasses",
    "runtime.pushInterval",
    "runtime.frameInterval",
    "runtime.imgQuality",
    "runtime.drawOverlay",
    "congestion.mode",
    "congestion.jamCount",
    "congestion.slowCount",
    "congestion.stopCount",
    "congestion.stopSpeed",
    "congestion.stopRatio",
    "congestion.jamSpeed",
    "congestion.slowSpeed",
    "congestion.smoothN",
    "congestion.staySeconds",
    "congestion.dwellMovePx",
    "congestion.dwellConfirmFrames",
    "congestion.dwellMissingSec",
}

# 支持在设置页面里改的字段（白名单，防止误写）
EDITABLE_KEYS = LIVE_KEYS | {
    "backend",
    "agentId",
    "model.weights",
    "model.device",
    "runtime.tracker",
    "runtime.streamPort",
    "runtime.streamHost",
}

# 字段元信息：类型 / 范围（给设置页前端和后端校验共用）
FIELD_META = {
    "model.weights": {"type": "str"},
    "model.device": {"type": "str"},
    "model.conf": {"type": "float", "min": 0.05, "max": 0.95, "step": 0.05},
    "model.imgsz": {"type": "int", "min": 320, "max": 1280, "step": 32},
    "model.vehicleClasses": {"type": "list_int"},
    "runtime.pushInterval": {"type": "float", "min": 0.5, "max": 60.0, "step": 0.5},
    "runtime.frameInterval": {"type": "float", "min": 0.1, "max": 10.0, "step": 0.1},
    "runtime.imgQuality": {"type": "int", "min": 30, "max": 95, "step": 5},
    "runtime.drawOverlay": {"type": "bool"},
    "runtime.tracker": {"type": "str"},
    "runtime.streamPort": {"type": "int", "min": 0, "max": 65535, "step": 1},
    "runtime.streamHost": {"type": "str"},
    "backend": {"type": "str"},
    "agentId": {"type": "str"},
    "congestion.mode": {"type": "enum", "choices": [
        "count", "stoppedCount", "stopRatio", "countAndRatio", "avgSpeed",
    ]},
    "congestion.jamCount": {"type": "int", "min": 0, "max": 500, "step": 1},
    "congestion.slowCount": {"type": "int", "min": 0, "max": 500, "step": 1},
    "congestion.stopCount": {"type": "int", "min": 0, "max": 500, "step": 1},
    "congestion.stopSpeed": {"type": "float", "min": 0.0, "max": 200.0, "step": 0.5},
    "congestion.stopRatio": {"type": "float", "min": 0.0, "max": 1.0, "step": 0.05},
    "congestion.jamSpeed": {"type": "float", "min": 0.0, "max": 200.0, "step": 0.5},
    "congestion.slowSpeed": {"type": "float", "min": 0.0, "max": 200.0, "step": 0.5},
    "congestion.smoothN": {"type": "int", "min": 1, "max": 60, "step": 1},
    "congestion.staySeconds": {"type": "float", "min": 0.0, "max": 86400.0, "step": 1.0},
    "congestion.dwellMovePx": {"type": "float", "min": 0.0, "max": 100.0, "step": 1.0},
    "congestion.dwellConfirmFrames": {"type": "int", "min": 1, "max": 30, "step": 1},
    "congestion.dwellMissingSec": {"type": "float", "min": 0.0, "max": 60.0, "step": 0.5},
}


def _get_path(cfg, dotted, default=None):
    cur = cfg
    for part in str(dotted).split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _set_path(cfg, dotted, value):
    parts = str(dotted).split(".")
    cur = cfg
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = value


def _format_yaml_value(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return ("%g" % value) if isinstance(value, float) else str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_format_yaml_value(v) for v in value) + "]"
    text = str(value)
    if text == "" or any(ch in text for ch in ":#[]{}\n\r\t\"'"):
        return '"' + text.replace('"', '\\"') + '"'
    return '"' + text + '"'


def _split_tail_comment(body):
    """把 '值  # 注释' 拆成 (值, '# 注释')"""
    idx = body.find("#")
    if idx < 0:
        return body, ""
    return body[:idx], body[idx:]


# 拥堵判定的全部可调项（顺序即页面与 YAML 里的顺序）
CONGESTION_KEYS = (
    "mode",
    "jamCount",
    "slowCount",
    "stopCount",
    "stopSpeed",
    "stopRatio",
    "jamSpeed",
    "slowSpeed",
    "smoothN",
    "staySeconds",
    "dwellMovePx",
    "dwellConfirmFrames",
    "dwellMissingSec",
)


def _camera_block(lines, camera_id):
    """定位 cameras 段里某一路的行范围，返回 (seg_start, seg_end, head, block_end)"""
    seg_start = None
    for idx, line in enumerate(lines):
        if re.match(r"^cameras\s*:\s*$", line.rstrip("\r\n")):
            seg_start = idx
            break
    if seg_start is None:
        return None
    seg_end = len(lines)
    for idx in range(seg_start + 1, len(lines)):
        if re.match(r"^[A-Za-z_][\w]*\s*:", lines[idx]):
            seg_end = idx
            break
    blocks = []
    for idx in range(seg_start + 1, seg_end):
        m = re.match(r"^(\s*)-\s*id\s*:\s*[\"']?([^\"'\s#]+)", lines[idx])
        if m:
            blocks.append([m.group(2), idx, seg_end])
    for i in range(len(blocks) - 1):
        blocks[i][2] = blocks[i + 1][1]
    for b in blocks:
        if b[0] == str(camera_id):
            return seg_start, seg_end, b[1], b[2]
    return None


def _camera_congestion_range(lines, head, block_end, key_indent):
    """在某路摄像头块里定位 congestion 子块，返回 (标题行号, 结束行号) 或 None"""
    cong_idx = None
    for idx in range(head + 1, block_end):
        if re.match(r"^" + re.escape(key_indent) + r"congestion\s*:\s*(#.*)?$", lines[idx]):
            cong_idx = idx
            break
    if cong_idx is None:
        return None
    sub_end = cong_idx + 1
    while sub_end < block_end:
        line = lines[sub_end]
        if not line.strip():
            break
        m = re.match(r"^(\s*)([A-Za-z_][\w]*)\s*:", line)
        if not m or len(m.group(1)) <= len(key_indent):
            break
        sub_end += 1
    return cong_idx, sub_end


def patch_camera_congestion_text(text, camera_id, values):
    """给某一路摄像头写入/更新 congestion 子块（逐键替换，保留行尾注释）。
    values: {key: 值}；键不存在就追加到子块末尾。"""
    lines = text.splitlines(True)
    found = _camera_block(lines, camera_id)
    if found is None:
        return text
    _, _, head, block_end = found
    head_indent = re.match(r"^(\s*)", lines[head]).group(1)
    key_indent = head_indent + "  "
    sub_indent = key_indent + "  "

    def newline_of(idx):
        return "\r\n" if lines[idx].endswith("\r\n") else "\n"

    located = _camera_congestion_range(lines, head, block_end, key_indent)
    if located is None:
        # 整块新建：插在 roi / src 之后
        insert_after = head
        for idx in range(head + 1, block_end):
            if re.match(r"^" + re.escape(key_indent) + r"(roi|src)\s*:", lines[idx]):
                insert_after = idx
        nl = newline_of(insert_after)
        if not lines[insert_after].endswith(("\n", "\r")):
            lines[insert_after] = lines[insert_after] + nl
        new_lines = [key_indent + "congestion:   # 本路单独标定（未写的键继承全局 congestion）" + nl]
        for key in CONGESTION_KEYS:
            if key in values:
                new_lines.append(sub_indent + key + ": " + _format_yaml_value(values[key]) + nl)
        for offset, new_line in enumerate(new_lines):
            lines.insert(insert_after + 1 + offset, new_line)
        return "".join(lines)

    cong_idx, sub_end = located
    for key, value in values.items():
        pattern = re.compile(
            r"^(" + re.escape(sub_indent) + re.escape(key) + r"\s*:\s*)([^#\n]*?)(\s*#.*)?(\r?\n)?$")
        target = None
        for idx in range(cong_idx + 1, sub_end):
            if pattern.match(lines[idx]):
                target = idx
                break
        if target is not None:
            m = pattern.match(lines[target])
            head_text, _old, comment, newline = m.group(1), m.group(2), m.group(3) or "", m.group(4) or "\n"
            lines[target] = head_text + _format_yaml_value(value) + comment + newline
        else:
            nl = newline_of(cong_idx)
            lines.insert(sub_end, sub_indent + key + ": " + _format_yaml_value(value) + nl)
            sub_end += 1
    return "".join(lines)


def remove_camera_congestion_text(text, camera_id):
    """删掉某一路摄像头的 congestion 子块（恢复继承全局默认）"""
    lines = text.splitlines(True)
    found = _camera_block(lines, camera_id)
    if found is None:
        return text
    _, _, head, block_end = found
    head_indent = re.match(r"^(\s*)", lines[head]).group(1)
    key_indent = head_indent + "  "
    located = _camera_congestion_range(lines, head, block_end, key_indent)
    if located is None:
        return text
    cong_idx, sub_end = located
    del lines[cong_idx:sub_end]
    return "".join(lines)


def patch_camera_roi_text(text, camera_id, polygon):
    """在 cameras 段落里给指定摄像头写入/替换 roi 行，保留缩进与行尾注释。
    polygon 为空（None / []）时写 roi: null。"""
    lines = text.splitlines(True)
    value = _format_yaml_value(polygon) if polygon else "null"

    # 1) 定位 cameras 段（到下一个顶层键为止）
    seg_start = None
    for idx, line in enumerate(lines):
        if re.match(r"^cameras\s*:\s*$", line.rstrip("\r\n")):
            seg_start = idx
            break
    if seg_start is None:
        return text
    seg_end = len(lines)
    for idx in range(seg_start + 1, len(lines)):
        if re.match(r"^[A-Za-z_][\w]*\s*:", lines[idx]):
            seg_end = idx
            break

    # 2) 找到该摄像头块
    blocks = []
    for idx in range(seg_start + 1, seg_end):
        m = re.match(r"^(\s*)-\s*id\s*:\s*[\"']?([^\"'\s#]+)", lines[idx])
        if m:
            blocks.append([m.group(2), idx, seg_end])
    for i in range(len(blocks) - 1):
        blocks[i][2] = blocks[i + 1][1]
    block = None
    for b in blocks:
        if b[0] == str(camera_id):
            block = b
            break
    if block is None:
        return text

    head, block_end = block[1], block[2]
    head_indent = re.match(r"^(\s*)", lines[head]).group(1)
    key_indent = head_indent + "  "

    roi_idx = None
    commented_roi_idx = None
    insert_after = head
    for idx in range(head + 1, block_end):
        line = lines[idx]
        if re.match(r"^\s*roi\s*:", line):
            roi_idx = idx
            break
        m_cmt = re.match(r"^\s*#\s*roi\s*:\s*(.*)$", line)
        if m_cmt and commented_roi_idx is None:
            commented_roi_idx = idx
        if re.match(r"^\s*src\s*:", line):
            insert_after = idx

    def newline_of(idx):
        return "\r\n" if lines[idx].endswith("\r\n") else "\n"

    if roi_idx is not None:
        old = lines[roi_idx]
        body = old.lstrip()[len("roi"):]  # 冒号及之后
        body = body.lstrip(" :")
        _val, tail = _split_tail_comment(body)
        lines[roi_idx] = key_indent + "roi: " + value + (("  " + tail.rstrip()) if tail else "") + newline_of(roi_idx)
    elif commented_roi_idx is not None:
        old = lines[commented_roi_idx]
        body = old.lstrip()[1:].lstrip()      # 去掉开头的 #
        body = re.sub(r"^roi\s*:\s*", "", body)
        _val, tail = _split_tail_comment(body)
        lines[commented_roi_idx] = (
            key_indent + "roi: " + value + (("  " + tail.rstrip()) if tail else "")
            + newline_of(commented_roi_idx)
        )
    else:
        nl = newline_of(insert_after)
        if not lines[insert_after].endswith(("\n", "\r")):
            lines[insert_after] = lines[insert_after] + nl
        lines.insert(insert_after + 1, key_indent + "roi: " + value + nl)

    return "".join(lines)


def patch_yaml_text(text, updates):
    """按行替换标量值，保留缩进、键顺序与行尾注释。updates: {dotted_path: value}"""
    lines = text.splitlines(True)
    # 建立「段落 -> 行范围」与「(段, 键) -> 行号」
    section_ranges = {}
    key_lines = {}
    current_section = None
    for idx, line in enumerate(lines):
        m_top = re.match(r"^([A-Za-z_][\w]*)\s*:\s*(.*)$", line)
        if m_top:
            current_section = m_top.group(1)
            section_ranges[current_section] = [idx, len(lines)]
            key_lines[(None, current_section)] = idx
            continue
        m_sub = re.match(r"^(\s+)([A-Za-z_][\w]*)\s*:\s*(.*)$", line)
        if m_sub and current_section:
            key_lines[(current_section, m_sub.group(2))] = idx

    for dotted, value in updates.items():
        if "." in dotted:
            section, key = dotted.split(".", 1)
        else:
            section, key = None, dotted
        idx = key_lines.get((section, key))
        if idx is None:
            continue
        line = lines[idx]
        pattern = re.compile(r"^(\s*" + re.escape(key) + r"\s*:\s*)([^#\n]*?)(\s*#.*)?(\r?\n)?$")
        m = pattern.match(line)
        if not m:
            continue
        head, _old, comment, newline = m.group(1), m.group(2), m.group(3) or "", m.group(4) or "\n"
        lines[idx] = head + _format_yaml_value(value) + comment + newline
    return "".join(lines)


class ConfigStore:
    """线程安全的运行期配置"""

    def __init__(self, path):
        self.path = str(path)
        self._lock = threading.RLock()
        self._version = 0
        loaded = YAML.load(self.path)
        if not isinstance(loaded, dict):
            raise ValueError(f"配置读出来不是字典: {self.path}")
        self._cfg = loaded

    # ---------- 读 ----------

    @property
    def version(self):
        with self._lock:
            return self._version

    def get(self, dotted, default=None):
        with self._lock:
            return _get_path(self._cfg, dotted, default)

    def class_labels(self):
        """类别编号 → 显示名（model.classLabels；键统一转 int，值统一转 str）。
        配置没写或格式不对时返回空 dict，由调用方回退到模型 names / 内置中文名。"""
        with self._lock:
            raw = _get_path(self._cfg, "model.classLabels", {}) or {}
            labels = {}
            if isinstance(raw, dict):
                for key, value in raw.items():
                    try:
                        cls_id = int(str(key).strip())
                    except Exception:
                        continue
                    text = str(value if value is not None else "").strip()
                    if text:
                        labels[cls_id] = text
            return labels

    def section(self, name):
        with self._lock:
            value = self._cfg.get(name)
            return copy.deepcopy(value) if isinstance(value, dict) else {}

    def cameras(self):
        with self._lock:
            return copy.deepcopy(self._cfg.get("cameras") or [])

    def snapshot(self):
        with self._lock:
            return copy.deepcopy(self._cfg)

    # ---------- 写 ----------

    def coerce(self, dotted, raw):
        """按 FIELD_META 把表单字符串转成正确类型并校验范围"""
        meta = FIELD_META.get(dotted)
        if meta is None:
            raise ValueError(f"不支持修改该参数: {dotted}")
        kind = meta.get("type", "str")
        if kind == "bool":
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in ("1", "true", "on", "yes", "是")
        if kind == "int":
            try:
                value = int(float(str(raw).strip()))
            except Exception:
                raise ValueError(f"{dotted} 需要整数，收到 {raw!r}")
        elif kind == "float":
            try:
                value = float(str(raw).strip())
            except Exception:
                raise ValueError(f"{dotted} 需要数字，收到 {raw!r}")
        elif kind == "list_int":
            if isinstance(raw, (list, tuple)):
                value = [int(v) for v in raw]
            else:
                text = str(raw).strip().strip("[]")
                value = [int(float(p)) for p in text.split(",") if p.strip()]
        elif kind == "enum":
            value = str(raw).strip()
            choices = meta.get("choices") or []
            if choices and value not in choices:
                raise ValueError(f"{dotted} 只能是 {' / '.join(choices)}（收到 {value}）")
            return value
        else:
            value = str(raw).strip()
        if kind in ("int", "float"):
            lo, hi = meta.get("min"), meta.get("max")
            if lo is not None and value < lo:
                raise ValueError(f"{dotted} 不能小于 {lo}（收到 {value}）")
            if hi is not None and value > hi:
                raise ValueError(f"{dotted} 不能大于 {hi}（收到 {value}）")
        return value

    def apply_updates(self, raw_updates):
        """raw_updates: {dotted_path: value}；返回 (live_keys, restart_keys, applied)"""
        cleaned = {}
        for dotted, raw in raw_updates.items():
            if dotted not in EDITABLE_KEYS:
                raise ValueError(f"不支持修改该参数: {dotted}")
            cleaned[dotted] = self.coerce(dotted, raw)

        with self._lock:
            old_text = ""
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    old_text = f.read()
            except Exception:
                pass
            new_text = patch_yaml_text(old_text, cleaned) if old_text else ""

            for dotted, value in cleaned.items():
                _set_path(self._cfg, dotted, value)
            self._version += 1

            if new_text:
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8", newline="") as f:
                    f.write(new_text)
                os.replace(tmp, self.path)

        live = sorted(k for k in cleaned if k in LIVE_KEYS)
        restart = sorted(k for k in cleaned if k not in LIVE_KEYS)
        return live, restart, cleaned

    # ---------- 每路摄像头的拥堵参数 ----------

    def effective_congestion(self, camera_id=None):
        """某一路最终生效的拥堵参数 = 全局 congestion 覆盖上 cameras[].congestion。
        camera_id 为 None 时只返回全局段。"""
        with self._lock:
            merged = copy.deepcopy(self._cfg.get("congestion") or {})
            if camera_id is None:
                return merged
            for cam in (self._cfg.get("cameras") or []):
                if str(cam.get("id")) == str(camera_id):
                    own = cam.get("congestion")
                    if isinstance(own, dict):
                        merged.update(copy.deepcopy(own))
                    return merged
            return merged

    def camera_congestion(self, camera_id):
        """某一路自己覆盖的那部分（未覆盖的键不出现）"""
        with self._lock:
            for cam in (self._cfg.get("cameras") or []):
                if str(cam.get("id")) == str(camera_id):
                    own = cam.get("congestion")
                    return copy.deepcopy(own) if isinstance(own, dict) else {}
            return {}

    def set_camera_congestion(self, camera_id, raw_updates):
        """保存某一路的拥堵参数（写进 cameras[].congestion，未传的键保持原样）。
        raw_updates: {key: 原始值}，key 必须在 CONGESTION_KEYS 内。返回最终生效的参数。"""
        cleaned = {}
        for key, raw in raw_updates.items():
            if key not in CONGESTION_KEYS:
                raise ValueError(f"不支持的拥堵参数: {key}")
            cleaned[key] = self.coerce("congestion." + key, raw)

        with self._lock:
            cams = self._cfg.get("cameras") or []
            target = None
            for cam in cams:
                if str(cam.get("id")) == str(camera_id):
                    target = cam
                    break
            if target is None:
                raise ValueError(f"没有这个摄像头: {camera_id}")

            own = target.get("congestion")
            if not isinstance(own, dict):
                own = {}
                target["congestion"] = own
            own.update(cleaned)

            old_text = ""
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    old_text = f.read()
            except Exception:
                pass
            if old_text:
                new_text = patch_camera_congestion_text(old_text, camera_id, own)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8", newline="") as f:
                    f.write(new_text)
                os.replace(tmp, self.path)
            self._version += 1
            return self.effective_congestion(camera_id)

    def reset_camera_congestion(self, camera_id):
        """清掉某一路的覆盖，恢复继承全局默认"""
        with self._lock:
            cams = self._cfg.get("cameras") or []
            target = None
            for cam in cams:
                if str(cam.get("id")) == str(camera_id):
                    target = cam
                    break
            if target is None:
                raise ValueError(f"没有这个摄像头: {camera_id}")
            target.pop("congestion", None)

            old_text = ""
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    old_text = f.read()
            except Exception:
                pass
            if old_text:
                new_text = remove_camera_congestion_text(old_text, camera_id)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8", newline="") as f:
                    f.write(new_text)
                os.replace(tmp, self.path)
            self._version += 1
            return self.effective_congestion(camera_id)

    def set_camera_roi(self, camera_id, polygon):
        """保存某路摄像头的检测区域（ROI）。polygon 为 [[x,y],...] 或 None（全画面）。
        热更新：写回 config.yaml 并把版本号 +1，检测线程下一轮就换用新 ROI。"""
        poly = None
        if polygon:
            cleaned = []
            for point in polygon:
                x, y = int(float(point[0])), int(float(point[1]))
                if x < 0 or y < 0:
                    raise ValueError("ROI 坐标不能为负数")
                cleaned.append([x, y])
            if len(cleaned) < 3:
                raise ValueError("ROI 至少需要 3 个点")
            poly = cleaned

        with self._lock:
            cams = self._cfg.get("cameras") or []
            found = None
            for cam in cams:
                if str(cam.get("id")) == str(camera_id):
                    found = cam
                    break
            if found is None:
                raise ValueError(f"没有这个摄像头: {camera_id}")
            found["roi"] = poly

            old_text = ""
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    old_text = f.read()
            except Exception:
                pass
            if old_text:
                new_text = patch_camera_roi_text(old_text, camera_id, poly)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8", newline="") as f:
                    f.write(new_text)
                os.replace(tmp, self.path)

            self._version += 1
            return poly
