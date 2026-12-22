# -*- coding: utf-8 -*-
"""
stream_server.py — 边缘端本地服务：实时预览（MJPEG）+ 参数设置页

检测线程每处理完一帧，就把「画好框的 JPEG」发布到 HUB；浏览器直接访问本机服务：

    http://<盒子IP>:8081/                 预览页（列出所有路）
    http://<盒子IP>:8081/stream/<camId>   MJPEG 流（大屏直接 <img src>）
    http://<盒子IP>:8081/frame/<camId>    最新一帧 JPEG（兜底/截图）
    http://<盒子IP>:8081/analyze          单路调试分析大屏（速度/跟踪/平滑/阈值/明细）
    http://<盒子IP>:8081/api/debug/<id>   单路调试明细 JSON（支持 ?cb= 回调，给页面轮询）
    http://<盒子IP>:8081/cams             各路状态 JSON
    http://<盒子IP>:8081/settings         参数设置页（改完即时生效或提示重启）
    http://<盒子IP>:8081/roi              检测区域可视化框选
    http://<盒子IP>:8081/api/config       配置 JSON（GET 读 / POST 改）

设置页改动会写回 config.yaml（保留注释），并热更新到正在运行的检测线程：
    model.conf / model.imgsz / model.vehicleClasses
    runtime.pushInterval / frameInterval / imgQuality / drawOverlay
    congestion.*
其余（backend / agentId / weights / device / tracker / streamPort / cameras）保存后需重启进程。
"""
import html
import json
import threading
import time
import flask

from config_store import (
    CONGESTION_KEYS,
    EDITABLE_KEYS,
    FIELD_META,
    LIVE_KEYS,
)

import recording_analysis
import recording_page as recording_ui

# 通用设置分组（与摄像头无关的部分）
GENERAL_GROUPS = [
    ("检测模型", "改完下一帧生效（imgsz 越大越准但更慢）", [
        ("model.conf", "置信度阈值", "", "低于这个分数就不算检测到；误检多就调高，漏检多就调低"),
        ("model.imgsz", "推理尺寸", "像素", "越大越准但更慢；俯拍小车建议 800~960"),
        ("model.vehicleClasses", "车辆类别编号", "逗号分隔", "模型输出里代表车辆的那几类，通常不用改"),
        ("model.weights", "权重文件", "需重启", "换模型才改，改完重启"),
    ]),
    ("运行与上报", "控制抽帧、上报频率与画面质量", [
        ("runtime.frameInterval", "抽帧间隔", "秒/帧", "越大越省 CPU 但画面越卡；也是速度标定的基准"),
        ("runtime.pushInterval", "上报间隔", "秒", "多久给后端推一次结果，和实时预览无关"),
        ("runtime.imgQuality", "抓拍图质量", "30~95", "上报图片的 JPEG 质量，越小越省流量"),
        ("runtime.drawOverlay", "抓拍图画检测框", "", "关掉只上报原图，省一点 CPU"),
    ]),
    ("连接与预览", "改动这些需要重启边缘程序", [
        ("backend", "业务后端地址", "需重启", "你的后端接口地址，见 BACKEND_API.md"),
        ("agentId", "盒子标识", "需重启", "多台盒子时用来区分"),
        ("model.device", "推理设备", "cpu / auto / 0", "有 N 卡填 0，没有就留 auto（会自动回退 cpu）"),
        ("runtime.tracker", "跟踪器配置", "需重启", "默认 bytetrack.yaml，一般不用改"),
        ("runtime.streamPort", "预览端口", "需重启", "实时预览/设置页端口，0 = 关闭预览"),
        ("runtime.streamHost", "预览监听地址", "需重启", "0.0.0.0 = 局域网可访问"),
    ]),
]

# 拥堵判定：按「判定方式」决定哪些参数有用
# (键, 名称, 单位, 说明)
CONGESTION_FIELDS = {
    "mode": ("判定方式", "", "先选“怎么算堵车”，下面的参数会只显示这一种用得到的"),
    "jamCount": ("拥堵车辆数", "辆", "区域内车数达到这个值就算拥堵"),
    "slowCount": ("缓行车辆数", "辆", "车数达到这个值（但没到拥堵）算缓行"),
    "stopCount": ("拥堵停车数", "辆", "停着的车达到这个数量就算拥堵"),
    "stopSpeed": ("停车速度阈值", "像素/秒", "车速低于这个值算“停着”；越大越容易判成停车"),
    "stopRatio": ("停车占比阈值", "0~1", "停着的车占比达到这个比例算拥堵，0.5 = 一半"),
    "jamSpeed": ("拥堵平均速度", "像素/秒", "区域内平均车速低于这个值算拥堵"),
    "slowSpeed": ("缓行平均速度", "像素/秒", "平均车速低于这个值算缓行"),
    "smoothN": ("状态平滑窗口", "帧", "最近 N 帧投票决定最终状态，越大越稳但反应越慢"),
    "staySeconds": ("长时间停留阈值", "秒", "同一辆车静止超过这个时长记入 longStayVehicles 上报给后端判断，不改变拥堵状态；0 = 不判定"),
    "dwellMovePx": ("停留容忍半径", "像素", "框中心偏离锚点不超过这个距离算原地抖动，不重置停留计时；实际半径取 max(该值, 框宽×5%)"),
    "dwellConfirmFrames": ("停留移动确认帧数", "帧", "连续多少帧偏离超过容忍半径才确认真的开走并重置计时，防止单帧抖动清零"),
    "dwellMissingSec": ("跟踪丢失宽限", "秒", "目标漏检/遮挡不超过这个时长，重新出现后继续原来的停留计时"),
}

MODE_FIELDS = {
    "count": ["jamCount", "slowCount", "smoothN", "staySeconds", "dwellMovePx", "dwellConfirmFrames", "dwellMissingSec"],
    "stoppedCount": ["stopCount", "stopSpeed", "slowCount", "smoothN", "staySeconds", "dwellMovePx", "dwellConfirmFrames", "dwellMissingSec"],
    "stopRatio": ["stopRatio", "stopSpeed", "slowCount", "smoothN", "staySeconds", "dwellMovePx", "dwellConfirmFrames", "dwellMissingSec"],
    "countAndRatio": ["jamCount", "stopRatio", "stopSpeed", "slowCount", "smoothN", "staySeconds", "dwellMovePx", "dwellConfirmFrames", "dwellMissingSec"],
    "avgSpeed": ["jamSpeed", "slowSpeed", "smoothN", "staySeconds", "dwellMovePx", "dwellConfirmFrames", "dwellMissingSec"],
}

# 每种模式一句话解释：为什么这些参数就够了
MODE_HINTS = {
    "count": "只看“车有多少辆”，和车动不动无关。适合卡口排队、停车场。",
    "stoppedCount": "只看“有多少辆车停住了”。适合车本来就不多、但真的堵死的情况。",
    "stopRatio": "只看“多大比例的车停住了”。适合车多车少都有的场景。",
    "countAndRatio": "车够多、而且大部分不动，两个条件同时满足才算堵，最抗误检。",
    "avgSpeed": "只看“车流整体走得多快”。适合判断车流是否停滞，不关心具体几辆。",
}

MODE_CHOICES = [
    ("countAndRatio", "车多 + 大部分不动（推荐）"),
    ("count", "只看车数（超几辆就算堵）"),
    ("stoppedCount", "只看停着的车数（几辆不动算堵）"),
    ("stopRatio", "只看停车占比（多少比例不动算堵）"),
    ("avgSpeed", "只看平均速度（车流速度低于阈值算堵）"),
]

# 表单里需要特殊渲染的字段
BOOL_KEYS = {"runtime.drawOverlay"}

