# -*- coding: utf-8 -*-
"""recording_page.py — 录像分析页面（HTML/CSS/JS）：加载本地视频 → 选片段截取 → 分析本地文件。"""
import html
import json

import recording_analysis


RECORDING_CSS = """
.wide{max-width:1280px;margin:0 auto;padding:18px 20px 60px}
.badge{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11.5px;font-weight:650}
.b-ok{background:rgba(61,220,143,.16);color:#3ddc8f;border:1px solid rgba(61,220,143,.4)}
.b-slow{background:rgba(255,180,84,.16);color:#ffb454;border:1px solid rgba(255,180,84,.4)}
.b-jam{background:rgba(255,93,87,.16);color:#ff5d57;border:1px solid rgba(255,93,87,.4)}
.b-idle{background:rgba(142,160,181,.14);color:#8ea0b5;border:1px solid rgba(142,160,181,.35)}
.mono{font-family:"SF Mono",Consolas,monospace}
.hint{color:var(--muted);font-size:12px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:10px}
.kpi{background:var(--panel2);border:1px solid var(--border);border-radius:10px;padding:10px 12px}
.kpi .k{color:var(--muted);font-size:11.5px;letter-spacing:.4px}
.kpi .v{font-size:20px;font-weight:700;font-family:"SF Mono",Consolas,monospace;line-height:1.25}
.bar-head{display:flex;justify-content:space-between;font-size:12px;color:var(--muted);margin-bottom:4px}
.bar-head b{color:var(--text);font-family:"SF Mono",Consolas,monospace}
.bar{position:relative;height:9px;background:#0c1219;border-radius:5px;overflow:hidden}
.bar i{display:block;height:100%;border-radius:5px;transition:width .25s}
table.compact td,table.compact th{padding:5px 8px;font-size:12px}
tr.stop td{background:rgba(255,93,87,.10)}
tr.outside td{color:#6b7b8d}
tr.longstay td{background:rgba(255,93,87,.20);font-weight:700}
.dwell-long{color:#ff5d57;font-weight:700}
.rec-video{width:100%;max-height:430px;display:block;border-radius:8px;background:#05080c;margin-bottom:10px}
.rec-toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.rec-toolbar .btn{padding:5px 10px;font-size:12px}
.rec-inputs{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;margin-bottom:8px}
.rp-field{font-size:12px;color:var(--muted);display:flex;flex-direction:column;gap:4px}
.rp-field input{padding:6px 8px;border-radius:6px;background:#10161e;color:var(--text);
border:1px solid var(--border);font-size:12.5px;font-family:"SF Mono",Consolas,monospace;width:150px}
.rec-grid{display:grid;grid-template-columns:minmax(300px,1.15fr) minmax(320px,1fr);gap:14px;align-items:start}
.rec-img-wrap{position:relative;display:block;margin-bottom:10px;line-height:0;border:1px solid var(--border);border-radius:8px;background:#05080c}
.rec-img{width:100%;height:auto;display:block;border-radius:7px;background:#05080c;cursor:zoom-in}
.rec-img-wrap::before,.rec-img-wrap::after{content:"";position:absolute;width:14px;height:14px;border:2px solid #4da3ff;pointer-events:none;z-index:2}
.rec-img-wrap::before{left:0;top:0;border-right:none;border-bottom:none;border-top-left-radius:7px}
.rec-img-wrap::after{right:0;bottom:0;border-left:none;border-top:none;border-bottom-right-radius:7px}
.rec-highlight{position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none;border-radius:7px}
.rec-fs{position:fixed;inset:0;z-index:9999;background:rgba(4,8,12,.96);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;padding:14px 18px 12px}
.rec-fs[hidden]{display:none}
.rec-fs-bar{width:100%;max-width:1600px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.rec-fs-title{font-size:13px;color:var(--text);font-family:"SF Mono",Consolas,monospace}
.rec-fs-tools{display:flex;gap:8px;flex-wrap:wrap}
.rec-fs-tools .btn{padding:5px 12px;font-size:12.5px}
.rec-fs-stage{position:relative;display:inline-block;line-height:0;border:1px solid #2f4054;border-radius:6px;background:#05080c;box-shadow:0 0 0 1px rgba(0,0,0,.65),0 12px 40px rgba(0,0,0,.55)}
.rec-fs-stage::before,.rec-fs-stage::after{content:"";position:absolute;width:16px;height:16px;border:2px solid #4da3ff;pointer-events:none;z-index:2}
.rec-fs-stage::before{left:0;top:0;border-right:none;border-bottom:none;border-top-left-radius:6px}
.rec-fs-stage::after{right:0;bottom:0;border-left:none;border-top:none;border-bottom-right-radius:6px}
.rec-fs-stage img{display:block;max-width:94vw;max-height:78vh;width:auto;height:auto;border-radius:5px}
.rec-fs-stage .rec-highlight{border-radius:5px}
#rec-fs-info{max-width:94vw;text-align:center}
.rec-controls{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0}
.rec-controls .btn{padding:5px 10px;font-size:12px}
.veh-row{cursor:pointer}
.veh-row:hover td{background:rgba(77,163,255,.10)}
.veh-row.selected td{background:rgba(255,209,102,.16)}
.veh-id{color:#ffd166;font-weight:650;text-decoration:underline dotted;text-underline-offset:3px}
#rec-slider{width:100%;margin:4px 0 6px}
.try-box{margin-top:14px;border-top:1px dashed var(--border);padding-top:12px}
.try-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(132px,1fr));gap:8px 10px}
.try-grid label{font-size:11.5px;color:var(--muted);display:flex;flex-direction:column;gap:3px}
.try-grid input,.try-grid select{padding:4px 7px;border-radius:6px;background:#10161e;
color:var(--text);border:1px solid var(--border);font-size:12px}
#rec-msg{margin-top:10px}
.rec-warn{border-left:4px solid var(--warn);background:rgba(255,180,84,.08);padding:9px 12px;
border-radius:8px;margin-bottom:12px;font-size:12.5px}
"""


