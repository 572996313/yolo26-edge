# 后端对接文档（边缘盒子 → 业务后端）

本文档是**唯一**的后端对接依据。边缘端（`yolo26-edge`）只通过 HTTP 上报结果，不推视频流；
业务后端请按本文档自行实现，**仓库里不提供后端代码**。

- 上报方：`edge_agent.py`（每台盒子跑一份，多路摄像头）
- 接收方：业务后端（Java / Go / Node / Python 均可，只要满足下面的接口契约）
- 关键原则：后端**不接触** YOLO / OpenCV / ultralytics，只做「收数据 + 存储 + 展示 + 告警」→ 后端可闭源

---

## 1. 交互总览

```
                  ┌──────────────── 边缘盒子（每台一份）────────────────┐
                  │ edge_agent.py                                      │
 摄像头/RTSP/视频 → │ 取帧 → YOLO 检测 → ByteTrack 跟踪 → 拥堵判定       │
                  │      ├─ StreamHub → 8081 MJPEG 实时预览（浏览器直连）│
                  │      └─ Repoter 队列 → HTTP POST 上报（本文档）      │
                  └────────────────────────────────────────────────────┘
                                    │
                                    ▼
                        ┌───────────────────────┐
                        │  业务后端（自己实现）    │
                        │  收帧 / 存图 / 存历史   │
                        │  判在线 / 告警 / 查询   │
                        └───────────────────────┘
                                    │
                                    ▼
                          大屏 / App / 告警渠道
```

后端需要实现的接口分两类：

| 类别 | 接口 | 必需 | 说明 |
|---|---|---|---|
| 接收（盒子 → 后端） | `POST /api/camera/register` | 建议 | 盒子启动时上报摄像头清单、阈值、实时流端口 |
| 接收 | `POST /api/camera/frame` | **必需** | 核心数据：状态 + 车辆数 + 停车占比 + 抓拍图 |
| 接收 | `POST /api/camera/heartbeat` | **必需** | 心跳，用于判盒子/摄像头在线 |
| 查询（前端 → 后端） | `GET /api/cameras` | 建议 | 给大屏的列表接口（结构见第 4 节） |
| 查询 | `GET /api/snapshot` | 可选 | `GET /api/cameras` 的 JSONP 包装（大屏用） |

---

## 2. 通用约定

| 项目 | 约定 |
|---|---|
| 传输 | HTTP/1.1，`Content-Type: application/json`，UTF-8 |
| 时间戳 | 毫秒级 Unix 时间（`int`，如 `1797650359000`），以**采集时刻**为准；各盒子需 NTP 校时 |
| 状态枚举 | `"畅通"` / `"缓行"` / `"拥堵"`（中文，固定三值） |
| 图片 | `image` 字段是 **base64 编码的 JPEG**（不含 `data:` 前缀），已叠画检测框、跟踪 ID 与状态条 |
| 超时 | 边缘端请求超时 3 秒，失败只记日志不重试（下一周期会再发） |
| 幂等 | 后端应容忍重复上报；`(cameraId, timestamp)` 可作去重键 |
| 返回体 | 成功返回 HTTP 200 + `{"ok": true}` 即可；边缘端不解析返回内容 |
| 鉴权 | 本文档未定义。如需鉴权，建议在 header 加 `X-Agent-Token`，并在盒子 `config.yaml` 里扩展配置 |

**体积估算**（用于容量规划）：`image` 单张 base64 约 30~80KB（`imgQuality: 70`），
每路每 `pushInterval`（默认 3 秒）一帧 → 单路约 10~27KB/s，10 路约 0.1~0.3MB/s。
若只需状态不要图，可让盒子配 `drawOverlay: false`（不影响体积）或联系开发加「只报状态」开关。

---

## 3. 接收接口

### 3.1 `POST /api/camera/register` — 盒子启动注册