PAGE_CSS = """
:root{--bg:#0a0e13;--panel:#141b24;--panel2:#1a2430;--border:#253041;
--text:#e6edf4;--muted:#8ea0b5;--acc:#4da3ff;--ok:#3ddc8f;--warn:#ffb454;--jam:#ff5d57}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(circle at 20% -10%,rgba(77,163,255,.10),transparent 55%),var(--bg);
color:var(--text);font-family:-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:14px;line-height:1.6}
a{color:var(--acc);text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:1080px;margin:0 auto;padding:24px 20px 60px}
.top{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:18px}
.logo{width:38px;height:38px;border-radius:10px;background:linear-gradient(135deg,#4da3ff,#3ddc8f);
color:#04121f;font-weight:800;font-size:20px;display:flex;align-items:center;justify-content:center}
h1{font-size:19px;margin:0}
.sub{color:var(--muted);font-size:12px;margin-top:2px}
.nav{margin-left:auto;display:flex;gap:8px}
.btn{display:inline-block;padding:7px 14px;border-radius:8px;border:1px solid var(--border);
background:var(--panel);color:var(--text);font-size:13px;cursor:pointer}
.btn:hover{background:var(--panel2);text-decoration:none}
.btn.primary{background:var(--acc);border-color:var(--acc);color:#04121f;font-weight:650}
.btn.primary:hover{filter:brightness(1.08)}
.card{background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:16px 18px;margin-bottom:14px}
.card h2{font-size:14px;margin:0 0 4px;color:var(--acc)}
.card .desc{color:var(--muted);font-size:12px;margin-bottom:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px 18px}
.field label{display:block;font-size:12.5px;color:var(--muted);margin-bottom:4px}
.field input,.field select{width:100%;padding:7px 10px;background:var(--bg2,#10161e);
border:1px solid var(--border);border-radius:7px;color:var(--text);font-size:13px;outline:none;
font-family:"SF Mono",Consolas,monospace}
.field input:focus,.field select:focus{border-color:var(--acc)}
.field .path{color:#5d6e83;font-size:10.5px;font-family:"SF Mono",Consolas,monospace;margin-top:3px}
.msg{padding:11px 15px;border-radius:9px;margin-bottom:14px;font-size:13px;white-space:pre-wrap}
.msg.ok{border-left:4px solid var(--ok);background:rgba(61,220,143,.08)}
.msg.err{border-left:4px solid var(--jam);background:rgba(255,93,87,.08)}
.msg.warn{border-left:4px solid var(--warn);background:rgba(255,180,84,.08)}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th,td{border:1px solid var(--border);padding:7px 10px;text-align:left}
th{background:var(--panel2);color:var(--acc);font-weight:600}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--ok);margin-right:6px}
.dot.off{background:#5d6e83}
.foot{color:#5d6e83;font-size:11.5px;margin-top:18px;font-family:"SF Mono",Consolas,monospace}
"""


class StreamHub:
    """每路最新一帧 JPEG 的内存中转站 + 条件变量（新帧到达时唤醒所有等待的 MJPEG 连接）"""

    HISTORY_LIMIT = 240     # 每路保留最近多少个调试点（给分析大屏画曲线）

    def __init__(self):
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._cams = {}     # cam_id -> {"jpeg", "seq", "ts", "meta", "history"}

    def publish(self, cam_id, jpeg_bytes, meta=None):
        with self._cond:
            st = self._cams.get(cam_id)
            if st is None:
                st = {"jpeg": b"", "seq": 0, "ts": 0.0, "meta": {}, "history": []}
                self._cams[cam_id] = st
            st["jpeg"] = jpeg_bytes
            st["seq"] += 1
            st["ts"] = time.time()
            if meta:
                st["meta"] = dict(meta)
                st["history"].append({
                    "ts": st["ts"],
                    "status": meta.get("status"),
                    "rawStatus": meta.get("rawStatus"),
                    "cnt": meta.get("carCount"),
                    "ratio": meta.get("stopRatio"),
                    "avgSpeed": meta.get("avgSpeed"),
                    "inferMs": meta.get("inferMs"),
                })
                st["history"] = st["history"][-self.HISTORY_LIMIT:]

            self._cond.notify_all()

    def snapshot(self, cam_id):
        with self._lock:
            st = self._cams.get(cam_id)
            if st is None:
                return None
            return st["jpeg"], st["seq"], st["ts"], dict(st["meta"])

    def wait_next(self, cam_id, last_seq, timeout=5.0):
        """等该路下一帧（seq > last_seq）；超时返回 (None, last_seq)"""
        with self._cond:
            deadline = time.time() + timeout
            while True:
                st = self._cams.get(cam_id)
                if st is not None and st["seq"] > last_seq and st["jpeg"]:
                    return st["jpeg"], st["seq"]
                remain = deadline - time.time()
                if remain <= 0:
                    return None, last_seq
                self._cond.wait(remain)

    def all_meta(self):
        with self._lock:
            out = []
            now = time.time()
            for cam_id in sorted(self._cams.keys()):
                st = self._cams[cam_id]
                out.append({
                    "id": cam_id,
                    "seq": st["seq"],
                    "ts": st["ts"],
                    "age": round(now - st["ts"], 1),
                    "meta": dict(st["meta"]),
                })
            return out

    def meta_of(self, cam_id):
        with self._lock:
            st = self._cams.get(str(cam_id))
            if st is None:
                return None
            return {
                "id": str(cam_id),
                "seq": st["seq"],
                "ts": st["ts"],
                "age": round(time.time() - st["ts"], 2),
                "meta": dict(st["meta"]),
                "history": list(st["history"]),
            }

HUB = StreamHub()
app = flask.Flask(__file__)

CONFIG_STORE = None     # 由 edge_agent 启动时注入


def _fmt_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return "" if value is None else str(value)


def _fmt_pct(value):
    try:
        return str(int(round(float(value) * 100))) + "%"
    except Exception:
        return "—"


def _field_html(dotted, label, unit, hint, value, control, extra_class="", data_attrs=""):
    suffix = f"（{unit}）" if unit else ""
    return (
        '<div class="field ' + extra_class + '" ' + data_attrs + '>'
        "<label>" + html.escape(label) + html.escape(suffix) + "</label>"
        + control
        + '<div class="path">' + html.escape(dotted) + "</div>"
        + ('<div class="tip">' + html.escape(hint) + "</div>" if hint else "")
        + "</div>"
    )


def _general_input_html(store, dotted):
    value = store.get(dotted)
    if dotted in BOOL_KEYS:
        checked_true = "selected" if bool(value) else ""
        checked_false = "" if bool(value) else "selected"
        return (
            '<select name="' + dotted + '">'
            '<option value="true" ' + checked_true + '>是</option>'
            '<option value="false" ' + checked_false + '>否</option>'
            "</select>"
        )
    shown = _fmt_value(value)
    return ('<input type="text" name="' + dotted + '" value="'
            + html.escape(shown, quote=True) + '" />')


def _camera_congestion_card(store, cam_id, cam_src):
    effective = store.effective_congestion(cam_id)
    own = store.camera_congestion(cam_id)
    mode = str(effective.get("mode") or "countAndRatio")

    options = ""
    for value, label in MODE_CHOICES:
        selected = " selected" if value == mode else ""
        options += ('<option value="' + html.escape(value, quote=True) + '"'
                    + selected + ">" + html.escape(label) + "</option>")

    fields = []
    # 判定方式放第一格
    fields.append(_field_html(
        "congestion.mode", "判定方式", "", CONGESTION_FIELDS["mode"][2],
        mode,
        '<select name="cam.' + html.escape(cam_id, quote=True) + '.mode" data-cam="'
        + html.escape(cam_id, quote=True) + '" onchange="onCamMode(this)">'
        + options + "</select>",
    ))

    for key in CONGESTION_KEYS:
        if key == "mode":
            continue
        label, unit, hint = CONGESTION_FIELDS[key]
        value = effective.get(key)
        shown = _fmt_value(value)
        control = ('<input type="text" name="cam.' + html.escape(cam_id, quote=True)
                   + "." + key + '" value="' + html.escape(shown, quote=True) + '" />')
        usable = [m for m, keys in MODE_FIELDS.items() if key in keys]
        fields.append(_field_html(
            "congestion." + key, label, unit, hint, value, control,
            extra_class="cam-field",
            data_attrs='data-cam="' + html.escape(cam_id, quote=True)
            + '" data-modes="' + ",".join(usable) + '"',
        ))

    overridden = "、".join(sorted(own.keys())) if own else "无（全部继承全局默认）"
    src_text = str(cam_src)
    if len(src_text) > 46:
        src_text = src_text[:46] + "…"

    return (
        '<section class="card cam-card" id="card-' + html.escape(cam_id, quote=True) + '">'
        "<h2>" + html.escape(cam_id) + " · 拥堵判定</h2>"
        '<div class="desc">数据源：<span class="mono">' + html.escape(src_text) + "</span>"
        + "　｜　本路单独标定，只显示当前判定方式用得上的参数"
        + "　｜　已覆盖：" + html.escape(overridden) + "</div>"
        '<div class="grid">' + "".join(fields) + "</div>"
        '<div class="hint" id="hint-' + html.escape(cam_id, quote=True) + '">'
        + html.escape(MODE_HINTS.get(mode, "")) + "</div>"
        '<div class="cam-actions">'
        '<button class="btn primary" type="submit">保存 ' + html.escape(cam_id) + " 的参数</button>"
        "</div></section>"
    )