RECORDING_JS = r"""
(function () {
  var CAMERA_ID = window.REC_CAMERA_ID || "";
  var CAMERA_DURATION = Number(window.REC_CAMERA_DURATION || 0);
  var STATUS_LABEL = {
    queued: "排队中", extracting: "截取中", analyzing: "分析中", done: "已完成", error: "失败"
  };
  var CLASS_CN = {
    car: "小车", motorcycle: "摩托", bus: "公交", truck: "卡车",
    bicycle: "自行车", person: "行人", coal_truck: "煤车"
  };
  var sessions = [];
  var activeSession = null;
  var activeFrames = [];
  var activeIndex = 0;
  var activeVehicles = [];
  var activeClassLabels = {};
  var activeClassNames = {};
  var selectedVehicleKey = "";
  var playTimer = null;
  var detailToken = 0;
  var frameDetailToken = 0;
  var defaultsSessionId = "";
  var sessionsSignature = "";

  function byId(id) { return document.getElementById(id); }

  function txt(id, value) {
    var el = byId(id);
    if (el) { el.textContent = value; }
  }

  function roundInt(value) {
    if (value === null || value === undefined) { return 0; }
    var num = value - 0;
    if (num !== num) { return 0; }
    if (num >= 0) { return (num + 0.5) | 0; }
    return -(((-num) + 0.5) | 0);
  }

  function pad2(value) { return value < 10 ? "0" + value : "" + value; }

  function formatTime(sec) {
    if (sec === null || sec === undefined) { return "—"; }
    var num = Number(sec);
    if (num !== num || num < 0) { return "—"; }
    var minutes = Math.floor(num / 60);
    var rest = num - minutes * 60;
    var scaled = Math.round(rest * 10) / 10;
    var restText = scaled < 10 ? "0" + scaled : "" + scaled;
    return pad2(minutes) + ":" + restText;
  }

  function escapeHtml(text) {
    return String(text === null || text === undefined ? "" : text)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function numberOr(text, digits) {
    if (text === null || text === undefined) { return "-"; }
    var num = Number(text);
    if (num !== num) { return "-"; }
    if (digits === 2) { return (roundInt(num * 100) / 100) - 0; }
    if (digits === 1) { return (roundInt(num * 10) / 10) - 0; }
    return roundInt(num);
  }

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

  function showMsg(message, level) {
    var box = byId("rec-msg");
    if (!box) { return; }
    box.innerHTML = message
      ? "<div class='msg " + (level || "ok") + "'>" + escapeHtml(message) + "</div>" : "";
  }

  function statusBadge(status) {
    var cls = "badge b-idle";
    if (status === "done") { cls = "badge b-ok"; }
    else if (status === "error") { cls = "badge b-jam"; }
    else if (status === "extracting" || status === "analyzing") { cls = "badge b-slow"; }
    return "<span class='" + cls + "'>" + escapeHtml(STATUS_LABEL[status] || status || "—") + "</span>";
  }

  /* ---------- 会话列表 ---------- */

  function summaryCell(session) {
    if (session.status === "done") {
      var counts = (session.summary && session.summary.statusCounts) || {};
      return "畅通 " + (counts["畅通"] || 0) + " / 缓行 " + (counts["缓行"] || 0)
        + " / 拥堵 " + (counts["拥堵"] || 0);
    }
    if (session.status === "error") {
      return session.error || (session.progress && session.progress.message) || "失败";
    }
    return (session.progress && session.progress.message) || STATUS_LABEL[session.status] || "—";
  }

  function renderSessions(list) {
    var body = byId("rec-sessions-body");
    if (!body) { return; }
    var signature = JSON.stringify(list.map(function (item) {
      return [item.id, item.status, (item.progress || {}).percent,
        (item.progress || {}).message, (item.summary || {}).frameCount, item.error];
    }));
    if (signature === sessionsSignature) { return; }
    sessionsSignature = signature;
    if (!list.length) {
      body.innerHTML = "<tr><td colspan='6' class='hint'>还没有分析记录；选好开始/结束时间后点「截取并分析」</td></tr>";
      return;
    }
    var rows = "";
    for (var i = 0; i < list.length; i++) {
      var item = list[i];
      var frames = (item.summary && item.summary.frameCount)
        || (item.analysis && item.analysis.processedFrames) || 0;
      var rangeText = formatTime(item.startSec) + " ~ " + formatTime(item.endSec)
        + "（" + roundInt(item.durationSec) + " 秒）";
      var created = new Date(item.createdAt || 0);
      var createdText = pad2(created.getHours()) + ":" + pad2(created.getMinutes())
        + ":" + pad2(created.getSeconds());
      var running = item.status === "queued" || item.status === "extracting"
        || item.status === "analyzing";
      rows += "<tr data-id='" + escapeHtml(item.id) + "'>"
        + "<td class='mono'>" + createdText + "</td>"
        + "<td class='mono'>" + escapeHtml(rangeText) + "</td>"
        + "<td>" + statusBadge(item.status) + "</td>"
        + "<td class='mono'>" + frames + "</td>"
        + "<td>" + escapeHtml(summaryCell(item)) + "</td>"
        + "<td style='white-space:nowrap'>"
        + "<button class='btn' data-action='open' type='button'>查看</button> "
        + (running ? "" : "<button class='btn' data-action='delete' type='button'>删除</button>")
        + "</td></tr>";
    }
    body.innerHTML = rows;
  }

  function refreshSessions() {
    if (!CAMERA_ID) { return; }
    fetch("/api/recording/sessions?t=" + Date.now())
      .then(function (response) { return response.json(); })
      .then(function (data) {
        if (!data || !data.ok) { return; }
        var mine = [];
        var all = data.sessions || [];
        for (var i = 0; i < all.length; i++) {
          if (String(all[i].cameraId) === String(CAMERA_ID)) { mine.push(all[i]); }
        }
        sessions = mine;
        renderSessions(mine);
      })
      .catch(function () {});
  }

  function bindSessionsTable() {
    var body = byId("rec-sessions-body");
    if (!body) { return; }
    body.addEventListener("click", function (event) {
      var button = event.target;
      if (!button || !button.getAttribute) { return; }
      var action = button.getAttribute("data-action");
      if (!action) { return; }
      var row = button.parentNode;
      while (row && row.tagName !== "TR") { row = row.parentNode; }
      if (!row) { return; }
      var id = row.getAttribute("data-id");
      if (!id) { return; }
      if (action === "open") { loadSession(id, false); }
      else if (action === "delete") { deleteSession(id); }
    });
  }

  function deleteSession(id) {
    if (!window.confirm("删除这个本地片段和全部分析结果？")) { return; }
    fetch("/api/recording/session/" + encodeURIComponent(id) + "/delete", { method: "POST" })
      .then(function (response) { return response.json(); })
      .then(function (data) {
        if (!data || !data.ok) {
          showMsg((data && data.error) || "删除失败", "err");
          return;
        }
        if (activeSession && activeSession.id === id) {
          activeSession = null;
          activeFrames = [];
          stopPlay();
          var box = byId("rec-result");
          if (box) { box.style.display = "none"; }
        }
        sessionsSignature = "";
        refreshSessions();
      })
      .catch(function () {});
  }

  /* ---------- 会话详情与逐帧回看 ---------- */

  function summariseSession(session) {
    var summary = session.summary || {};
    var counts = summary.statusCounts || {};
    var speedText = (summary.speedMin === null || summary.speedMin === undefined)
      ? "速度 —"
      : ("速度 " + roundInt(summary.speedMin) + "~" + roundInt(summary.speedMax)
         + "（平均 " + roundInt(summary.speedAvg) + "）像素/秒");
    var cntMin = summary.cntMin === null || summary.cntMin === undefined ? "—" : summary.cntMin;
    var cntMax = summary.cntMax === null || summary.cntMax === undefined ? "—" : summary.cntMax;
    var cntAvg = summary.cntAvg === null || summary.cntAvg === undefined ? "—" : summary.cntAvg;
    var ratioAvg = summary.ratioAvg === null || summary.ratioAvg === undefined
      ? 0 : roundInt(summary.ratioAvg * 100);
    var dwellText = (summary.maxDwellSec === null || summary.maxDwellSec === undefined)
      ? "" : (" · 最久停留 " + numberOr(summary.maxDwellSec, 1) + " 秒"
        + ((summary.longStayFrames || 0) > 0
          ? "（长停出现 " + summary.longStayFrames + " 帧）" : ""));
    return formatTime(session.startSec) + " ~ " + formatTime(session.endSec)
      + " · 共 " + (summary.frameCount || 0) + " 帧 / " + roundInt(summary.durationSec || 0) + " 秒"
      + " · 畅通 " + (counts["畅通"] || 0) + " / 缓行 " + (counts["缓行"] || 0)
      + " / 拥堵 " + (counts["拥堵"] || 0)
      + " · 车辆 " + cntMin + "~" + cntMax + "（平均 " + cntAvg + "）"
      + " · 停车占比 " + roundInt((summary.ratioMin || 0) * 100) + "%~"
      + roundInt((summary.ratioMax || 0) * 100) + "%（平均 " + ratioAvg + "%）"
      + " · " + speedText + dwellText + " · 原始≠平滑 " + (summary.rawDiff || 0) + " 帧";
  }

  function renderSessionHeader(session) {
    var box = byId("rec-result");
    if (box) { box.style.display = ""; }
    txt("rec-session-title", "片段 · " + session.sourceName + " · "
      + formatTime(session.startSec) + " ~ " + formatTime(session.endSec)
      + "（" + roundInt(session.durationSec) + " 秒）");
    var clipText = session.clipPath || "（截取中…）";
    var interval = (session.analysis && session.analysis.frameInterval) || 0.5;
    txt("rec-session-meta", "本地文件：" + clipText + " · 采样间隔 " + interval
      + " 秒 · 状态：" + (STATUS_LABEL[session.status] || session.status || "—"));
    var progressWrap = byId("rec-progress-wrap");
    var progress = session.progress || {};
    if (session.status === "done" || session.status === "error") {
      if (progressWrap) { progressWrap.style.display = "none"; }
    } else {
      if (progressWrap) { progressWrap.style.display = ""; }
      txt("rec-progress-text", progress.message || "处理中…");
      txt("rec-progress-pct", roundInt(progress.percent || 0) + "%");
      var bar = byId("rec-progress-bar");
      if (bar) {
        bar.style.width = Math.max(0, Math.min(100, Number(progress.percent || 0))) + "%";
      }
    }
    if (session.status === "done" && session.summary) {
      txt("rec-summary", summariseSession(session));
    } else if (session.status === "error") {
      txt("rec-summary", "分析失败：" + (session.error || progress.message || "未知错误"));
    } else {
      txt("rec-summary", progress.message || "正在处理…");
    }
  }

  function loadSession(id, silent) {
    var token = ++detailToken;
    fetch("/api/recording/session/" + encodeURIComponent(id) + "?t=" + Date.now())
      .then(function (response) { return response.json(); })
      .then(function (data) {
        if (token !== detailToken) { return; }
        if (!data || !data.ok) {
          if (!silent) { showMsg((data && data.error) || "读取会话失败", "err"); }
          return;
        }
        var sameSession = activeSession && activeSession.id === data.id;
        var oldCount = activeFrames.length;
        if (!sameSession) {
          selectedVehicleKey = "";
          activeVehicles = [];
          closeFullscreen();
          renderHighlight();
        }
        activeSession = data;
        var frames = data.frames || [];
        activeFrames = frames;
        renderSessionHeader(data);
        if (data.id !== defaultsSessionId) {
          defaultsSessionId = data.id;
          applyTryDefaults(data.thresholds || {});
        }
        if (!frames.length) {
          txt("rec-caption", data.status === "error"
            ? ("失败：" + (data.error || "")) : "等待第一帧分析结果…");
          return;
        }
        var slider = byId("rec-slider");
        if (slider) { slider.max = frames.length - 1; }
        if (!sameSession) {
          activeIndex = 0;
          stopPlay();
        } else if (frames.length > oldCount && activeIndex === oldCount - 1) {
          activeIndex = frames.length - 1;
        }
        if (activeIndex > frames.length - 1) { activeIndex = frames.length - 1; }
        if (!silent || frames.length !== oldCount || !sameSession) {
          showFrame(activeIndex);
        }
      })
      .catch(function () {});
  }

  function showFrame(index) {
    if (!activeSession || !activeFrames.length) { return; }
    if (index < 0) { index = 0; }
    if (index > activeFrames.length - 1) { index = activeFrames.length - 1; }
    activeIndex = index;
    var frame = activeFrames[index];
    var slider = byId("rec-slider");
    if (slider) { slider.value = index; }
    var frameUrl = "/api/recording/session/" + encodeURIComponent(activeSession.id)
      + "/frame/" + frame.seq + "/image?raw=1&t=" + Date.now();
    var image = byId("rec-img");
    if (image) { image.src = frameUrl; }
    var fs = byId("rec-fs");
    if (fs && !fs.hidden) {
      var fsImage = byId("rec-fs-img");
      if (fsImage) { fsImage.src = frameUrl; }
    }
    txt("rec-caption", "第 " + (index + 1) + " / " + activeFrames.length + " 帧 · 片段内 "
      + formatTime(frame.t) + " · 原视频 " + formatTime(frame.srcT) + " · 实际："
      + (frame.status || "-") + "（原始 " + (frame.rawStatus || "-") + "）");
    txt("rec-fs-title", "第 " + (index + 1) + " / " + activeFrames.length + " 帧 · 片段内 "
      + formatTime(frame.t) + " · 原视频 " + formatTime(frame.srcT) + " · " + (frame.status || "-"));
    txt("rec-cnt", frame.cnt === undefined || frame.cnt === null ? "—" : frame.cnt);
    txt("rec-stopped", frame.stopped === undefined || frame.stopped === null ? "—" : frame.stopped);
    txt("rec-ratio", roundInt((frame.ratio || 0) * 100) + "%");
    txt("rec-speed", frame.avgSpeed === null || frame.avgSpeed === undefined
      ? "—" : roundInt(frame.avgSpeed) + "像素/秒");
    var dwellNote = (frame.maxDwellSec === null || frame.maxDwellSec === undefined)
      ? "" : (" · 最久停留 " + numberOr(frame.maxDwellSec, 1) + " 秒"
        + ((frame.longStayCount || 0) > 0 ? "（长停 " + frame.longStayCount + " 辆）" : ""));
    txt("rec-state", "本帧：车辆 " + (frame.cnt || 0) + " 辆 · 停着 " + (frame.stopped || 0)
      + " 辆 · 停车占比 " + roundInt((frame.ratio || 0) * 100) + "%" + dwellNote);
    loadFrameDetail(activeSession.id, frame.seq);
    runTry();
  }

  function loadFrameDetail(sessionId, seq) {
    var token = ++frameDetailToken;
    fetch("/api/recording/session/" + encodeURIComponent(sessionId)
      + "/frame/" + seq + "?t=" + Date.now())
      .then(function (response) { return response.json(); })
      .then(function (data) {
        if (token !== frameDetailToken) { return; }
        renderFrameDetail(data);
      })
      .catch(function () {});
  }

  function vehicleKey(vehicle, index) {
    return (vehicle && vehicle.id >= 0) ? ("id:" + vehicle.id) : ("idx:" + index);
  }

  function renderFrameDetail(data) {
    var body = byId("rec-veh");
    if (!body) { return; }
    if (!data || !data.ok) {
      activeVehicles = [];
      selectedVehicleKey = "";
      body.innerHTML = "<tr><td colspan='8' class='hint'>读取这一帧明细失败</td></tr>";
      renderHighlight();
      return;
    }
    var vehicles = data.vehicles || [];
    activeVehicles = vehicles;
    if (!vehicles.length) {
      selectedVehicleKey = "";
      body.innerHTML = "<tr><td colspan='8' class='hint'>这一帧没有检出车辆</td></tr>";
      renderHighlight();
      return;
    }
    var meta = data.meta || {};
    var classNames = meta.classNames || {};
    var classLabels = meta.classLabels || {};
    var thresholds = meta.thresholds || {};
    var staySeconds = thresholds.staySeconds || 0;
    activeClassNames = classNames;
    activeClassLabels = classLabels;
    var selectedStillExists = false;
    var out = "";
    for (var i = 0; i < vehicles.length; i++) {
      var v = vehicles[i];
      var key = vehicleKey(v, i);
      var isSelected = key === selectedVehicleKey;
      if (isSelected) { selectedStillExists = true; }
      var stopText = v.stopped === null || v.stopped === undefined
        ? "—" : (v.stopped ? "是" : "否");
      var dwellKnown = v.dwellSec !== null && v.dwellSec !== undefined;
      var isLongStay = staySeconds > 0 && v.counted && dwellKnown && v.dwellSec >= staySeconds;
      var dwellText = dwellKnown ? numberOr(v.dwellSec, 1) : "—";
      var rowClass = (v.counted ? (v.stopped ? "stop" : "") : "outside");
      if (isLongStay) { rowClass = (rowClass ? rowClass + " " : "") + "longstay"; }
      if (isSelected) { rowClass = (rowClass ? rowClass + " " : "") + "selected"; }
      var box = v.box || [0, 0, 0, 0];
      var centerText = "(" + numberOr(v.cx, 0) + ", " + numberOr(v.cy, 0) + ")";
      out += "<tr class='veh-row " + rowClass + "' data-key='" + escapeHtml(key) + "'>"
        + "<td class='mono'><span class='veh-id'>" + (v.id >= 0 ? "#" + v.id : "无") + "</span></td>"
        + "<td>" + classNameCn(classLabels, classNames, v.cls) + "</td>"
        + "<td class='mono' title='检测框 [" + box.join(", ") + "]'>" + centerText + "</td>"
        + "<td class='mono'>" + numberOr(v.speed, 1) + "</td>"
        + "<td class='mono'>" + numberOr(v.disp, 1) + "</td>"
        + "<td class='mono" + (isLongStay ? " dwell-long" : "") + "'>" + dwellText + "</td>"
        + "<td>" + stopText + "</td>"
        + "<td>" + (v.counted ? "计入" : "—") + "</td>"
        + "</tr>";
    }
    if (!selectedStillExists) { selectedVehicleKey = ""; }
    body.innerHTML = out;
    renderHighlight();
  }

  function svgFrameSize(svg, img) {
    var width = img && img.naturalWidth ? img.naturalWidth : 0;
    var height = img && img.naturalHeight ? img.naturalHeight : 0;
    if (!width || !height) {
      var video = (activeSession && activeSession.video) || {};
      width = Number(video.width) || 0;
      height = Number(video.height) || 0;
    }
    if (!width || !height) {
      svg.setAttribute("viewBox", "0 0 100 100");
      return { width: 100, height: 100 };
    }
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    return { width: width, height: height };
  }

  function clampNumber(value, minValue, maxValue) {
    var num = Number(value);
    if (num !== num) { return minValue; }
    if (maxValue < minValue) { return minValue; }
    return Math.max(minValue, Math.min(maxValue, num));
  }

  function findSelectedVehicle() {
    for (var i = 0; i < activeVehicles.length; i++) {
      if (vehicleKey(activeVehicles[i], i) === selectedVehicleKey) { return activeVehicles[i]; }
    }
    return null;
  }

  function buildVehicleSvg(vehicle, isSelected, frameWidth, frameHeight) {
    var box = vehicle.box || [0, 0, 0, 0];
    var x1 = clampNumber(box[0], 0, frameWidth);
    var y1 = clampNumber(box[1], 0, frameHeight);
    var x2 = clampNumber(box[2], 0, frameWidth);
    var y2 = clampNumber(box[3], 0, frameHeight);
    if (x2 < x1) { var swapX = x1; x1 = x2; x2 = swapX; }
    if (y2 < y1) { var swapY = y1; y1 = y2; y2 = swapY; }
    var boxW = Math.max(1, x2 - x1);
    var boxH = Math.max(1, y2 - y1);
    var cx = Number(vehicle.cx);
    var cy = Number(vehicle.cy);
    if (cx !== cx) { cx = (x1 + x2) / 2; }
    if (cy !== cy) { cy = (y1 + y2) / 2; }
    var idText = vehicle.id >= 0 ? ("#" + vehicle.id) : "无编号";
    var clsLabel = classNameCn(activeClassLabels, activeClassNames, vehicle.cls);
    var boxColor = "#9aa6b2";
    if (vehicle.counted) { boxColor = vehicle.stopped ? "#ff5d57" : "#3ddc8f"; }
    var strokeColor = isSelected ? "#ffd166" : boxColor;
    var strokeWidth = isSelected ? Math.max(3, frameWidth / 220) : Math.max(1.5, frameWidth / 520);
    var fontSize = isSelected
      ? Math.max(14, Math.round(frameWidth / 32))
      : Math.max(11, Math.round(frameWidth / 46));
    var dwellSuffix = "";
    if (vehicle.stopped && vehicle.dwellSec !== null && vehicle.dwellSec !== undefined) {
      dwellSuffix = " 停" + numberOr(vehicle.dwellSec, 0) + "秒";
    }
    var tagText = isSelected
      ? (idText + " " + clsLabel + "  中心(" + roundInt(cx) + "," + roundInt(cy) + ")" + dwellSuffix)
      : (idText + dwellSuffix);
    var pad = Math.max(2, Math.round(fontSize * 0.35));
    var tagWidth = Math.min(frameWidth - 4, tagText.length * fontSize * 0.72 + pad * 2);
    var tagHeight = fontSize * 1.55;
    var tagX = clampNumber(x1, 2, Math.max(2, frameWidth - tagWidth - 2));
    var tagY = y1 - tagHeight - 3;
    if (tagY < 2) { tagY = y1 + 3; }
    tagY = clampNumber(tagY, 2, Math.max(2, frameHeight - tagHeight - 2));
    var parts = "";
    if (isSelected) {
      parts += "<rect x='" + x1 + "' y='" + y1 + "' width='" + boxW + "' height='" + boxH + "'"
        + " fill='rgba(255,209,102,0.14)' stroke='" + strokeColor + "' stroke-width='" + strokeWidth + "'"
        + " vector-effect='non-scaling-stroke'/>";
      var crossSize = Math.max(8, Math.min(22, Math.min(boxW, boxH) * 0.35));
      var crossStroke = Math.max(1.5, strokeWidth * 0.6);
      parts += "<line x1='" + (cx - crossSize) + "' y1='" + cy + "' x2='" + (cx + crossSize) + "' y2='" + cy + "'"
        + " stroke='" + strokeColor + "' stroke-width='" + crossStroke + "' vector-effect='non-scaling-stroke'/>"
        + "<line x1='" + cx + "' y1='" + (cy - crossSize) + "' x2='" + cx + "' y2='" + (cy + crossSize) + "'"
        + " stroke='" + strokeColor + "' stroke-width='" + crossStroke + "' vector-effect='non-scaling-stroke'/>";
    } else {
      parts += "<rect x='" + x1 + "' y='" + y1 + "' width='" + boxW + "' height='" + boxH + "'"
        + " fill='none' stroke='" + strokeColor + "' stroke-width='" + strokeWidth + "'"
        + " stroke-dasharray='" + Math.max(4, strokeWidth * 2) + "' vector-effect='non-scaling-stroke' opacity='0.95'/>";
    }
    parts += "<rect x='" + tagX + "' y='" + tagY + "' width='" + tagWidth + "' height='" + tagHeight + "'"
      + " rx='4' fill='rgba(16,20,26,0.88)'/>"
      + "<text x='" + (tagX + pad) + "' y='" + (tagY + tagHeight * 0.72) + "'"
      + " fill='" + (isSelected ? "#ffd166" : boxColor) + "' font-size='" + fontSize + "'"
      + " font-family='Consolas, Microsoft YaHei, sans-serif'>" + escapeHtml(tagText) + "</text>";
    return parts;
  }

  function drawHighlightOn(svg, img, info) {
    if (!svg) { return; }
    var size = svgFrameSize(svg, img);
    var frameWidth = size.width;
    var frameHeight = size.height;
    var selected = findSelectedVehicle();
    var parts = [];
    for (var i = 0; i < activeVehicles.length; i++) {
      var v = activeVehicles[i];
      if (selected && vehicleKey(v, i) === selectedVehicleKey) { continue; }
      parts.push(buildVehicleSvg(v, false, frameWidth, frameHeight));
    }
    if (selected) {
      parts.push(buildVehicleSvg(selected, true, frameWidth, frameHeight));
    }
    svg.innerHTML = parts.join("");
    if (!info) { return; }
    if (!selected) {
      info.textContent = activeVehicles.length
        ? ("画面上已框出本帧全部 " + activeVehicles.length + " 辆车（绿=在动，红=停着，灰=区域外）；点右侧编号可高亮并显示坐标，点画面或「全屏」可放大看四角。")
        : "点击右侧表格里的编号（或整行），会在画面上高亮这辆车的位置、检测框和中心坐标；再点一次取消。";
      return;
    }
    var box = selected.box || [0, 0, 0, 0];
    var cx = Number(selected.cx);
    var cy = Number(selected.cy);
    if (cx !== cx) { cx = (Number(box[0]) + Number(box[2])) / 2; }
    if (cy !== cy) { cy = (Number(box[1]) + Number(box[3])) / 2; }
    var idText = selected.id >= 0 ? ("#" + selected.id) : "无编号";
    var clsLabel = classNameCn(activeClassLabels, activeClassNames, selected.cls);
    var dwellText = (selected.dwellSec === null || selected.dwellSec === undefined)
      ? "" : (" · 停留 " + numberOr(selected.dwellSec, 1) + " 秒");
    info.textContent = "已高亮 " + idText + " " + clsLabel
      + " · 中心 (" + roundInt(cx) + ", " + roundInt(cy) + ")"
      + " · 检测框 [" + roundInt(box[0]) + ", " + roundInt(box[1]) + ", " + roundInt(box[2]) + ", " + roundInt(box[3]) + "]"
      + dwellText
      + "（画面 " + frameWidth + "×" + frameHeight + " 像素）· 再点一次取消";
  }

  function renderHighlight() {
    drawHighlightOn(byId("rec-highlight"), byId("rec-img"), byId("rec-highlight-info"));
    drawHighlightOn(byId("rec-fs-highlight"), byId("rec-fs-img"), byId("rec-fs-info"));
  }

  function openFullscreen() {
    var fs = byId("rec-fs");
    var mainImage = byId("rec-img");
    if (!fs || !mainImage) { return; }
    var src = mainImage.getAttribute("src");
    if (!src) { return; }
    var fsImage = byId("rec-fs-img");
    if (fsImage) { fsImage.src = src; }
    fs.hidden = false;
    document.body.style.overflow = "hidden";
    renderHighlight();
  }

  function closeFullscreen() {
    var fs = byId("rec-fs");
    if (!fs) { return; }
    fs.hidden = true;
    document.body.style.overflow = "";
  }

  function bindVehicleTable() {
    var body = byId("rec-veh");
    if (!body) { return; }
    body.addEventListener("click", function (event) {
      var row = event.target;
      while (row && row !== body && (!row.getAttribute || !row.getAttribute("data-key"))) {
        row = row.parentNode;
      }
      if (!row || row === body || !row.getAttribute) { return; }
      var key = row.getAttribute("data-key") || "";
      if (!key) { return; }
      selectedVehicleKey = (selectedVehicleKey === key) ? "" : key;
      var rows = body.querySelectorAll("tr[data-key]");
      for (var i = 0; i < rows.length; i++) {
        var isSelected = rows[i].getAttribute("data-key") === selectedVehicleKey;
        if (isSelected) { rows[i].classList.add("selected"); }
        else { rows[i].classList.remove("selected"); }
      }
      renderHighlight();
    });
  }

  /* ---------- 阈值试算（纯前端模拟，不写配置） ---------- */

  function tryValue(id, fallback) {
    var el = byId(id);
    if (!el || el.value === "" || el.value === null || el.value === undefined) {
      return fallback;
    }
    var num = Number(el.value);
    return num === num ? num : fallback;
  }

  function tryParams() {
    var modeEl = byId("try-mode");
    var smoothN = roundInt(tryValue("try-smoothN", 5));
    return {
      mode: modeEl ? modeEl.value : "countAndRatio",
      jamCount: tryValue("try-jamCount", 6),
      slowCount: tryValue("try-slowCount", 4),
      stopCount: tryValue("try-stopCount", 5),
      stopSpeed: tryValue("try-stopSpeed", 16),
      stopRatio: tryValue("try-stopRatio", 0.4),
      jamSpeed: tryValue("try-jamSpeed", 8),
      slowSpeed: tryValue("try-slowSpeed", 15),
      smoothN: smoothN < 1 ? 1 : smoothN
    };
  }

  function deriveMetrics(p, frame) {
    var cnt = frame.cnt || 0;
    var speeds = frame.speeds;
    if (!speeds) {
      return {
        cnt: cnt,
        stopped: frame.stopped || 0,
        ratio: frame.ratio || 0,
        avg: frame.avgSpeed
      };
    }
    var stopped = 0;
    var sum = 0;
    for (var i = 0; i < speeds.length; i++) {
      if (speeds[i] < p.stopSpeed) { stopped += 1; }
      sum += speeds[i];
    }
    return {
      cnt: cnt,
      stopped: stopped,
      ratio: cnt > 0 ? stopped / cnt : 0,
      avg: speeds.length ? sum / speeds.length : null
    };
  }

  function decideWith(p, frame) {
    var metrics = deriveMetrics(p, frame);
    var cnt = metrics.cnt;
    if (p.mode === "count") {
      if (cnt >= p.jamCount) { return "拥堵"; }
      if (cnt >= p.slowCount) { return "缓行"; }
      return "畅通";
    }
    if (p.mode === "stoppedCount") {
      if (metrics.stopped >= p.stopCount) { return "拥堵"; }
      if (cnt >= p.slowCount) { return "缓行"; }
      return "畅通";
    }
    if (p.mode === "stopRatio") {
      if (cnt > 0 && metrics.ratio >= p.stopRatio) { return "拥堵"; }
      if (cnt >= p.slowCount) { return "缓行"; }
      return "畅通";
    }
    if (p.mode === "avgSpeed") {
      if (cnt <= 0 || metrics.avg === null || metrics.avg === undefined) { return "畅通"; }
      if (metrics.avg <= p.jamSpeed) { return "拥堵"; }
      if (metrics.avg < p.slowSpeed) { return "缓行"; }
      return "畅通";
    }
    if (cnt >= p.jamCount && metrics.ratio >= p.stopRatio) { return "拥堵"; }
    if (cnt >= p.slowCount) { return "缓行"; }
    return "畅通";
  }

  function severityOf(status) {
    if (status === "拥堵") { return 2; }
    if (status === "缓行") { return 1; }
    return 0;
  }

  function smoothedResult(p, frames, index, rawList) {
    var start = index - p.smoothN + 1;
    if (start < 0) { start = 0; }
    var votes = { "畅通": 0, "缓行": 0, "拥堵": 0 };
    for (var i = start; i <= index; i++) {
      var raw = rawList ? rawList[i] : decideWith(p, frames[i]);
      votes[raw] += 1;
    }
    var order = ["畅通", "缓行", "拥堵"];
    var best = "畅通";
    var bestCount = -1;
    for (var j = 0; j < order.length; j++) {
      var candidate = order[j];
      if (votes[candidate] > bestCount
          || (votes[candidate] === bestCount && severityOf(candidate) > severityOf(best))) {
        best = candidate;
        bestCount = votes[candidate];
      }
    }
    return { best: best, votes: votes };
  }

  function runTry() {
    if (!activeSession || !activeFrames.length) { return; }
    var p = tryParams();
    var index = activeIndex;
    if (index < 0 || index >= activeFrames.length) { index = 0; }
    var frame = activeFrames[index];
    var rawStatus = decideWith(p, frame);
    var smoothed = smoothedResult(p, activeFrames, index, null);
    var metrics = deriveMetrics(p, frame);
    var actual = frame.status || "-";
    var note = smoothed.best === actual ? "与当前实际一致"
      : ("当前实际是 " + actual + "，保存到配置后才会变");
    var speedText = metrics.avg === null || metrics.avg === undefined
      ? "—" : roundInt(metrics.avg) + "像素/秒";
    txt("try-result", "按这组参数：本帧 车辆 " + metrics.cnt + " · 停着 " + metrics.stopped
      + " · 停车占比 " + roundInt(metrics.ratio * 100) + "% · 平均速度 " + speedText
      + " → 原始判定 " + rawStatus + " → 平滑后 " + smoothed.best + "（" + note + "）");

    var rawList = [];
    var counts = { "畅通": 0, "缓行": 0, "拥堵": 0 };
    var diff = 0;
    for (var i = 0; i < activeFrames.length; i++) {
      rawList.push(decideWith(p, activeFrames[i]));
    }
    for (var k = 0; k < activeFrames.length; k++) {
      var result = smoothedResult(p, activeFrames, k, rawList);
      counts[result.best] += 1;
      if (result.best !== activeFrames[k].status) { diff += 1; }
    }
    txt("try-session", "整段试算（" + activeFrames.length + " 帧）：畅通 " + counts["畅通"]
      + " / 缓行 " + counts["缓行"] + " / 拥堵 " + counts["拥堵"]
      + " · 与实际不同 " + diff + " 帧（仅模拟，不改配置）");
  }

  function applyTryDefaults(thresholds) {
    var mapping = {
      "try-mode": thresholds.mode || "countAndRatio",
      "try-jamCount": thresholds.jamCount,
      "try-slowCount": thresholds.slowCount,
      "try-stopCount": thresholds.stopCount,
      "try-stopSpeed": thresholds.stopSpeed,
      "try-stopRatio": thresholds.stopRatio,
      "try-jamSpeed": thresholds.jamSpeed,
      "try-slowSpeed": thresholds.slowSpeed,
      "try-smoothN": thresholds.smoothN
    };
    for (var id in mapping) {
      if (!mapping.hasOwnProperty(id)) { continue; }
      var el = byId(id);
      if (el) { el.value = mapping[id]; }
    }
    runTry();
  }

  /* ---------- 播放控制 ---------- */

  function stopPlay() {
    if (playTimer) {
      clearInterval(playTimer);
      playTimer = null;
    }
    txt("rec-play", "播放");
  }

  function playbackDelayMs() {
    var interval = activeSession && activeSession.analysis
      ? Number(activeSession.analysis.frameInterval) : 0.5;
    if (!(interval > 0)) { interval = 0.5; }
    return interval * 1000;
  }

  function startPlay() {
    stopPlay();
    // 每帧代表 frameInterval 秒的视频画面，按同样间隔播放才是正常速度
    playTimer = setInterval(function () {
      if (!activeFrames.length) { stopPlay(); return; }
      var next = activeIndex + 1;
      if (next >= activeFrames.length) { next = 0; }
      showFrame(next);
    }, playbackDelayMs());
    txt("rec-play", "暂停");
  }

  function bindButton(id, handler) {
    var el = byId(id);
    if (el) { el.addEventListener("click", handler); }
  }

  /* ---------- 截取表单 ---------- */

  function updateRangeHint() {
    var startEl = byId("rec-start");
    var endEl = byId("rec-end");
    var segmentEl = byId("rec-segment");
    var start = Number((startEl || {}).value || 0);
    var end = Number((endEl || {}).value || 0);
    var segment = Number((segmentEl || {}).value || 0);
    var text = "已选 " + formatTime(start) + " ~ " + formatTime(end)
      + "（" + roundInt(Math.max(0, end - start)) + " 秒）";
    if (segment > 0) { text += " · 每 " + segment + " 秒拆一段"; }
    if (CAMERA_DURATION > 0) { text += " · 视频总长 " + formatTime(CAMERA_DURATION); }
    if (end - start > 120 && !segment) { text += " · 较长，建议设置分段长度"; }
    txt("rec-range-hint", text);
  }

  function createRecording() {
    if (!CAMERA_ID) { return; }
    var start = Number((byId("rec-start") || {}).value);
    var end = Number((byId("rec-end") || {}).value);
    var segment = Number((byId("rec-segment") || {}).value || 0);
    if (start !== start || end !== end || start < 0 || end <= start) {
      showMsg("请检查开始/结束时间：结束必须大于开始", "err");
      return;
    }
    if (CAMERA_DURATION > 0 && end > CAMERA_DURATION + 0.05) {
      showMsg("结束时间不能超过视频时长 " + CAMERA_DURATION + " 秒", "err");
      return;
    }
    if (end - start > 120 && !segment && !window.confirm(
        "将截取 " + roundInt(end - start) + " 秒视频并逐帧分析，可能耗时较长；建议先填分段长度。确定继续？")) {
      return;
    }
    var button = byId("rec-create");
    if (button) { button.disabled = true; }
    showMsg("正在创建片段任务…", "ok");
    fetch("/api/recording/create", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cameraId: CAMERA_ID, startSec: start, endSec: end, segmentSec: segment
      })
    }).then(function (response) { return response.json(); })
      .then(function (data) {
        if (button) { button.disabled = false; }
        if (!data || !data.ok) {
          showMsg((data && data.error) || "创建失败", "err");
          return;
        }
        var created = data.sessions || [];
        showMsg("已创建 " + created.length + " 个本地片段，正在截取并分析…", "ok");
        sessionsSignature = "";
        refreshSessions();
        if (created.length) { loadSession(created[0].id, false); }
      })
      .catch(function (error) {
        if (button) { button.disabled = false; }
        showMsg("请求失败：" + error, "err");
      });
  }

  function bindVideoAndForm() {
    var video = byId("rec-video");
    if (video) {
      video.addEventListener("timeupdate", function () {
        txt("rec-current-time", "当前 " + formatTime(video.currentTime));
      });
      video.addEventListener("loadedmetadata", function () {
        var endInput = byId("rec-end");
        if (endInput && Number(endInput.value) === 0
            && isFinite(video.duration) && video.duration > 0) {
          endInput.value = (Math.round(video.duration * 10) / 10).toFixed(1);
          updateRangeHint();
        }
      });
    }
    var frameImage = byId("rec-img");
    if (frameImage) {
      frameImage.addEventListener("load", renderHighlight);
      frameImage.addEventListener("click", openFullscreen);
    }
    var fsImage = byId("rec-fs-img");
    if (fsImage) {
      fsImage.addEventListener("load", renderHighlight);
    }
    bindButton("rec-fullscreen", openFullscreen);
    bindButton("rec-fs-close", closeFullscreen);
    bindButton("rec-fs-prev", function () { stopPlay(); showFrame(activeIndex - 1); });
    bindButton("rec-fs-next", function () { stopPlay(); showFrame(activeIndex + 1); });
    var fsBox = byId("rec-fs");
    if (fsBox) {
      fsBox.addEventListener("click", function (event) {
        if (event.target === fsBox) { closeFullscreen(); }
      });
    }
    document.addEventListener("keydown", function (event) {
      var box = byId("rec-fs");
      if (!box || box.hidden) { return; }
      if (event.key === "Escape") { closeFullscreen(); }
      else if (event.key === "ArrowLeft") { stopPlay(); showFrame(activeIndex - 1); }
      else if (event.key === "ArrowRight") { stopPlay(); showFrame(activeIndex + 1); }
    });
    bindButton("rec-use-start", function () {
      var startInput = byId("rec-start");
      if (startInput && video) {
        startInput.value = (Math.round(video.currentTime * 10) / 10).toFixed(1);
        updateRangeHint();
      }
    });
    bindButton("rec-use-end", function () {
      var endInput = byId("rec-end");
      if (endInput && video) {
        endInput.value = (Math.round(video.currentTime * 10) / 10).toFixed(1);
        updateRangeHint();
      }
    });
    bindButton("rec-full", function () {
      var startInput = byId("rec-start");
      var endInput = byId("rec-end");
      if (startInput) { startInput.value = "0"; }
      if (endInput) {
        endInput.value = (Math.round(CAMERA_DURATION * 10) / 10).toFixed(1);
      }
      updateRangeHint();
    });
    var inputIds = ["rec-start", "rec-end", "rec-segment"];
    for (var i = 0; i < inputIds.length; i++) {
      var input = byId(inputIds[i]);
      if (input) { input.addEventListener("input", updateRangeHint); }
    }
    bindButton("rec-create", createRecording);
    bindButton("rec-refresh", function () {
      sessionsSignature = "";
      refreshSessions();
    });
    var slider = byId("rec-slider");
    if (slider) {
      slider.addEventListener("input", function () {
        stopPlay();
        showFrame(Number(this.value));
      });
    }
    bindButton("rec-first", function () { stopPlay(); showFrame(0); });
    bindButton("rec-prev", function () { stopPlay(); showFrame(activeIndex - 1); });
    bindButton("rec-next", function () { stopPlay(); showFrame(activeIndex + 1); });
    bindButton("rec-last", function () { stopPlay(); showFrame(activeFrames.length - 1); });
    bindButton("rec-play", function () {
      if (playTimer) { stopPlay(); } else { startPlay(); }
    });
    var tryGrid = document.querySelector(".try-grid");
    if (tryGrid) {
      tryGrid.addEventListener("input", runTry);
      tryGrid.addEventListener("change", runTry);
    }
  }

  bindSessionsTable();
  bindVideoAndForm();
  bindVehicleTable();
  updateRangeHint();
  if (CAMERA_ID) {
    refreshSessions();
    setInterval(function () {
      refreshSessions();
      if (activeSession) {
        var status = activeSession.status;
        if (status === "queued" || status === "extracting" || status === "analyzing") {
          loadSession(activeSession.id, true);
        }
      }
    }, 1200);
  }
})();
"""