盒子启动时调用一次（失败不影响运行）。用途：让后端提前知道有哪些摄像头、阈值多少、实时流端口是多少。

请求体：

```json
{
  "agentId": "box-01",
  "cameras": [
    {
      "id": "cam-01",
      "src": "0",
      "roi": null,
      "congestion": {
        "mode": "countAndRatio", "jamCount": 6, "slowCount": 4,
        "stopCount": 5, "stopSpeed": 16.0, "stopRatio": 0.4,
        "jamSpeed": 8.0, "slowSpeed": 15.0, "smoothN": 5, "staySeconds": 60,
        "dwellMovePx": 8, "dwellConfirmFrames": 3, "dwellMissingSec": 2.0
      }
    },
    {
      "id": "cam-02",
      "src": "rtsp://192.168.1.11:554/stream",
      "roi": [[0,200],[1280,200],[1280,700],[0,700]],
      "congestion": { "mode": "count", "jamCount": 12, "slowCount": 6, "smoothN": 3 }
    }
  ],
  "congestion": {
    "mode": "countAndRatio", "jamCount": 6, "slowCount": 4,
    "stopCount": 5, "stopSpeed": 16.0, "stopRatio": 0.4,
    "jamSpeed": 8.0, "slowSpeed": 15.0, "smoothN": 5, "staySeconds": 60
  },
  "streamPort": 8081,
  "ts": 1797650359000
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `agentId` | string | 盒子唯一标识（`config.yaml` 的 `agentId`） |
| `cameras[].id` | string | 摄像头 ID，后续所有上报都用它 |
| `cameras[].src` | string | 数据源：`"0"`=USB摄像头序号 / `"rtsp://..."` / `"xxx.mp4"` |
| `cameras[].roi` | array \| null | 路面多边形 `[[x,y],...]`，`null` 表示全画面 |
| `cameras[].congestion` | object | **这一路最终生效**的判定参数（每路可不同，已合并全局默认） |
| `congestion` | object | 全局默认阈值；大屏画阈值参考线时优先用 `cameras[].congestion` |
| `streamPort` | int | 边缘端 MJPEG 预览端口，`0` 表示未开启。**大屏用它拼实时流地址** |
| `ts` | long | 注册时间（毫秒） |

> `congestion.mode` 取值：`count` / `stoppedCount` / `stopRatio` / `countAndRatio` / `avgSpeed`，
> 各模式只用自己那几个阈值，后端画参考线时按 `mode` 挑字段即可。

后端处理建议：存摄像头清单 + 阈值 + `streamPort`；同时把 `agentId` 记为在线。此接口可幂等覆盖。

---

### 3.2 `POST /api/camera/frame` — 帧结果上报（核心）

每路每 `pushInterval` 秒调用一次（默认 3 秒）。

请求体：

```json
{
  "agentId": "box-01",
  "cameraId": "cam-01",
  "timestamp": 1797650359000,
  "status": "拥堵",
  "carCount": 8,
  "stopRatio": 0.5,
  "maxDwellSec": 73.5,
  "longStayVehicles": [
    { "id": 12, "dwellSec": 73.5, "box": [412.0, 305.5, 488.0, 352.0] }
  ],
  "inferMs": 180.4,
  "image": "/9j/4AAQSkZJRgABAQAAAQABAAD..."
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `agentId` | string | 盒子标识 |
| `cameraId` | string | 摄像头标识（**必需**，缺失应返回错误） |
| `timestamp` | long | 采集时间（毫秒） |
| `status` | string | `畅通` / `缓行` / `拥堵` |
| `carCount` | int | 画面内车辆数（已按 ROI 过滤） |
| `stopRatio` | double | 停车占比 0~1（速度低于阈值的车占全部车的比例） |
| `maxDwellSec` | double | 画面内（ROI 内）静止车辆的最长停留秒数，没有则为 `0` |
| `longStayVehicles` | array | 停留时长 ≥ `congestion.staySeconds` 的车辆，按停留从久到短，最多 5 辆：`[{id, dwellSec, box}]`；没有则为 `[]` |
| `inferMs` | double | 边缘端单帧推理耗时（毫秒），用于监控盒子性能 |
| `image` | string | base64 JPEG（可空：`drawOverlay: false` 或编码失败时） |

后端处理建议：

1. 校验 `cameraId` 非空，否则返回 4xx
2. 更新该路「最新状态」（状态、车辆数、占比、耗时、时间戳）
3. 解码 `image` 存盘 / 对象存储 / 入库（建议按 `cameraId/yyyyMMdd/HHmmss.jpg` 归档，或只保留最新 N 张）
4. 追加历史点 `(timestamp, status, carCount, stopRatio)`，用于趋势图（建议每路保留 240~1000 点）
5. **状态跃迁告警**：`prevStatus != "拥堵" && status == "拥堵"` 时记一条告警（带这张抓拍图），避免每 3 秒重复告警
6. 更新该摄像头「最后上报时间」，用于判在线
7. **长时间停留判断由后端决定**：边缘端只上报每辆车的停留秒数（`maxDwellSec` / `longStayVehicles`），`congestion.staySeconds` 只是边缘上报的参考阈值。后端可据此结合业务规则（如门口岗亭/装卸属正常停车）决定是否判定为异常停留、告警阈值取多少、如何去重升级；`longStayVehicles[].id` 是跟踪 ID，盒子重启/断流重连后会重新编号，建议后端按 `cameraId + id + 连续帧` 做连续告警去重

状态跃迁参考逻辑（伪代码）：

```
prev = latest[cameraId].status
if status == "拥堵" and prev != "拥堵":
    insert alert(cameraId, timestamp, carCount, stopRatio, image)
latest[cameraId] = {status, carCount, stopRatio, inferMs, timestamp, image}
```

---

### 3.3 `POST /api/camera/heartbeat` — 心跳

盒子每 10 秒调用一次，与 `frame` 相互独立（即使某路摄像头坏了，盒子本身仍应显示在线）。

请求体：

```json
{
  "agentId": "box-01",
  "cameras": [
    { "id": "cam-01", "src": "0", "roi": null },
    { "id": "cam-02", "src": "rtsp://192.168.1.11:554/stream", "roi": null }
  ],
  "ts": 1797650359000
}
```

后端处理建议：更新 `agentId` 的最后心跳时间；在线判定建议 **30 秒**（3 个心跳周期）。
摄像头在线判定用 `frame` 的 `timestamp`，建议 **20 秒**（约 6 个上报周期）。

---

## 4. 查询接口（给大屏 / App）

以下是后端对前端（大屏 / App）的建议契约。若你自己写前端，可按需调整，但**实时画面**建议沿用第 5 节的方案。

### 4.1 `GET /api/cameras` — 摄像头列表（JSON）

返回结构：

```json
{
  "now": 1797650359000,
  "clock": "11:19:19",
  "streamPort": 8081,
  "congestion": { "jamCount": 6, "slowCount": 4, "stopSpeed": 16.0, "stopRatio": 0.4, "smoothN": 5 },
  "cameras": [
    {
      "id": "cam-01",
      "agentId": "box-01",
      "src": "0",
      "status": "拥堵",
      "carCount": 8,
      "stopRatio": 0.5,
      "inferMs": 180.4,
      "ts": 1797650359000,
      "imageSeq": 615,
      "hasImage": true,
      "online": true,
      "history": [[1797650349000, "拥堵", 7, 0.43], [1797650359000, "拥堵", 8, 0.5]],
      "imgSrc": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ..."
    }
  ],
  "alerts": [
    {
      "id": "cam-01-1797650359000",
      "cameraId": "cam-01",
      "ts": 1797650359000,
      "carCount": 8,
      "stopRatio": 0.5,
      "clock": "11:19:19",
      "imgSrc": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ..."
    }
  ],
  "agents": { "box-01": { "ts": 1797650359000, "cameras": 2 } }
}
```

| 字段 | 说明 |
|---|---|
| `streamPort` | 边缘端 MJPEG 端口，前端据此拼 `http://<盒子IP>:<streamPort>/stream/<cameraId>` |
| `cameras[].online` | 建议：`now - ts < 20000` |
| `cameras[].history` | `[timestamp, status, carCount, stopRatio]` 数组，最近 120 点左右即可 |
| `cameras[].imgSrc` | 最新抓拍图的 data URL（大屏在无实时流时回退显示） |
| `cameras[].imageSeq` | 图片自增序号，便于前端判断是否是新图 |
| `alerts[]` | 最新在前；`imgSrc` 建议只给前 3 条带图，其余留空以减小响应体积 |
| `agents` | 盒子心跳时间，用于显示盒子在线 |

### 4.2 `GET /api/snapshot` — JSONP 包装（可选）

前端若用动态 `<script>` 拉数据（JSONP，规避跨域/无 CORS 环境），后端可提供：

```
GET /api/snapshot?_=123
→ 响应体：handleSnapshot({"now":...,"cameras":[...],...});
```

即 `GET /api/cameras` 的 JSON 外面包一层 `handleSnapshot(` `);`。
若前端改用 `fetch`，就不需要这个接口，记得给 `GET /api/cameras` 加 CORS 头。

### 4.3 图片直出接口（可选）

| 接口 | 说明 |
|---|---|
| `GET /api/frame/<cameraId>` | 返回该路最新抓拍图的 **base64 文本**（`image/jpeg` 也可，前端按 data URL 处理） |
| `GET /api/alert/<alertId>` | 返回该条告警的抓拍图 |


---

## 5. 实时画面（重要）

视频流**不经过后端**。边缘端自带 MJPEG 服务（`stream_server.py`，默认 `0.0.0.0:8081`）：

| 地址 | 说明 |
|---|---|
| `http://<盒子IP>:8081/stream/<cameraId>` | MJPEG 流，`multipart/x-mixed-replace`，浏览器 `<img src>` 直接播 |
| `http://<盒子IP>:8081/frame/<cameraId>` | 最新一帧 JPEG |
| `http://<盒子IP>:8081/cams` | 各路状态 JSON（seq / 更新时间 / 车辆数 / 状态） |
| `http://<盒子IP>:8081/` | 简单预览页 |

前端只需要：

```html
<img src="http://<盒子IP>:8081/stream/cam-01" />
```

部署要求：

- 浏览器所在机器能访问盒子的 8081（同局域网；防火墙放行）
- 盒子在 NAT 后 / 跨网段：用 nginx 反代，例如
  `location /box1/ { proxy_pass http://10.0.0.11:8081/; proxy_buffering off; }`
- `proxy_buffering off` 必须加，否则 MJPEG 会被缓冲导致「卡一下才刷新」
- 不想暴露 8081：盒子 `config.yaml` 里 `runtime.streamPort: 0` 关闭，大屏自动回退到后端快照图

---

## 6. 参考实现（Spring Boot）

> 仅作参考，仓库不提供可直接运行的代码。下面的片段展示字段与处理逻辑，可直接粘进项目里改。

### 6.1 DTO

```java
@JsonIgnoreProperties(ignoreUnknown = true)
public class FrameDto {
    public String agentId;
    public String cameraId;
    public Long timestamp;     // 毫秒
    public String status;      // 畅通 / 缓行 / 拥堵
    public Integer carCount;
    public Double stopRatio;
    public Double maxDwellSec;
    public List<Map<String, Object>> longStayVehicles;  // [{id, dwellSec, box}]
    public Double inferMs;
    public String image;       // base64 JPEG，无 data: 前缀
}
```

### 6.2 Controller

```java
@RestController
@RequestMapping("/api/camera")
public class CameraController {

    private final Map<String, Long> agentAlive = new ConcurrentHashMap<>();
    private final Map<String, Object> cameraMeta = new ConcurrentHashMap<>();

    /** 盒子启动注册：{agentId, cameras[], congestion{}, streamPort, ts} */
    @PostMapping("/register")
    public Map<String, Object> register(@RequestBody Map<String, Object> body) {
        String agentId = String.valueOf(body.getOrDefault("agentId", "unknown"));
        cameraMeta.put(agentId, body);
        agentAlive.put(agentId, System.currentTimeMillis());
        // TODO: 落库摄像头清单、阈值、streamPort（大屏要用）
        return Map.of("ok", true);
    }

    /** 核心：帧结果上报 */
    @PostMapping("/frame")
    public Map<String, Object> onFrame(@RequestBody FrameDto dto) {
        if (dto.cameraId == null || dto.cameraId.isEmpty()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "cameraId required");
        }

        // 1) 存图（对象存储 / 本地盘 / 只保留最新 N 张）
        if (dto.image != null && !dto.image.isEmpty()) {
            byte[] jpeg = Base64.getDecoder().decode(dto.image);
            // TODO: oss.put(dto.cameraId + "/" + dto.timestamp + ".jpg", jpeg);
        }

        // 2) 更新最新状态 + 追加历史点（供趋势图）
        // TODO: latestService.upsert(dto); historyService.append(dto);

        // 3) 状态跃迁才告警，避免每 3 秒重复告警
        String prev = latestService.statusOf(dto.cameraId);   // 上一次状态
        if ("拥堵".equals(dto.status) && !"拥堵".equals(prev)) {
            // TODO: alertService.raise(dto);
        }

        // 4) 更新在线时间
        cameraAlive.put(dto.cameraId, System.currentTimeMillis());
        return Map.of("ok", true);
    }

    /** 心跳：每 10 秒 */
    @PostMapping("/heartbeat")
    public Map<String, Object> heartbeat(@RequestBody Map<String, Object> body) {
        String agentId = String.valueOf(body.getOrDefault("agentId", "unknown"));
        agentAlive.put(agentId, System.currentTimeMillis());
        return Map.of("ok", true);
    }
}
```

### 6.3 查询接口（给大屏）

```java
@GetMapping("/cameras")
public Map<String, Object> cameras() {
    long now = System.currentTimeMillis();
    List<Map<String, Object>> cams = new ArrayList<>();
    for (CameraState s : latestService.all()) {          // 自己的存储层
        cams.add(Map.of(
            "id", s.id,
            "agentId", s.agentId,
            "src", s.src,
            "status", s.status,
            "carCount", s.carCount,
            "stopRatio", s.stopRatio,
            "inferMs", s.inferMs,
            "ts", s.ts,
            "imageSeq", s.imageSeq,
            "hasImage", s.image != null,
            "online", now - s.ts < 20_000,
            "history", s.history,                        // [[ts,status,carCount,stopRatio], ...]
            "imgSrc", s.image == null ? "" : "data:image/jpeg;base64," + s.image
        ));
    }
    return Map.of(
        "now", now,
        "clock", LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm:ss")),
        "streamPort", registerService.streamPort(),       // 注册时存下的 8081
        "congestion", registerService.congestion(),       // 注册时存下的阈值
        "cameras", cams,
        "alerts", alertService.latest(24),                // 最新在前，前 3 条带 imgSrc
        "agents", agentAlive
    );
}

/** 大屏用 JSONP：GET /api/snapshot?_=1 → handleSnapshot({...}); */
@GetMapping(value = "/snapshot", produces = "application/javascript;charset=UTF-8")
public String snapshot() {
    return "handleSnapshot(" + new ObjectMapper().writeValueAsString(cameras()) + ");";
}
```

### 6.4 内嵌浏览器样式兜底（可选）

若自建前端由后端托管，而内嵌浏览器不加载 `<link rel="stylesheet">`，可在返回 `index.html` 时把 CSS 内联：

```java
@GetMapping("/")
public String index() throws IOException {
    String html = Files.readString(Path.of("static/index.html"));
    String css = Files.readString(Path.of("static/style.css"));
    return html.replace("<link rel=\"stylesheet\" href=\"/style.css\">",
                        "<style>" + css + "</style>");
}
```

---

## 7. 联调自测清单

盒子起好后，可在任意机器用以下命令验证后端（PowerShell）：

```powershell
# 1) 模拟一次帧上报
$body = @{
  agentId   = "box-01"
  cameraId  = "cam-01"
  timestamp = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
  status    = "拥堵"
  carCount  = 8
  stopRatio = 0.5
  inferMs   = 180.0
  image     = ""
} | ConvertTo-Json
Invoke-RestMethod -Uri "http://<后端IP>:8080/api/camera/frame" -Method Post -Body $body -ContentType "application/json"

# 2) 模拟心跳
Invoke-RestMethod -Uri "http://<后端IP>:8080/api/camera/heartbeat" -Method Post `
  -Body (@{ agentId = "box-01"; cameras = @(); ts = 0 } | ConvertTo-Json) -ContentType "application/json"

# 3) 查询列表
Invoke-RestMethod -Uri "http://<后端IP>:8080/api/cameras" | ConvertTo-Json -Depth 6
```

验收标准：

- [ ] `frame` 上报后，`/api/cameras` 能看到该 `cameraId` 的状态/车辆数/时间戳更新
- [ ] `image` 非空时能解码成可打开的 JPEG
- [ ] 连续两次 `status=拥堵` 只产生 1 条告警（跃迁才告警）
- [ ] 停掉盒子 20 秒后，该路 `online` 变 `false`；停 30 秒后 `agents` 里该盒子应判离线
- [ ] 大屏 `<img>` 指向 `http://<盒子IP>:8081/stream/cam-01` 能连续出画面（约 2fps）

---

## 8. 边缘端可调参数（对接时可能用到）

`config.yaml`：

| 参数 | 默认 | 影响 |
|---|---|---|
| `backend` | `http://127.0.0.1:8080` | **改成你的后端地址** |
| `agentId` | `box-01` | 盒子唯一标识 |
| `runtime.pushInterval` | `3` | 上报频率（秒）；越小后端压力越大 |
| `runtime.frameInterval` | `0.5` | 抽帧间隔（秒），影响实时预览帧率与 CPU |
| `runtime.imgQuality` | `70` | JPEG 质量，直接决定 `image` 体积 |
| `runtime.drawOverlay` | `true` | 是否把检测框画进上报图 |
| `runtime.streamPort` | `8081` | 实时预览端口，`0` 关闭 |
| `runtime.streamHost` | `0.0.0.0` | 预览服务监听地址 |

若后端压力大，优先调大 `pushInterval`（如 5~10 秒）或降低 `imgQuality`（如 50）。

---

## 9. 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 后端收不到任何请求 | 盒子日志 `注册失败` / `上报失败`：检查 `backend` 地址、防火墙、后端是否只监听 127.0.0.1 |
| 收到请求但 `image` 解码失败 | 确认是纯 base64（不含 `data:image/jpeg;base64,` 前缀） |
| 每 3 秒刷一条告警 | 后端未做状态跃迁判断，见 3.2 第 5 步 |
| 大屏一直显示「离线」 | 后端 `online` 计算用了错误的时间基准（盒子与后端时钟偏差/NTP 未校时） |
| 大屏有数据但画面不刷新 | 盒子 8081 不可达，或 nginx 没关 `proxy_buffering` |
| 实时流很卡 | 盒子 CPU 吃满：降 `imgsz`、换更小模型、或上 GPU（`model.device: "0"`） |
| 大屏无样式 | 内嵌浏览器不加载外部 CSS，按 6.4 内联 |