def _render_settings(message="", level="ok", focus_cam=None):
    store = CONFIG_STORE
    rows = []
    cameras_html = []
    if store is not None:
        for title, desc, fields in GENERAL_GROUPS:
            inputs = []
            for dotted, label, unit, hint in fields:
                inputs.append(_field_html(
                    dotted, label, unit, hint, store.get(dotted),
                    _general_input_html(store, dotted)))
            rows.append(
                '<section class="card"><h2>' + html.escape(title) + "</h2>"
                '<div class="desc">' + html.escape(desc) + "</div>"
                '<div class="grid">' + "".join(inputs) + "</div></section>"
            )
        general_form = (
            '<form method="post" action="/settings">'
            '<input type="hidden" name="__general" value="1" />'
            + "".join(rows)
            + '<div style="display:flex;gap:10px;align-items:center">'
            + '<button class="btn primary" type="submit">保存通用设置</button>'
            + '<a class="btn" href="/settings">重新读取</a>'
            + '<a class="btn" href="/">看实时画面</a>'
            + "</div></form>"
        )

        # 每路摄像头一张卡片（各自独立 form）
        for cam in store.cameras():
            cam_id = str(cam.get("id"))
            card = _camera_congestion_card(store, cam_id, cam.get("src", ""))
            cameras_html.append(
                '<form method="post" action="/settings">' + card + "</form>"
                + '<form method="post" action="/settings/camera_reset" class="reset-form">'
                + '<input type="hidden" name="cameraId" value="' + html.escape(cam_id, quote=True) + '" />'
                + '<button class="btn" type="submit">'
                + html.escape(cam_id) + " 恢复继承全局默认</button></form>"
            )
        if not cameras_html:
            cameras_html.append('<section class="card">还没有配置摄像头</section>')
    else:
        general_form = '<div class="card">配置中心未初始化（预览服务没收到 ConfigStore）</div>'

    message_html = ""
    if message:
        message_html = '<div class="msg ' + level + '">' + html.escape(message) + "</div>"

    # 实时状态
    cams = HUB.all_meta()
    if cams:
        trs = []
        for c in cams:
            meta = c["meta"] or {}
            alive = "在线" if c["age"] < 20 else "无新帧"
            dot_cls = "dot" if c["age"] < 20 else "dot-off"
            trs.append(
                "<tr><td>" + html.escape(c["id"]) + "</td>"
                + '<td><span class="' + dot_cls + '"></span>' + alive + "</td>"
                + "<td>" + html.escape(str(meta.get("status", "—"))) + "</td>"
                + "<td>" + html.escape(str(meta.get("carCount", "—"))) + "</td>"
                + "<td>" + html.escape(_fmt_pct(meta.get("stopRatio"))) + "</td>"
                + "<td>" + html.escape(_mode_text(meta)) + "</td>"
                + "<td>" + html.escape(str(c["age"])) + "s</td></tr>"
            )
        status_html = (
            '<section class="card"><h2>实时状态</h2><div class="desc">'
            + "每路当前生效的判定方式与结果</div>"
            + "<table><tr><th>摄像头</th><th>画面</th><th>状态</th><th>车辆数</th>"
            + "<th>停车占比</th><th>判定方式</th><th>距今</th></tr>"
            + "".join(trs) + "</table></section>"
        )
    else:
        status_html = '<div class="card">还没有画面，等检测线程打开摄像头…</div>'

    hot = "、".join(sorted(LIVE_KEYS))
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1.0'>"
        "<title>边缘端设置 · YOLO26 拥堵监测</title><style>" + PAGE_CSS + """
.cam-card{border-left:3px solid var(--acc)}
.cam-card h2{color:var(--acc)}
.cam-field{transition:opacity .15s}
.cam-actions{margin-top:10px}
.reset-form{margin:-6px 0 18px}
.reset-form .btn{font-size:11.5px;padding:4px 10px;color:var(--muted)}
.tip{color:#4f5f72;font-size:11px;margin-top:2px;line-height:1.45}
.mono{font-family:"SF Mono",Consolas,monospace}
""" + "</style></head><body>"
        '<div class="wrap"><div class="top"><div class="logo">Y</div>'
        "<div><h1>边缘端设置</h1>"
        "<div class='sub'>拥堵参数按摄像头单独设置；保存后立即生效</div></div>"
        '<div class="nav"><a class="btn" href="/">实时画面</a>'
        '<a class="btn" href="/roi">检测区域</a>'
        '<a class="btn" href="/analyze">调试分析</a>'
        '<a class="btn" href="/recording">录像分析</a>'
        '<a class="btn" href="/cams">状态 JSON</a></div></div>'
        + message_html
        + status_html
        + '<h2 style="font-size:15px;margin:20px 0 10px;color:var(--acc)">按摄像头设置拥堵判定</h2>'
        + '<div class="desc" style="color:var(--muted);font-size:12.5px;margin-bottom:12px">'
        + "俯视、平视、只看得到正面的机位差别很大，所以每一路单独标定。"
        + "只改某一路时，只保存那一张卡片即可。"
        + "</div>"
        + "".join(cameras_html)
        + '<h2 style="font-size:15px;margin:24px 0 10px">通用设置</h2>'
        + general_form
        + "<div class='foot'>热更新字段：" + html.escape(hot) + "</div>"
        + "<script>var MODE_HINTS = " + json.dumps(MODE_HINTS, ensure_ascii=False) + ";"
        + """
function onCamMode(select) {
  var cam = select.getAttribute("data-cam");
  var mode = select.value;
  var nodes = document.querySelectorAll('[data-cam="' + cam + '"][data-modes]');
  for (var i = 0; i < nodes.length; i++) {
    var modes = nodes[i].getAttribute("data-modes").split(",");
    var usable = false;
    for (var j = 0; j < modes.length; j++) {
      if (modes[j] === mode) { usable = true; break; }
    }
    nodes[i].style.display = usable ? "" : "none";
    // 不相关的参数不提交，避免把一堆用不上的值写进配置
    var input = nodes[i].querySelector("input, select");
    if (input) { input.disabled = !usable; }
  }
  var hint = document.getElementById("hint-" + cam);
  if (hint) { hint.textContent = MODE_HINTS[mode] || ""; }
}
(function () {
  var selects = document.querySelectorAll("select[data-cam]");
  for (var i = 0; i < selects.length; i++) { onCamMode(selects[i]); }
})();
"""
        + "</script></div></body></html>"
    )


def _mode_text(meta):
    thresholds = (meta or {}).get("thresholds") or {}
    mode = thresholds.get("mode") or ""
    for value, label in MODE_CHOICES:
        if value == mode:
            return label.split("（")[0]
    return mode or "—"



@app.get("/")
def preview_index(**kwargs):
    cams = HUB.all_meta()
    if not cams:
        body = "<p>还没有摄像头画面，等边缘程序上报第一帧…</p>"
    else:
        body = ""
        for c in cams:
            cid = c["id"]
            meta = c["meta"] or {}
            body += ('<div style="display:inline-block;margin:8px;vertical-align:top">'
                     '<div style="margin-bottom:4px">' + cid
                     + ' &nbsp;<a href="/analyze?cameraId=' + cid + '">分析大屏</a>'
                     + ' &nbsp;<a href="/roi?cameraId=' + cid + '">画区域</a>'
                     + ' &nbsp;<span style="color:#8ea0b5">' + str(meta.get("status", ""))
                     + '</span></div>'
                     '<img src="/stream/' + cid + '" style="width:480px;border:1px solid #333" />'
                     '</div>')
    link = ('<p style="margin-bottom:16px"><a href="/settings">→ 参数设置</a>'
            ' &nbsp;|&nbsp; <a href="/roi">→ 画检测区域</a>'
            ' &nbsp;|&nbsp; <a href="/analyze">→ 调试分析大屏</a>'
            ' &nbsp;|&nbsp; <a href="/recording">→ 录像分析</a></p>')
    html_text = ("<!DOCTYPE html><html><head><meta charset='UTF-8'><title>边缘实时预览</title>"
                 "<style>body{background:#0b0f14;color:#ddd;font-family:sans-serif;padding:16px}"
                 "a{color:#4da3ff}</style></head>"
                 "<body><h3>边缘实时预览（MJPEG）</h3>" + link + body + "</body></html>")
    return html_text


ROI_JS = """
(function () {
  var cv = document.getElementById("roi-canvas");
  var ctx = cv.getContext("2d");
  var input = document.getElementById("roi-points");
  var hint = document.getElementById("roi-hint");
  var pts = INIT_POINTS || [];
  var img = new Image();

  function toText(points) {
    var out = [];
    for (var i = 0; i < points.length; i++) {
      out.push("[" + points[i][0] + "," + points[i][1] + "]");
    }
    return "[" + out.join(",") + "]";
  }

  function draw() {
    if (img.naturalWidth > 0) {
      cv.width = img.naturalWidth;
      cv.height = img.naturalHeight;
    }
    ctx.clearRect(0, 0, cv.width, cv.height);
    if (img.naturalWidth > 0) {
      ctx.drawImage(img, 0, 0, cv.width, cv.height);
    }
    if (pts.length > 0) {
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      for (var i = 1; i < pts.length; i++) {
        ctx.lineTo(pts[i][0], pts[i][1]);
      }
      if (pts.length >= 3) { ctx.closePath(); }
      ctx.fillStyle = "rgba(77,163,255,0.20)";
      ctx.fill();
      ctx.strokeStyle = "#4da3ff";
      ctx.lineWidth = 3;
      ctx.stroke();
      for (var j = 0; j < pts.length; j++) {
        ctx.beginPath();
        ctx.arc(pts[j][0], pts[j][1], 6, 0, 6.28318);
        ctx.fillStyle = "#ffd166";
        ctx.fill();
      }
    }
    input.value = toText(pts);
    if (pts.length === 0) {
      hint.textContent = "当前：全画面（点击画面添加点）";
    } else if (pts.length < 3) {
      hint.textContent = "当前：" + pts.length + " 个点，至少需要 3 个点";
    } else {
      hint.textContent = "当前：" + pts.length + " 个点（可以保存）";
    }
  }

  cv.addEventListener("click", function (ev) {
    if (!cv.offsetWidth) { return; }
    var sx = cv.width / cv.offsetWidth;
    var sy = cv.height / cv.offsetHeight;
    var x = (ev.offsetX * sx + 0.5) | 0;
    var y = (ev.offsetY * sy + 0.5) | 0;
    pts.push([x, y]);
    draw();
  });

  document.getElementById("roi-undo").addEventListener("click", function () {
    if (pts.length > 0) { pts.pop(); draw(); }
  });
  document.getElementById("roi-clear").addEventListener("click", function () {
    pts = [];
    draw();
  });
  img.onload = function () { draw(); };
  img.src = FRAME_SRC;
  draw();
})();
"""