def render_recording_page(store, camera_id=""):
    from stream_server import PAGE_CSS

    entries = recording_analysis.local_video_cameras(store)
    eligible = []
    missing = []
    for entry in entries:
        probe = entry.get("probe") or {}
        if entry.get("exists") and probe.get("ok"):
            eligible.append(entry)
        else:
            missing.append(entry)

    selected = None
    for entry in eligible:
        if str(entry["id"]) == str(camera_id):
            selected = entry
            break
    if selected is None and eligible:
        selected = eligible[0]

    options = ""
    for entry in eligible:
        probe = entry["probe"]
        selected_attr = " selected" if selected and entry["id"] == selected["id"] else ""
        options += (
            '<option value="' + html.escape(entry["id"], quote=True) + '"'
            + ' data-duration="' + str(probe.get("duration") or 0) + '"'
            + ' data-fps="' + str(probe.get("fps") or 0) + '"'
            + ' data-width="' + str(probe.get("width") or 0) + '"'
            + ' data-height="' + str(probe.get("height") or 0) + '"'
            + selected_attr + ">"
            + html.escape(entry["id"] + " · " + entry["name"]) + "</option>"
        )

    warning_html = ""
    if missing:
        lines = []
        for entry in missing:
            lines.append(entry["id"] + "：" + entry["src"])
        warning_html = (
            '<div class="rec-warn">以下配置的 src 是本地路径但文件不存在或无法读取，已跳过：<br>'
            + html.escape("；".join(lines)) + "</div>"
        )

    header = (
        "<div class='top'><div class='logo'>Y</div><div><h1>录像分析</h1>"
        "<div class='sub'>加载本地视频 → 选开始/结束 → 截取成本地文件 → 逐帧分析；阈值试算不写配置</div></div>"
        "<div class='nav'><a class='btn' href='/'>实时画面</a>"
        "<a class='btn' href='/analyze'>调试分析</a>"
        "<a class='btn' href='/settings'>参数设置</a>"
        "<a class='btn' href='/roi'>检测区域</a></div></div>"
    )

    if not eligible:
        body = (
            header
            + '<section class="card"><h2>没有可用的本地视频源</h2>'
            + '<div class="desc">录像分析只在摄像头 <b>src</b> 是本地视频文件（例如 '
            + "<span class='mono'>demo-jam.mp4</span> 或本地 mp4/avi 文件）时可用。"
            + "当前配置里没有可读的本地视频文件；USB 摄像头 / RTSP 源不支持按时间段回看。</div>"
            + "</section>"
            + warning_html
        )
        page = (
            "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1.0'>"
            "<title>录像分析 · YOLO26 拥堵监测</title><style>"
            + PAGE_CSS + RECORDING_CSS
            + "</style></head><body><div class='wide'>" + body + "</div></body></html>"
        )
        return page

    probe = selected["probe"]
    probe_duration = float(probe.get("duration") or 0)
    default_end = probe_duration if 0 < probe_duration <= 30 else (30.0 if probe_duration > 30 else 0.0)
    source_url = "/api/recording/source/" + html.escape(str(selected["id"]), quote=True)
    source_info = (
        "源文件：<span class='mono'>" + html.escape(selected["path"]) + "</span>"
        + "　·　时长 " + str(probe.get("duration") or 0) + " 秒"
        + "　·　" + str(probe.get("fps") or 0) + " fps"
        + "　·　" + str(probe.get("width") or 0) + "×" + str(probe.get("height") or 0)
        + "　·　共 " + str(probe.get("frameCount") or 0) + " 帧"
    )

    page = (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1.0'>"
        "<title>录像分析 · YOLO26 拥堵监测</title><style>"
        + PAGE_CSS + RECORDING_CSS
        + "</style></head><body><div class='wide'>"
        + header
        + warning_html
        + """
<section class="card">
  <h2>0. 选摄像头（仅本地视频源）</h2>
  <div class="desc">录像分析只对 src 是本地视频文件的摄像头开放；切换后重新加载本地视频</div>
  <select id="rec-camera-select" onchange="location.href='/recording?cameraId='+encodeURIComponent(this.value)"
    style="padding:7px 10px;border-radius:7px;background:#10161e;color:#e6edf4;border:1px solid #253041;font-size:13px">
    """ + options + """
  </select>
  <div class="hint" style="margin-top:8px">""" + source_info + """</div>
</section>
<section class="card">
  <h2>1. 加载本地视频，选开始 / 结束</h2>
  <div class="desc">先预览本地视频，拖动进度条选好片段（或直接输入秒数）；点「截取并分析」后先把这段时间录入本地文件，再分析该本地文件。</div>
  <video id="rec-video" class="rec-video" controls preload="metadata" src=\"""" + source_url + """\"></video>
  <div class="rec-toolbar">
    <button class="btn" id="rec-use-start" type="button">把当前播放位置设为开始</button>
    <button class="btn" id="rec-use-end" type="button">设为结束</button>
    <span class="hint" id="rec-current-time">当前 00:00.0</span>
    <button class="btn" id="rec-full" type="button">整段（0 ~ 时长）</button>
  </div>
  <div class="rec-inputs">
    <label class="rp-field">开始（秒）<input type="number" id="rec-start" min="0" step="0.1" value="0"></label>
    <label class="rp-field">结束（秒）<input type="number" id="rec-end" min="0" step="0.1" value=\"""" + str(default_end) + """\"></label>
    <label class="rp-field">分段长度（秒，0=不拆）<input type="number" id="rec-segment" min="0" step="0.5" value="0"></label>
    <button class="btn primary" id="rec-create" type="button">截取并分析</button>
  </div>
  <div class="hint" id="rec-range-hint">—</div>
  <div id="rec-msg"></div>
</section>
<section class="card">
  <h2>2. 本地分析记录
    <button class="btn" id="rec-refresh" type="button" style="float:right;padding:4px 10px;font-size:12px">刷新</button>
  </h2>
  <div class="desc">每个片段都会在 <span class="mono">runs/analysis/&lt;会话ID&gt;/</span> 下生成本地 clip 文件和逐帧结果，不占内存缓存；可随时点开回看，或换一段时间继续分段分析。</div>
  <table class="compact">
    <thead><tr><th>创建时间</th><th>片段范围</th><th>状态</th><th>帧数</th><th>摘要 / 进度</th><th>操作</th></tr></thead>
    <tbody id="rec-sessions-body"><tr><td colspan="6" class="hint">加载中…</td></tr></tbody>
  </table>
</section>
<section class="card" id="rec-result" style="display:none">
  <h2>3. 分析结果</h2>
  <div class="hint" id="rec-session-title">—</div>
  <div class="hint" id="rec-session-meta">—</div>
  <div id="rec-progress-wrap" style="margin:8px 0">
    <div class="bar-head"><span id="rec-progress-text">—</span><b id="rec-progress-pct">0%</b></div>
    <div class="bar"><i id="rec-progress-bar" style="width:0;background:#4da3ff"></i></div>
  </div>
  <div class="hint" id="rec-summary" style="margin-top:6px">—</div>
  <div class="rec-grid" style="margin-top:10px">
    <div>
      <div class="rec-img-wrap">
        <img id="rec-img" class="rec-img" alt="分析帧" title="点击全屏查看">
        <svg id="rec-highlight" class="rec-highlight" preserveAspectRatio="none"></svg>
      </div>
      <div class="rec-controls">
        <button class="btn" id="rec-first" type="button">首帧</button>
        <button class="btn" id="rec-prev" type="button">上一帧</button>
        <button class="btn primary" id="rec-play" type="button">播放</button>
        <button class="btn" id="rec-next" type="button">下一帧</button>
        <button class="btn" id="rec-last" type="button">末帧</button>
        <button class="btn" id="rec-fullscreen" type="button">全屏</button>
      </div>
      <input type="range" id="rec-slider" min="0" max="0" value="0">
      <div class="hint" id="rec-caption">—</div>
      <div class="hint" id="rec-highlight-info" style="margin-top:4px">画面上会框出本帧全部车辆；点右侧编号可高亮并显示坐标，点画面或「全屏」可放大看四角。</div>
    </div>
    <div>
      <div class="kpis">
        <div class="kpi"><div class="k">车辆</div><div class="v" id="rec-cnt">—</div></div>
        <div class="kpi"><div class="k">停着的车</div><div class="v" id="rec-stopped">—</div></div>
        <div class="kpi"><div class="k">停车占比</div><div class="v" id="rec-ratio">—</div></div>
        <div class="kpi"><div class="k">平均速度</div><div class="v" id="rec-speed" style="font-size:15px">—</div></div>
      </div>
      <div class="hint" id="rec-state">—</div>
      <table class="compact" style="margin-top:8px">
        <thead><tr><th>编号</th><th>类别</th><th>中心坐标</th><th>速度</th><th>位移</th><th>停留（秒）</th><th>停车</th><th>计入</th></tr></thead>
        <tbody id="rec-veh"><tr><td colspan="8" class="hint">选中一帧后显示</td></tr></tbody>
      </table>
    </div>
  </div>
  <div class="try-box">
    <h2 style="font-size:13px">阈值试算（仅模拟，不改配置）</h2>
    <div class="try-grid">
      <label>判定方式<select id="try-mode">
        <option value="countAndRatio">车数 + 停车占比</option>
        <option value="count">只看车数</option>
        <option value="stoppedCount">只看停着的车数</option>
        <option value="stopRatio">只看停车占比</option>
        <option value="avgSpeed">只看平均速度</option>
      </select></label>
      <label>拥堵车辆数<input type="number" id="try-jamCount" step="1" min="0"></label>
      <label>缓行车辆数<input type="number" id="try-slowCount" step="1" min="0"></label>
      <label>拥堵停车数<input type="number" id="try-stopCount" step="1" min="0"></label>
      <label>停车速度<input type="number" id="try-stopSpeed" step="0.5" min="0"></label>
      <label>停车占比<input type="number" id="try-stopRatio" step="0.05" min="0" max="1"></label>
      <label>拥堵平均速度<input type="number" id="try-jamSpeed" step="0.5" min="0"></label>
      <label>缓行平均速度<input type="number" id="try-slowSpeed" step="0.5" min="0"></label>
      <label>平滑窗口<input type="number" id="try-smoothN" step="1" min="1"></label>
    </div>
    <div class="hint" id="try-result" style="margin-top:8px">—</div>
    <div class="hint" id="try-session" style="margin-top:4px">—</div>
  </div>
</section>
<div class="rec-fs" id="rec-fs" hidden>
  <div class="rec-fs-bar">
    <span class="rec-fs-title" id="rec-fs-title">全屏查看</span>
    <span class="rec-fs-tools">
      <button class="btn" id="rec-fs-prev" type="button">上一帧</button>
      <button class="btn" id="rec-fs-next" type="button">下一帧</button>
      <button class="btn" id="rec-fs-close" type="button">关闭 (Esc)</button>
    </span>
  </div>
  <div class="rec-fs-stage">
    <img id="rec-fs-img" alt="分析帧全屏">
    <svg id="rec-fs-highlight" class="rec-highlight" preserveAspectRatio="none"></svg>
  </div>
  <div class="hint" id="rec-fs-info">—</div>
</div>
<div class="foot">分析结果保存在本地 runs/analysis/&lt;会话ID&gt;/，删除会话会同时删除本地 clip 与逐帧结果；阈值试算只在前端模拟。</div>
""" + """
<script>
window.REC_CAMERA_ID = """ + json.dumps(str(selected["id"])) + """;
window.REC_CAMERA_DURATION = """ + str(float(probe.get("duration") or 0)) + """;
</script>
<script>""" + RECORDING_JS + """</script>
</div></body></html>"""
    )
    return page