ANALYZE_JS = """
(function () {
  var POLL_MS = 500;
  var tick = 0;
  var MODE_LABELS = {
    count: "只看车数（超几辆就算堵）",
    stoppedCount: "只看停着的车数（多少辆不动算堵）",
    stopRatio: "只看停车占比（多少比例不动算堵）",
    countAndRatio: "车数 + 停车占比（推荐）",
    avgSpeed: "只看平均速度（车流速度低于阈值算堵）"
  };

  function roundInt(value) {
    if (value === null || value === undefined) { return 0; }
    var num = value - 0;
    if (num !== num) { return 0; }
    if (num >= 0) { return (num + 0.5) | 0; }
    return -(((-num) + 0.5) | 0);
  }

  function txt(id, value) {
    var el = document.getElementById(id);
    if (el) { el.textContent = value; }
  }

  function statusClass(status) {
    if (status === "拥堵") { return "b-jam"; }
    if (status === "缓行") { return "b-slow"; }
    if (status === "畅通") { return "b-ok"; }
    return "b-idle";
  }

  function setBadge(id, status) {
    var el = document.getElementById(id);
    if (!el) { return; }
    el.className = "badge " + statusClass(status);
    el.textContent = status || "—";
  }

  function setModeTag(id, active) {
    var el = document.getElementById(id);
    if (!el) { return; }
    el.textContent = active ? "〔当前模式使用〕" : "";
  }

  function widthPct(current, total) {
    if (!total || total <= 0) { return "0%"; }
    var value = (current * 100) / total;
    if (value > 100) { value = 100; }
    if (value < 0) { value = 0; }
    return value + "%";
  }

  function numberOr(text, digits, fallback) {
    if (text === null || text === undefined) { return fallback || "-"; }
    var num = Number(text);
    if (num !== num) { return fallback || "-"; }
    if (digits === 2) {
      var scaled = roundInt(num * 100);
      return (scaled / 100) - 0;
    }
    if (digits === 1) {
      var scaled10 = roundInt(num * 10);
      return (scaled10 / 10) - 0;
    }
    return roundInt(num);
  }

  function renderChips(windowStates) {
    var box = document.getElementById("smooth-chips");
    if (!box) { return; }
    var out = "";
    for (var i = 0; i < windowStates.length; i++) {
      var s = windowStates[i];
      var cls = "chip c-ok";
      var label = "畅";
      if (s === "缓行") { cls = "chip c-slow"; label = "缓"; }
      else if (s === "拥堵") { cls = "chip c-jam"; label = "堵"; }
      out += '<span class="' + cls + '">' + label + "</span>";
    }
    box.innerHTML = out || '<span class="hint">暂无数据</span>';
  }

  // 旧配置兜底：模型 names 里的英文名 → 中文名；新配置用 model.classLabels（payload 的 classLabels）
  var CLASS_CN = {
    car: "小车",
    motorcycle: "摩托",
    bus: "公交",
    truck: "卡车",
    bicycle: "自行车",
    person: "行人",
    coal_truck: "煤车"
  };

  function classNameCn(classLabels, classNames, clsId) {
    if (clsId === undefined || clsId === null) { return "—"; }
    if (classLabels && classLabels[clsId] !== undefined && classLabels[clsId] !== null) {
      return String(classLabels[clsId]);
    }
    if (!classNames) { return "未知"; }
    var name = classNames[clsId];
    if (name === undefined || name === null) { return "未知"; }
    var cn = CLASS_CN[String(name).toLowerCase()];
    return cn || String(name);
  }

  function renderVehicles(vehicles, classLabels, classNames, thresholds) {
    var body = document.getElementById("veh-body");
    if (!body) { return; }
    if (!vehicles || vehicles.length === 0) {
      body.innerHTML = "<tr><td colspan='10' class='hint'>本帧没有检出车辆</td></tr>";
      return;
    }
    var staySeconds = (thresholds && thresholds.staySeconds) || 0;
    var out = "";
    for (var i = 0; i < vehicles.length; i++) {
      var v = vehicles[i];
      var rowCls = v.counted ? (v.stopped ? "stop" : "") : "outside";
      var dwellKnown = v.dwellSec !== null && v.dwellSec !== undefined;
      var isLongStay = staySeconds > 0 && v.counted && dwellKnown && v.dwellSec >= staySeconds;
      if (isLongStay) { rowCls = (rowCls ? rowCls + " " : "") + "longstay"; }
      var stopText = v.stopped === null || v.stopped === undefined
        ? "新目标" : (v.stopped ? "是" : "否");
      var clsText = classNameCn(classLabels, classNames, v.cls);
      var dwellText = dwellKnown ? numberOr(v.dwellSec, 1) : "—";
      out += "<tr class='" + rowCls + "'>"
        + "<td class='mono'>" + (v.id >= 0 ? "#" + v.id : "无") + "</td>"
        + "<td>" + clsText + "</td>"
        + "<td class='mono'>" + numberOr(v.speed, 1) + "</td>"
        + "<td class='mono'>" + numberOr(v.disp, 1) + "</td>"
        + "<td class='mono'>" + numberOr(v.dt, 2) + "</td>"
        + "<td class='mono" + (isLongStay ? " dwell-long" : "") + "'>" + dwellText + "</td>"
        + "<td>" + stopText + "</td>"
        + "<td>" + (v.inRoi ? "内" : "外") + "</td>"
        + "<td>" + (v.counted ? "计入" : "—") + "</td>"
        + "<td class='mono'>" + v.cx + " , " + v.cy + "</td>"
        + "</tr>";
    }
    body.innerHTML = out;
  }

  function drawSpark(canvasId, values, color, fixedMax) {
    var cv = document.getElementById(canvasId);
    if (!cv) { return; }
    var width = cv.offsetWidth || 320;
    var height = cv.offsetHeight || 62;
    cv.width = width;
    cv.height = height;
    var ctx = cv.getContext("2d");
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = "rgba(255,255,255,0.035)";
    ctx.fillRect(0, 0, width, height);
    if (!values || values.length < 2) { return; }

    var maxValue = fixedMax || 0;
    for (var i = 0; i < values.length; i++) {
      var value = values[i];
      if (value === null || value === undefined) { continue; }
      if (value > maxValue) { maxValue = value; }
    }
    if (maxValue <= 0) { maxValue = 1; }

    var pad = 4;
    ctx.beginPath();
    var started = false;
    var lastX = pad;
    var lastY = height - pad;
    for (var j = 0; j < values.length; j++) {
      var val = values[j];
      if (val === null || val === undefined) { continue; }
      var x = pad + ((width - pad * 2) * j) / (values.length - 1);
      var y = height - pad - ((height - pad * 2) * val) / maxValue;
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
      lastX = x;
      lastY = y;
    }
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.8;
    ctx.stroke();
    if (started) {
      ctx.lineTo(lastX, height - pad);
      ctx.lineTo(pad, height - pad);
      ctx.closePath();
      ctx.fillStyle = color.replace("rgb", "rgba").replace(")", ",0.13)");
      ctx.fill();
    }
  }

  function updateAll(data) {
    var meta = data.meta || {};
    var vehicles = data.vehicles || [];
    var history = data.history || [];
    var thresholds = meta.thresholds || {};
    var mode = thresholds.mode || "countAndRatio";
    txt("mode-text", MODE_LABELS[mode] || mode);
    setModeTag("tag-count", mode === "count" || mode === "countAndRatio");
    setModeTag("tag-stopped", mode === "stoppedCount");
    setModeTag("tag-ratio", mode === "stopRatio" || mode === "countAndRatio");
    setModeTag("tag-speed", mode === "avgSpeed");
    txt("age-text", data.age === undefined ? "—" : "画面延迟 " + data.age + " 秒"
        + " · 第 " + (meta.frame === undefined ? "-" : meta.frame) + " 帧");

    setBadge("k-status", meta.status);
    setBadge("k-raw", meta.rawStatus);
    var cntEl = document.getElementById("k-cnt");
    if (cntEl) {
      cntEl.textContent = (meta.carCount === undefined ? "-" : meta.carCount)
        + " 辆 / " + roundInt((meta.stopRatio || 0) * 100) + "%";
    }

    var cnt = meta.carCount || 0;
    var slowCount = thresholds.slowCount || 0;
    var jamCount = thresholds.jamCount || 0;
    var ratio = meta.stopRatio || 0;
    var ratioThreshold = thresholds.stopRatio || 0;
    var stopSpeed = thresholds.stopSpeed || 0;
    var avgSpeed = meta.avgSpeed;

    txt("b-cnt", cnt);
    txt("b-slow", slowCount);
    txt("b-jam", jamCount);
    var countScale = jamCount;
    if (slowCount > countScale) { countScale = slowCount; }
    if (cnt > countScale) { countScale = cnt; }
    if (countScale <= 0) { countScale = 1; }
    countScale = countScale * 1.15;
    var barCnt = document.getElementById("bar-cnt");
    if (barCnt) { barCnt.style.width = widthPct(cnt, countScale); }
    var barSlowMark = document.getElementById("bar-slow-mark");
    if (barSlowMark) { barSlowMark.style.left = widthPct(slowCount, countScale); }
    var barJamMark = document.getElementById("bar-jam-mark");
    if (barJamMark) { barJamMark.style.left = widthPct(jamCount, countScale); }

    var stoppedNow = meta.stopped || 0;
    var stopCount = thresholds.stopCount || 0;
    txt("b-stopped", stoppedNow);
    txt("b-stopnum", stopCount);
    var stoppedScale = stopCount > stoppedNow ? stopCount : stoppedNow;
    if (stoppedScale <= 0) { stoppedScale = 1; }
    stoppedScale = stoppedScale * 1.15;
    var barStopped = document.getElementById("bar-stopped");
    if (barStopped) { barStopped.style.width = widthPct(stoppedNow, stoppedScale); }
    var stopNumMark = document.getElementById("bar-stopnum-mark");
    if (stopNumMark) { stopNumMark.style.left = widthPct(stopCount, stoppedScale); }

    txt("b-ratio", roundInt(ratio * 100) + "%");
    txt("b-rthr", roundInt(ratioThreshold * 100) + "%");
    var barRatio = document.getElementById("bar-ratio");
    if (barRatio) { barRatio.style.width = widthPct(ratio, 1); }
    var thrMark = document.getElementById("bar-thr");
    if (thrMark) { thrMark.style.left = widthPct(ratioThreshold, 1); }

    txt("b-avg", avgSpeed === null || avgSpeed === undefined ? "-" : roundInt(avgSpeed));
    txt("b-sthr", roundInt(stopSpeed));
    var speedScale = stopSpeed * 4;
    if (avgSpeed !== null && avgSpeed !== undefined && avgSpeed * 1.3 > speedScale) {
      speedScale = avgSpeed * 1.3;
    }
    if (speedScale <= 0) { speedScale = 1; }
    var barSpeed = document.getElementById("bar-speed");
    if (barSpeed) { barSpeed.style.width = widthPct(avgSpeed || 0, speedScale); }
    var speedMark = document.getElementById("bar-sthr");
    if (speedMark) { speedMark.style.left = widthPct(stopSpeed, speedScale); }

    renderChips(meta.smoothWindow || []);
    var votes = meta.smoothVotes || {};
    txt("smooth-votes", "窗口 " + (meta.smoothN || 0) + " 帧 · 畅通 "
        + (votes["畅通"] || 0) + " 票 / 缓行 " + (votes["缓行"] || 0)
        + " 票 / 拥堵 " + (votes["拥堵"] || 0) + " 票　　绿=畅通 · 黄=缓行 · 红=拥堵");

    var trackerEl = document.getElementById("k-tracker");
    if (trackerEl) {
      trackerEl.textContent = meta.trackerOk
        ? ("生效 " + (meta.trackedInRoi || 0) + "/" + (meta.carCount || 0))
        : "未生效（检查跟踪器配置）";
      trackerEl.style.fontSize = "16px";
      trackerEl.style.color = meta.trackerOk ? "#3ddc8f" : "#ff5d57";
    }
    txt("k-speed",
        (meta.avgSpeed === null || meta.avgSpeed === undefined ? "-" : roundInt(meta.avgSpeed))
        + " / " + (meta.maxSpeed === null || meta.maxSpeed === undefined ? "-" : roundInt(meta.maxSpeed)));
    txt("k-infer", meta.inferMs === undefined ? "-" : meta.inferMs);
    var staySeconds = thresholds.staySeconds || 0;
    var maxDwell = meta.maxDwellSec === null || meta.maxDwellSec === undefined
      ? 0 : meta.maxDwellSec;
    var longStayText = staySeconds > 0
      ? ("长停阈值 " + numberOr(staySeconds, 0) + " 秒，超阈值 "
         + (meta.longStayCount || 0) + " 辆")
      : "未启用长停判定（staySeconds=0）";
    txt("k-extra", "检测区域外跳过 " + (meta.inRoiSkipped || 0) + " 辆 · 计入 "
        + cnt + " 辆 · 判定停车 " + (meta.stopped || 0) + " 辆 · 最慢 "
        + numberOr(meta.minSpeed, 1) + " 像素/秒 · 最久停留 "
        + numberOr(maxDwell, 1) + " 秒（" + longStayText + "）");

    renderVehicles(vehicles, meta.classLabels, meta.classNames, thresholds);

    var counts = [];
    var ratios = [];
    var speeds = [];
    for (var i = 0; i < history.length; i++) {
      counts.push(history[i].cnt);
      ratios.push(history[i].ratio);
      speeds.push(history[i].avgSpeed);
    }
    drawSpark("spark-cnt", counts, "rgb(255,180,84)", 0);
    drawSpark("spark-ratio", ratios, "rgb(77,163,255)", 1);
    drawSpark("spark-speed", speeds, "rgb(61,220,143)", 0);
    txt("c-cnt", counts.length ? counts[counts.length - 1] : "-");
    txt("c-ratio", ratios.length ? roundInt(ratios[ratios.length - 1] * 100) + "%" : "-");
    txt("c-speed", speeds.length && speeds[speeds.length - 1] !== null
        ? roundInt(speeds[speeds.length - 1]) : "-");

    txt("foot", "摄像头 " + data.cameraId + " · 帧序号 " + data.seq
        + " · 数据来自检测线程实时发布（无需读日志）");
  }

  window.handleDebug = function (data) {
    try {
      if (data && data.ok) { updateAll(data); }
    } catch (error) {
      var foot = document.getElementById("foot");
      if (foot) { foot.textContent = "渲染失败：" + error; }
    }
  };

  var currentScript = null;
  function pull() {
    tick += 1;
    var script = document.createElement("script");
    script.src = "/api/debug/" + encodeURIComponent(CAM_ID)
      + "?cb=handleDebug&_=" + tick;
    if (currentScript && currentScript.parentNode) {
      currentScript.parentNode.removeChild(currentScript);
    }
    currentScript = script;
    document.body.appendChild(script);
  }

  pull();
  setInterval(pull, POLL_MS);
})();
"""


def _query_param(name, default=""):
    try:
        url = str(getattr(flask.request, "url", "") or "")
    except Exception:
        return default
    if "?" not in url:
        return default
    query = url.split("?", 1)[1].split("#", 1)[0]
    for part in query.split("&"):
        if "=" in part:
            key, value = part.split("=", 1)
            if key == name:
                return value
    return default


def _query_int(name):
    """取 URL 上的整数参数（毫秒时间戳/序号），取不到返回 None"""
    text = _query_param(name)
    if not text:
        return None
    try:
        return int(float(text))
    except Exception:
        return None


def _polygon_js(polygon):
    if not polygon:
        return "[]"
    parts = []
    for point in polygon:
        parts.append("[" + str(int(float(point[0]))) + "," + str(int(float(point[1]))) + "]")
    return "[" + ",".join(parts) + "]"


def _render_roi(cam_id, message="", level="ok"):
    store = CONFIG_STORE
    if store is None:
        return "<html><body>配置中心未初始化</body></html>"

    cams = store.cameras()
    if not cams:
        return "<html><body>还没有配置摄像头</body></html>"

    cam_ids = [str(c.get("id")) for c in cams]
    if str(cam_id) not in cam_ids:
        cam_id = cam_ids[0]
    current = None
    for cam in cams:
        if str(cam.get("id")) == str(cam_id):
            current = cam
            break
    polygon = (current or {}).get("roi")
    roi_desc = "全画面" if not polygon else (str(len(polygon)) + " 个点")

    options = ""
    for cid in cam_ids:
        selected = " selected" if cid == str(cam_id) else ""
        options += ('<option value="' + html.escape(cid, quote=True) + '"' + selected + ">"
                    + html.escape(cid) + "</option>")

    message_html = ""
    if message:
        message_html = '<div class="msg ' + level + '">' + html.escape(message) + "</div>"

    frame_src = "/frame/" + cam_id + "?t=" + str(int(time.time() * 1000))
    polygon_js = _polygon_js(polygon)

    hidden_inputs = (
        '<input type="hidden" name="cameraId" value="'
        + html.escape(str(cam_id), quote=True) + '" />'
        '<input type="hidden" name="points" id="roi-points" value="'
        + html.escape(polygon_js, quote=True) + '" />'
    )
    page = (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1.0'>"
        "<title>检测区域 · YOLO26 拥堵监测</title><style>" + PAGE_CSS + """
canvas.roi{width:100%;max-width:980px;display:block;background:#05080c;
border:1px solid var(--border);border-radius:10px;cursor:crosshair}
""" + "</style></head><body>"
        '<div class="wrap"><div class="top"><div class="logo">Y</div>'
        "<div><h1>检测区域（ROI）</h1>"
        "<div class='sub'>在画面上点击，围出一块多边形；只有中心点落在区域内的车才计数</div></div>"
        '<div class="nav"><a class="btn" href="/">实时画面</a>'
        '<a class="btn" href="/settings">参数设置</a>'
        '<a class="btn" href="/analyze?cameraId=' + html.escape(str(cam_id), quote=True)
        + '">调试分析</a>'
        '<a class="btn" href="/recording?cameraId=' + html.escape(str(cam_id), quote=True)
        + '">录像分析</a>'
        '<a class="btn" href="/cams">状态 JSON</a></div></div>'
        + message_html
        + """
<section class="card">
  <h2>选摄像头</h2>
  <div class="desc">每路摄像头可以有自己的检测区域；当前生效：<b>""" + html.escape(roi_desc) + """</b></div>
  <form method="get" action="/roi">
    <select name="cameraId" onchange="this.form.submit()" style="padding:7px 10px;border-radius:7px;background:#10161e;color:#e6edf4;border:1px solid #253041">"""
        + options + """
    </select>
    <span style="color:var(--muted);font-size:12px;margin-left:8px">切换摄像头会重新加载画面</span>
  </form>
</section>
<section class="card">
  <h2>画区域</h2>
  <div class="desc">点一下加一个顶点，至少 3 个点；点「撤销上一点」回退，「清空」恢复全画面</div>
  <canvas id="roi-canvas" class="roi" width="640" height="360"></canvas>
  <form method="post" action="/roi" style="margin-top:12px;display:flex;gap:10px;flex-wrap:wrap;align-items:center">
    """ + hidden_inputs + """
    <button class="btn primary" type="submit">保存检测区域</button>
    <button class="btn" type="button" id="roi-undo">撤销上一点</button>
    <button class="btn" type="button" id="roi-clear">清空（全画面）</button>
    <span id="roi-hint" style="color:var(--muted);font-size:12.5px"></span>
  </form>
</section>
<div class="foot">保存后立即生效，无需重启；写入 config.yaml 的 cameras[].roi</div>
</div>
<script>
var FRAME_SRC = \"""" + frame_src + """\";
var INIT_POINTS = """ + polygon_js + """;
""" + ROI_JS + """
</script></body></html>"""
    )
    return page


@app.get("/roi")
def roi_page(**kwargs):
    return _render_roi(_query_param("cameraId"))


@app.post("/roi")
def roi_save(**kwargs):
    if CONFIG_STORE is None:
        return _render_roi("", "配置中心未初始化，无法保存", "err")
    form = {}
    try:
        form = dict(flask.request.form)
    except Exception:
        form = {}
    cam_id = form.get("cameraId", "")
    points_text = form.get("points", "[]")
    try:
        polygon = json.loads(points_text)
        if not isinstance(polygon, list):
            raise ValueError("points 需要是数组")
    except Exception:
        return _render_roi(cam_id, "点坐标解析失败：" + str(points_text)[:80], "err")
    try:
        saved = CONFIG_STORE.set_camera_roi(cam_id, polygon)
    except Exception as e:
        return _render_roi(cam_id, "保存失败：" + str(e), "err")
    if not saved:
        return _render_roi(cam_id, "已保存：恢复全画面检测", "ok")
    return _render_roi(cam_id, "已保存并立即生效：" + str(len(saved)) + " 个点", "ok")


@app.get("/settings")
def settings_page(**kwargs):
    return _render_settings()


@app.post("/settings")
def settings_save(**kwargs):
    if CONFIG_STORE is None:
        return _render_settings("配置中心未初始化，无法保存", "err")
    form = {}
    try:
        form = dict(flask.request.form)
    except Exception:
        form = {}

    general = {}
    if form.get("__general"):
        for dotted in EDITABLE_KEYS:
            if dotted.startswith("congestion."):
                continue          # 拥堵参数改为按摄像头保存
            if dotted in BOOL_KEYS:
                general[dotted] = form.get(dotted, "false")
            elif dotted in form:
                general[dotted] = form[dotted]

    # 按摄像头收集：字段名 cam.<camId>.<key>
    per_camera = {}
    for key, value in form.items():
        if not key.startswith("cam."):
            continue
        parts = key.split(".", 2)
        if len(parts) != 3:
            continue
        per_camera.setdefault(parts[1], {})[parts[2]] = value

    parts = []
    level = "ok"
    try:
        live, restart, _applied = CONFIG_STORE.apply_updates(general)
        if live:
            parts.append("通用设置已立即生效：" + "、".join(live))
        if restart:
            parts.append("通用设置已写入，需重启后生效：" + "、".join(restart))
            level = "warn"
    except Exception as e:
        return _render_settings("保存失败：" + str(e), "err")

    for cam_id, values in per_camera.items():
        try:
            effective = CONFIG_STORE.set_camera_congestion(cam_id, values)
            parts.append(cam_id + " 已生效：判定方式 "
                         + _mode_text({"thresholds": effective}) + "，共 "
                         + str(len(values)) + " 项")
        except Exception as e:
            return _render_settings(cam_id + " 保存失败：" + str(e), "err")

    if not parts:
        parts.append("没有变化")
    return _render_settings("保存成功。\n" + "\n".join(parts), level)


@app.post("/settings/camera_reset")
def settings_camera_reset(**kwargs):
    if CONFIG_STORE is None:
        return _render_settings("配置中心未初始化，无法保存", "err")
    form = {}
    try:
        form = dict(flask.request.form)
    except Exception:
        form = {}
    cam_id = str(form.get("cameraId", ""))
    try:
        CONFIG_STORE.reset_camera_congestion(cam_id)
    except Exception as e:
        return _render_settings("恢复失败：" + str(e), "err")
    return _render_settings(cam_id + " 已恢复为继承全局默认参数。", "ok")


@app.get("/api/config")
def api_config(**kwargs):
    if CONFIG_STORE is None:
        return flask.Response(json.dumps({"ok": False, "error": "config store not ready"}),
                              mimetype="application/json")
    editable = {}
    for dotted in EDITABLE_KEYS:
        editable[dotted] = CONFIG_STORE.get(dotted)
    camera_congestion = {}
    for cam in CONFIG_STORE.cameras():
        cam_id = str(cam.get("id"))
        camera_congestion[cam_id] = {
            "effective": CONFIG_STORE.effective_congestion(cam_id),
            "override": CONFIG_STORE.camera_congestion(cam_id),
        }
    body = json.dumps({
        "ok": True,
        "config": CONFIG_STORE.snapshot(),
        "editable": editable,
        "cameraCongestion": camera_congestion,
        "liveKeys": sorted(LIVE_KEYS),
        "fieldMeta": FIELD_META,
    })
    return flask.Response(body, mimetype="application/json")


@app.post("/api/config")
def api_config_update(**kwargs):
    if CONFIG_STORE is None:
        return flask.Response(json.dumps({"ok": False, "error": "config store not ready"}),
                              mimetype="application/json")
    data = flask.request.json
    if not isinstance(data, dict):
        return flask.Response(json.dumps({"ok": False, "error": "body 需要 JSON 对象"}),
                              mimetype="application/json")
    payload = data.get("config") if isinstance(data.get("config"), dict) else data
    try:
        live, restart, applied = CONFIG_STORE.apply_updates(payload)
    except Exception as e:
        return flask.Response(json.dumps({"ok": False, "error": str(e)}),
                              mimetype="application/json")
    body = json.dumps({
        "ok": True,
        "applied": applied,
        "appliedLive": live,
        "needRestart": restart,
    })
    return flask.Response(body, mimetype="application/json")


@app.get("/stream/<cameraId>")
def stream(**kwargs):
    cam_id = str(kwargs.get("cameraId") or "")
    if HUB.snapshot(cam_id) is None:
        return "camera not found: " + cam_id

    def gen():
        last = 0
        while True:
            jpeg, seq = HUB.wait_next(cam_id, last, timeout=5.0)
            if jpeg is None:
                # 5 秒没新帧，继续等（连接还在就保持住；客户端断开时 yield 会抛异常退出）
                continue
            last = seq
            head = ("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg)).encode()
            yield head + jpeg + b"\r\n"

    return flask.Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.get("/frame/<cameraId>")
def latest_frame(**kwargs):
    cam_id = str(kwargs.get("cameraId") or "")
    snap = HUB.snapshot(cam_id)
    if snap is None or not snap[0]:
        return "camera not found: " + cam_id
    return flask.Response(snap[0], mimetype="image/jpeg")


@app.get("/cams")
def cams_json(**kwargs):
    return flask.Response(json.dumps(HUB.all_meta()), mimetype="application/json")


@app.get("/api/debug/<cameraId>")
def debug_json(**kwargs):
    """单路调试明细：聚合指标 + 每辆车速度 + 平滑窗口 + 最近历史（给分析大屏用）"""
    cam_id = str(kwargs.get("cameraId") or "")
    info = HUB.meta_of(cam_id)
    callback = _query_param("cb")
    if info is None:
        payload = {"ok": False, "cameraId": cam_id, "error": "no frame yet"}
    else:
        meta = info.get("meta") or {}
        payload = {
            "ok": True,
            "cameraId": cam_id,
            "seq": info.get("seq"),
            "ts": info.get("ts"),
            "age": info.get("age"),
            "meta": meta,
            "vehicles": meta.get("vehicles") or [],
            "history": info.get("history") or [],
        }
    body = json.dumps(payload)
    if callback:
        body = callback + "(" + body + ");"
        return flask.Response(body, mimetype="application/javascript")
    return flask.Response(body, mimetype="application/json")


@app.get("/recording")
def recording_page_view(**kwargs):
    return recording_ui.render_recording_page(CONFIG_STORE, _query_param("cameraId"))


@app.get("/api/recording/source/<cameraId>")
def recording_source(**kwargs):
    cam_id = str(kwargs.get("cameraId") or "")
    info = recording_analysis.camera_source_info(CONFIG_STORE, cam_id)
    if not info or not info.get("isLocalPath") or not info.get("exists"):
        return "local video not found: " + cam_id, 404
    return flask.send_file(info["path"], conditional=True)


@app.post("/api/recording/create")
def recording_create(**kwargs):
    data = flask.request.get_json(silent=True) or {}
    try:
        created = recording_analysis.create_sessions(
            CONFIG_STORE,
            data.get("cameraId"),
            data.get("startSec"),
            data.get("endSec"),
            data.get("segmentSec", 0),
        )
    except Exception as error:
        body = json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False)
        return flask.Response(body, status=400, mimetype="application/json")
    body = json.dumps({"ok": True, "sessions": created}, ensure_ascii=False)
    return flask.Response(body, mimetype="application/json")


@app.get("/api/recording/sessions")
def recording_sessions(**kwargs):
    body = json.dumps({"ok": True, "sessions": recording_analysis.list_sessions()},
                      ensure_ascii=False)
    return flask.Response(body, mimetype="application/json")


@app.get("/api/recording/session/<sessionId>")
def recording_session(**kwargs):
    detail = recording_analysis.get_session_detail(str(kwargs.get("sessionId") or ""))
    if detail is None:
        body = json.dumps({"ok": False, "error": "session not found"}, ensure_ascii=False)
        return flask.Response(body, status=404, mimetype="application/json")
    payload = {"ok": True}
    payload.update(detail)
    return flask.Response(json.dumps(payload, ensure_ascii=False),
                          mimetype="application/json")


@app.get("/api/recording/session/<sessionId>/frame/<int:seq>")
def recording_frame(**kwargs):
    payload = recording_analysis.get_frame_detail(
        str(kwargs.get("sessionId") or ""), int(kwargs.get("seq")))
    if payload is None:
        body = json.dumps({"ok": False, "error": "frame not found"}, ensure_ascii=False)
        return flask.Response(body, status=404, mimetype="application/json")
    return flask.Response(json.dumps(payload, ensure_ascii=False),
                          mimetype="application/json")


@app.get("/api/recording/session/<sessionId>/frame/<int:seq>/image")
def recording_frame_image(**kwargs):
    session_id = str(kwargs.get("sessionId") or "")
    seq = int(kwargs.get("seq"))
    want_raw = str(flask.request.args.get("raw", "")).strip().lower() in ("1", "true", "yes")
    if want_raw:
        raw_path = recording_analysis.get_raw_frame_image_path(session_id, seq)
        if raw_path:
            return flask.send_file(raw_path, mimetype="image/jpeg", conditional=True)
    path = recording_analysis.get_frame_image_path(session_id, seq)
    if not path:
        return "frame image not found", 404
    return flask.send_file(path, mimetype="image/jpeg", conditional=True)


@app.post("/api/recording/session/<sessionId>/delete")
def recording_session_delete(**kwargs):
    try:
        deleted = recording_analysis.delete_session(str(kwargs.get("sessionId") or ""))
    except Exception as error:
        body = json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False)
        return flask.Response(body, status=400, mimetype="application/json")
    body = json.dumps({"ok": bool(deleted)}, ensure_ascii=False)
    return flask.Response(body, status=200 if deleted else 404,
                          mimetype="application/json")


@app.get("/analyze")
def analyze_page(**kwargs):
    cam_id = _query_param("cameraId")
    cams = HUB.all_meta()
    if not cams:
        return ("<html><body style='background:#0a0e13;color:#e6edf4;font-family:sans-serif;padding:30px'>"
                "<h3>还没有画面</h3><p>等边缘程序打开摄像头后刷新；"
                "<a style='color:#4da3ff' href='/analyze'>刷新</a></p></body></html>")
    cam_ids = [c["id"] for c in cams]
    if cam_id not in cam_ids:
        cam_id = cam_ids[0]

    options = ""
    for cid in cam_ids:
        selected = " selected" if cid == cam_id else ""
        options += ('<option value="' + html.escape(cid, quote=True) + '"' + selected + ">"
                    + html.escape(cid) + "</option>")

    camera_info = recording_analysis.camera_source_info(CONFIG_STORE, cam_id)
    recording_available = bool(
        camera_info and camera_info.get("isLocalPath") and camera_info.get("exists"))
    if recording_available:
        recording_card_html = (
            "<div class='desc'>当前摄像头是本地视频源；逐帧回看与阈值试算已独立为「录像分析」："
            "按时间段截取成本地文件后分析，不再占用内存缓存。</div>"
            "<a class='btn primary' href='/recording?cameraId="
            + html.escape(cam_id, quote=True) + "'>打开录像分析</a>"
        )
    else:
        recording_card_html = (
            "<div class='desc'>当前摄像头的 src 不是本地视频文件，录像分析不可用；"
            "仅 src 为本地 mp4/avi 等文件时支持按时间段截取并逐帧分析。</div>"
        )

    page = (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1.0'>"
        "<title>调试分析 · " + html.escape(cam_id) + "</title><style>" + PAGE_CSS + """
.wide{max-width:1560px;margin:0 auto;padding:18px 20px 50px}
.toolbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:14px}
.toolbar select{padding:7px 10px;border-radius:7px;background:#10161e;color:#e6edf4;
border:1px solid #253041;font-size:13px}
.layout{display:grid;grid-template-columns:minmax(420px,1fr) minmax(430px,1fr);gap:14px;align-items:start}
.video-card{padding:10px}
.video-card img{width:100%;display:block;border-radius:8px;background:#05080c}
.badge{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11.5px;font-weight:650}
.b-ok{background:rgba(61,220,143,.16);color:#3ddc8f;border:1px solid rgba(61,220,143,.4)}
.b-slow{background:rgba(255,180,84,.16);color:#ffb454;border:1px solid rgba(255,180,84,.4)}
.b-jam{background:rgba(255,93,87,.16);color:#ff5d57;border:1px solid rgba(255,93,87,.4)}
.b-idle{background:rgba(142,160,181,.14);color:#8ea0b5;border:1px solid rgba(142,160,181,.35)}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:12px}
.kpi{background:var(--panel2);border:1px solid var(--border);border-radius:10px;padding:10px 12px}
.kpi .k{color:var(--muted);font-size:11.5px;letter-spacing:.4px}
.kpi .v{font-size:21px;font-weight:700;font-family:"SF Mono",Consolas,monospace;line-height:1.25}
.kpi .u{font-size:11px;color:var(--muted);font-weight:400;margin-left:2px}
.bar-wrap{margin:9px 0 3px}
.bar-head{display:flex;justify-content:space-between;font-size:12px;color:var(--muted);margin-bottom:4px}
.bar-head b{color:var(--text);font-family:"SF Mono",Consolas,monospace}
.bar{position:relative;height:9px;background:#0c1219;border-radius:5px;overflow:hidden}
.bar i{display:block;height:100%;border-radius:5px;transition:width .25s}
.bar .mark{position:absolute;top:-3px;width:2px;height:15px;background:#ffd166}
.chips{display:flex;gap:5px;flex-wrap:wrap;margin:6px 0 2px}
.chip{width:30px;height:26px;border-radius:6px;font-size:11px;font-weight:700;
display:flex;align-items:center;justify-content:center;font-family:Consolas,monospace}
.c-ok{background:rgba(61,220,143,.18);color:#3ddc8f;border:1px solid rgba(61,220,143,.45)}
.c-slow{background:rgba(255,180,84,.18);color:#ffb454;border:1px solid rgba(255,180,84,.45)}
.c-jam{background:rgba(255,93,87,.18);color:#ff5d57;border:1px solid rgba(255,93,87,.45)}
.charts{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.chart-box{background:var(--panel2);border:1px solid var(--border);border-radius:10px;padding:9px 10px 6px}
.chart-box .ct{font-size:12px;color:var(--muted);margin-bottom:5px;display:flex;justify-content:space-between}
.chart-box .ct b{color:var(--text);font-family:"SF Mono",Consolas,monospace;font-size:12.5px}
canvas.spark{width:100%;height:62px;display:block}
table.compact td,table.compact th{padding:5px 8px;font-size:12px}
tr.stop td{background:rgba(255,93,87,.10)}
tr.outside td{color:#6b7b8d}
tr.longstay td{background:rgba(255,93,87,.22);font-weight:700}
.dwell-long{color:#ff5d57;font-weight:700}
.mono{font-family:"SF Mono",Consolas,monospace}
.hint{color:var(--muted);font-size:12px}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:11.5px;color:var(--muted);margin-top:8px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
.mode-tag{color:var(--acc);font-size:11px;font-weight:600}
""" + "</style></head><body><div class='wide'>"
        "<div class='top'><div class='logo'>Y</div><div><h1>调试分析大屏</h1>"
        "<div class='sub'>单路摄像头的跟踪 / 速度 / 状态平滑 / 阈值对照，边看画面边调参</div></div>"
        "<div class='nav'><a class='btn' href='/'>实时画面</a>"
        "<a class='btn' href='/recording?cameraId=" + html.escape(cam_id, quote=True) + "'>录像分析</a>"
        "<a class='btn' href='/settings'>参数设置</a>"
        "<a class='btn' href='/roi?cameraId=" + html.escape(cam_id, quote=True) + "'>画检测区域</a></div></div>"
        "<div class='toolbar'><span class='hint'>摄像头</span>"
        "<select id='cam-select' onchange=\"location.href='/analyze?cameraId='+this.value\">"
        + options + "</select>"
        "<span class='hint' id='age-text'>等待数据…</span>"
        "<span class='hint' style='margin-left:auto'>每 0.5 秒刷新一次（画面走实时视频流）</span></div>"
        "<div class='layout'>"
        "<div class='card video-card'>"
        "<img id='live' src='/stream/" + html.escape(cam_id, quote=True) + "' alt='实时画面' />"
        "<div class='legend'>"
        "<span><i style='background:#46a3ff'></i>检测区域边界</span>"
        "<span><i style='background:#84dc82'></i>计入且在移动</span>"
        "<span><i style='background:#f04646'></i>计入且判定停车</span>"
        "<span><i style='background:#8c8c8c'></i>检测区域外（不计数）</span>"
        "</div></div>"
        "<div>"
        "<div class='card' style='padding:14px 16px'>"
        "<h2 style='margin-bottom:10px'>判定链路</h2>"
        "<div class='kpis'>"
        "<div class='kpi'><div class='k'>最终状态（平滑后）</div><div class='v' id='k-status'>—</div></div>"
        "<div class='kpi'><div class='k'>本帧原始状态</div><div class='v' id='k-raw'>—</div></div>"
        "<div class='kpi'><div class='k'>车数 / 停车占比</div><div class='v' id='k-cnt' style='font-size:17px;white-space:nowrap'>—</div></div>"
        "</div>"
        "<div class='hint' style='margin:2px 0 10px'>判定方式：<b id='mode-text'>—</b></div>"
        "<div class='bar-wrap'><div class='bar-head'><span>车辆数（黄=缓行线，红=拥堵线）"
        "<span class='mode-tag' id='tag-count'></span></span>"
        "<b><span id='b-cnt'>0</span> 辆 · 缓行 <span id='b-slow'>0</span>"
        " · 拥堵 <span id='b-jam'>0</span></b></div>"
        "<div class='bar'><i id='bar-cnt' style='width:0;background:#4da3ff'></i>"
        "<span class='mark' id='bar-slow-mark' style='left:0'></span>"
        "<span class='mark' id='bar-jam-mark' style='left:0;background:#ff5d57'></span></div></div>"
        "<div class='bar-wrap'><div class='bar-head'><span>停着的车数（红刻度 = 拥堵停车数）"
        "<span class='mode-tag' id='tag-stopped'></span></span>"
        "<b><span id='b-stopped'>0</span> / <span id='b-stopnum'>0</span> 辆</b></div>"
        "<div class='bar'><i id='bar-stopped' style='width:0;background:#ffb454'></i>"
        "<span class='mark' id='bar-stopnum-mark' style='left:0;background:#ff5d57'></span></div></div>"
        "<div class='bar-wrap'><div class='bar-head'><span>停车占比（黄刻度 = 停车占比阈值）"
        "<span class='mode-tag' id='tag-ratio'></span></span>"
        "<b><span id='b-ratio'>0%</span> / <span id='b-rthr'>0%</span></b></div>"
        "<div class='bar'><i id='bar-ratio' style='width:0;background:#4da3ff'></i>"
        "<span class='mark' id='bar-thr' style='left:0'></span></div></div>"
        "<div class='bar-wrap'><div class='bar-head'><span>平均速度（黄刻度 = 停车速度阈值）"
        "<span class='mode-tag' id='tag-speed'></span></span>"
        "<b><span id='b-avg'>-</span> / <span id='b-sthr'>-</span> 像素/秒</b></div>"
        "<div class='bar'><i id='bar-speed' style='width:0;background:#3ddc8f'></i>"
        "<span class='mark' id='bar-sthr' style='left:0'></span></div></div>"
        "</div>"
        "<div class='card' style='padding:14px 16px'>"
        "<h2>状态平滑窗口</h2>"
        "<div class='desc'>窗口内最近 N 帧的原始判定（左旧右新），最终取众数；票数相同取更严重一档</div>"
        "<div class='chips' id='smooth-chips'></div>"
        "<div class='hint' id='smooth-votes'></div>"
        "</div>"
        "<div class='card' style='padding:14px 16px'>"
        "<h2>跟踪与性能</h2>"
        "<div class='kpis'>"
        "<div class='kpi'><div class='k'>跟踪器</div><div class='v' id='k-tracker' style='font-size:16px'>—</div></div>"
        "<div class='kpi'><div class='k'>平均 / 最快（像素/秒）</div><div class='v' id='k-speed' style='font-size:16px'>—</div></div>"
        "<div class='kpi'><div class='k'>推理耗时（毫秒）</div><div class='v' id='k-infer'>—</div></div>"
        "</div>"
        "<div class='hint' id='k-extra'></div>"
        "</div>"
        "</div></div>"
        "<div class='card' style='padding:14px 16px'>"
        "<h2>最近 240 帧趋势</h2>"
        "<div class='desc'>推理帧序号递增；曲线抖动大说明阈值卡在临界值，需要调平滑窗口或阈值</div>"
        "<div class='charts'>"
        "<div class='chart-box'><div class='ct'><span>车辆数（辆）</span><b id='c-cnt'>-</b></div>"
        "<canvas class='spark' id='spark-cnt'></canvas></div>"
        "<div class='chart-box'><div class='ct'><span>停车占比</span><b id='c-ratio'>-</b></div>"
        "<canvas class='spark' id='spark-ratio'></canvas></div>"
        "<div class='chart-box'><div class='ct'><span>平均速度（像素/秒）</span><b id='c-speed'>-</b></div>"
        "<canvas class='spark' id='spark-speed'></canvas></div>"
        "</div></div>"
        "<div class='card' style='padding:14px 16px'>"
        "<h2>录像分析</h2>"
        + recording_card_html +
        "</div>"
        "<div class='card' style='padding:14px 16px'>"
        "<h2>每辆车明细</h2>"
        "<div class='desc'>速度 = 中心点两帧位移 / 时间差；「新目标」表示本帧刚出现、还没有速度；"
        "停留 = 同一跟踪 ID 连续静止的秒数（框中心在容忍半径内抖动不重置，连续多帧超出半径才确认移动；超过长停阈值会标红）</div>"
        "<table class='compact'><thead><tr><th>编号</th><th>类别</th><th>速度（像素/秒）</th><th>位移（像素）</th>"
        "<th>耗时（秒）</th><th>停留（秒）</th><th>停车</th><th>区域</th><th>计入</th><th>中心点</th></tr></thead>"
        "<tbody id='veh-body'><tr><td colspan='10' class='hint'>等待数据…</td></tr></tbody></table>"
        "</div>"
        "<div class='foot' id='foot'>—</div>"
        "</div>"
        "<script>var CAM_ID = " + json.dumps(str(cam_id)) + ";\n" + ANALYZE_JS + "</script>"
        "</body></html>"
    )
    return page


@app.get("/cams")


def _serve(host, port):
    app.run(host=host, port=port)


def start_stream_server(host, port, store=None):
    """在后台线程里起预览 + 设置服务（daemon，不阻塞主程序退出）"""
    global CONFIG_STORE
    CONFIG_STORE = store
    th = threading.Thread(target=_serve, args=(host, port), daemon=True)
    th.start()
    return th
