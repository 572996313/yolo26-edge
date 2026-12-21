# yolo26-edge 边缘检测程序

每台电脑跑一份：摄像头取帧 → YOLO26 本地检测 + 跟踪 → 拥堵规则判定 → 只把「结果 + 抓拍图」HTTP 上报给后端。
视频流**留在本地**，不往后端推流。

> 许可证：**AGPL-3.0**（因依赖 Ultralytics，见下方合规说明）
>
> 煤车（coal_truck）模型从数据采集到部署的完整实战记录，见 [docs/煤车检测实战手册.md](docs/煤车检测实战手册.md)。
>
> 标注方案选择、标注 SOP、train/val 与 images/labels 说明、YOLO txt 与 Roboflow COCO JSON 格式对比，见 [docs/标注方案与数据格式.md](docs/标注方案与数据格式.md)。

## 目录结构

```
yolo26-edge/
├── edge_agent.py         # 主程序：读 config.yaml → 多路摄像头采集/检测/判定/上报/心跳
├── congestion.py         # 拥堵判定（5 种口径：车数/停车数/占比/车数+占比/平均速度 + 平滑窗口）
├── config.yaml           # 唯一配置入口（后端地址、摄像头、模型、阈值）
├── config.yolo26n.yaml   # 官方 yolo26n（COCO 80 类）通用检测配置
├── config.coal-truck.yaml # 煤车单类模型配置样例（训练完成后用 -c 指定启动）
├── docs/                 # 实战文档（煤车数据采集→训练→部署全过程）
├── tools/                # 煤车数据集工具：在线抓取/抽帧/预标注/打包/划分校验/训练（见 tools/README.md）
├── datasets/coal_truck/  # 煤车数据集（原始抽帧/预标注/训练图片），流程见 tools/README.md
├── stream_server.py      # 边缘端本地服务：实时预览（MJPEG）+ 参数设置页，8081
├── recording_analysis.py # 录像分析：本地视频截片段到 runs/analysis/ → 分析该本地文件
├── recording_page.py     # 录像分析页面（/recording，HTML/CSS/JS）
├── config_store.py       # 运行期配置中心：设置页改参数 → 写回 config.yaml + 热更新
├── BACKEND_API.md        # 后端对接文档（接口契约 + 参考实现；后端自己实现）
├── requirements.txt
├── Dockerfile            # 容器化（可选）
├── vehicle_yolov8s.pt    # 车辆专用模型（YOLOv8s，car/motorcycle/bus/truck）
├── yolo26n.pt            # 官方 COCO 模型（备用，切回通用检测用）
├── demo-jam.mp4          # 真实堵车视频（Mixkit 免费素材，2fps 采样）
├── demo-highway.mp4      # 真实高速行车视频（Mixkit 免费素材，1fps 采样）
├── .venv/                # 本项目用的 Python 3.11 虚拟环境
└── README.md
```

## 快速开始（只跑边缘端）

后端不在本仓库：按 [BACKEND_API.md](BACKEND_API.md) 自行实现，然后把 `config.yaml` 的 `backend`
改成你的后端地址。大屏、历史存库、告警推送都属于后端职责。

```powershell
cd yolo26-edge

# 1) 环境（只需一次）：Python 3.11 venv
uv venv --python 3.11 .venv
uv pip install -r requirements.txt

# 2) 看看这台电脑能开哪几路数据源（摄像头/视频文件）
.venv\Scripts\python.exe edge_agent.py --probe

# 3) 边缘程序（后端未起也能跑，只是上报会失败并记日志）
.venv\Scripts\python.exe edge_agent.py

# 4) 看实时画面 + 调参数 + 画检测区域 + 单人调试分析（都由边缘端自带，不需要后端）
http://127.0.0.1:8081/           # 预览页
http://127.0.0.1:8081/settings   # 参数设置页
http://127.0.0.1:8081/roi        # 画检测区域（ROI）
http://127.0.0.1:8081/analyze    # 单路调试分析大屏
```

> 8081 打不开只有两种可能：① 边缘程序没启动；② `config.yaml` 里 `runtime.streamPort: 0`（关了预览）。

### 常见参数

- `edge_agent.py -c 其它配置.yaml`：换一份配置
- `edge_agent.py --probe`：只逐路试开数据源、不推理不上报
- 数据源 `src` 支持三种写法：
  | 写法 | 含义 |
  |---|---|
  | `0` / `1` | 本地USB摄像头 / 采集卡序号 |
  | `"rtsp://..."` | 网络摄像头 |
  | `"video.mp4"` | 本地视频文件（回放/演示，按真实时间轴跳帧播放，速度与播放器一致；播放到结尾自动循环） |
- 实时预览（`runtime.streamPort` / `streamHost`）：边缘端自带的 MJPEG 服务，见下方「实时预览（MJPEG）」

### 本机跑通时的实况（参考）

- cam-01：`demo-jam.mp4`（真实堵车视频），车辆模型检出 6~10 辆车 → 判为「拥堵」，CPU 单帧 120~230ms
- cam-02：`demo-highway.mp4`（真实高速行车视频），检出 1~3 辆车 → 「畅通」
- 实时预览：边缘端 8081 的 MJPEG 流，约 2fps/路；预览页 http://127.0.0.1:8081/
- 阈值来自 config.yaml 的 `congestion` 段，注册时会一并上报给后端（大屏可用来画阈值线）

## 实时预览（MJPEG，边缘端 8081）

画面**不经过业务后端**：检测线程每处理一帧，就把画好框的 JPEG 放进 `StreamHub`，
边缘端自带的小服务（`stream_server.py`，默认 `0.0.0.0:8081`）对外提供：

| 地址 | 说明 |
|---|---|
| `http://<盒子IP>:8081/` | 简单预览页（列出所有路） |
| `http://<盒子IP>:8081/stream/<camId>` | **MJPEG 流**（`multipart/x-mixed-replace`，浏览器 `<img src>` 直接播） |
| `http://<盒子IP>:8081/frame/<camId>` | 最新一帧 JPEG（截图/兜底） |
| `http://<盒子IP>:8081/analyze` | **单路调试分析大屏**（见下一节） |
| `http://<盒子IP>:8081/recording` | **录像分析**（仅本地视频源：截片段→本地文件→逐帧分析） |
| `http://<盒子IP>:8081/api/debug/<camId>` | 单路调试明细 JSON（`?cb=fn` 走回调，给页面轮询） |
| `http://<盒子IP>:8081/cams` | 各路状态 JSON（seq、更新时间、车辆数、状态） |
| `http://<盒子IP>:8081/settings` | 参数设置页（见下一节） |

大屏怎么知道流地址：边缘程序启动时在 `/api/camera/register` 里带 `streamPort`，后端存下来并在
`/api/snapshot` 里透出；前端用 `http://<页面主机名>:<streamPort>/stream/<camId>` 直连边缘端。
边缘端没起/摄像头离线（超过 20 秒没上报）时，前端可回退到后端快照图（`imgSrc`），不会白屏。

部署注意：

- 浏览器所在机器要能访问盒子的 8081 端口（同一局域网；防火墙放行 8081）
- 盒子在 NAT 后/跨网段：用 nginx 反代 `/stream/` 到 `http://<盒子>:8081/stream/`
- 帧率：`frameInterval: 0.5` → 每路约 2fps（CPU 两路共享推理锁）；要更流畅就上 GPU 或降 `imgsz`
- 不想暴露预览端口：`streamPort: 0` 即关闭，大屏会自动只用快照图

## 参数设置页（浏览器里改 config.yaml）

打开 **http://127.0.0.1:8081/settings**，直接在网页上改参数、点「保存并应用」，不用再手改 yaml。

- **页面会写回 `config.yaml`**，缩进、键顺序、行尾注释都会保留
- 顶部「实时状态」表格显示每路的最新状态/车辆数/停车占比/帧序号，改完立刻能看到效果
- 保存后提示哪些「立即生效」、哪些「需重启」

| 类型 | 参数 | 说明 |
|---|---|---|
| **立即生效** | `model.conf` / `model.imgsz` / `model.vehicleClasses` | 下一帧推理就开始用新值 |
| **立即生效** | `runtime.frameInterval` / `pushInterval` / `imgQuality` / `drawOverlay` | 检测线程每轮循环实时读取 |
| **立即生效** | `cameras[].congestion.*`（每路一份） | 设置页每路一张卡片，只显示该判定方式用得到的参数，保存即生效 |
| **立即生效** | 全局 `congestion.*` | 仅作为“没单独配置的摄像头”的默认值 |
| 需重启 | `backend` / `agentId` / `model.weights` / `model.device` / `runtime.tracker` / `runtime.streamPort` / `runtime.streamHost` | 保存进文件，重启 `edge_agent.py` 后生效 |
| 页面里改 | 每路摄像头的**检测区域 ROI** | 见下方「检测区域」；保存立即生效 |
| 只能改文件 | `cameras`（摄像头清单 / 数据源） | 结构性配置，改 `config.yaml` 后重启 |

也有 JSON 接口，方便脚本改（`POST` 时只传要改的字段即可）：

```powershell
# 读当前配置
Invoke-RestMethod "http://127.0.0.1:8081/api/config"
# 改阈值（立即生效）
Invoke-RestMethod "http://127.0.0.1:8081/api/config" -Method Post -ContentType "application/json" `
  -Body '{"congestion.jamCount": 8, "runtime.pushInterval": 2}'
```

实现方式：`config_store.py` 是线程安全的运行期配置中心，检测线程每轮循环从它读参数；
设置页保存时先校验范围（比如 `imgQuality` 只能 30~95、`stopRatio` 只能 0~1），
再按行回写 YAML 并原子替换文件，最后递增版本号触发各路线程热更新阈值。

## 检测区域（ROI）：在页面上画多边形

打开 **http://127.0.0.1:8081/roi**（也可以从设置页右上角「检测区域」进）：

1. 上方下拉选摄像头（每路可以有自己的区域，切换会重新加载画面）
2. 在画面上**点一下加一个顶点**，至少 3 个点围成多边形；「撤销上一点」回退，「清空」恢复全画面
3. 点「保存检测区域」→ 立即生效，无需重启

规则与效果：

- 只有**车辆框中心点**落在多边形内才计数；区域外的车不计入 `carCount`，也不参与停车占比
- ROI 同时影响拥堵判定（车数、停车占比都按区域算）→ 适合排除树木/天空/玻璃反光造成的误检
- 保存会写回 `config.yaml` 的 `cameras[].roi`（`null` = 全画面），缩进与行尾注释保留
- 页面上画的是**最近一帧抓拍图**（不是实时流），因为 ROI 是静态标定，固定画面更好点

脚本调用（表单提交，可自动化）：

```powershell
# 给 cam-01 设置矩形区域；points 是 [[x,y],...] 的 JSON
Invoke-RestMethod "http://127.0.0.1:8081/roi" -Method Post -ContentType "application/x-www-form-urlencoded" `
  -Body "cameraId=cam-01&points=[[60,200],[580,200],[580,350],[60,350]]"
# 清空 → 全画面
Invoke-RestMethod "http://127.0.0.1:8081/roi" -Method Post -ContentType "application/x-www-form-urlencoded" `
  -Body "cameraId=cam-01&points=[]"
```

实现方式：`config_store.py` 的 `set_camera_roi()` 校验点（≥3 个、坐标非负）后，
用 `patch_camera_roi_text()` 在 `cameras` 段里定位该摄像头块，替换（或插入）`roi:` 行；
检测线程发现配置版本变化时，调用 `CongestionDetector.apply_roi()` 热更新区域，不重置跟踪状态。

## 拥堵判定模式：先选「怎么算堵车」，再调阈值

现场对「堵车」的定义不一样，所以内置了 5 种口径，`config.yaml` 的 `congestion.mode` 选一种，
**改完立即生效**（设置页第一项就是「判定方式」下拉）。

| `mode` | 对应现场说法 | 判定「拥堵」用到的参数 | 判定「缓行」 |
|---|---|---|---|
| `count` | 「我这块区域最多就是 6 辆，超了就算堵」 | `jamCount` | 车数 ≥ `slowCount` |
| `stoppedCount` | 「有 5 辆车不动了就算堵」 | `stopCount`（停车由 `stopSpeed` 判） | 车数 ≥ `slowCount` |
| `stopRatio` | 「一半以上车不动就算堵」 | `stopRatio` | 车数 ≥ `slowCount` |
| `countAndRatio`（默认） | 「车多、而且大部分不动，才算堵」 | `jamCount` + `stopRatio` | 车数 ≥ `slowCount` |
| `avgSpeed` | 「车流平均速度掉到 8 像素/秒以下就算堵」 | `jamSpeed` | 平均速度 < `slowSpeed` |

怎么选：

- 只想按数量报警（停车场/卡口排队）→ `count`
- 画面里车少但真的停死了（事故/抛锚）→ `stoppedCount` 或 `stopRatio`
- 摄像头脏、误检多，怕偶尔多检出几辆就报堵 → `countAndRatio`（默认，要求车多且停得多）
- 判「车流是否走不动」而不是「有多少车」→ `avgSpeed`

阈值都是**像素口径**（速度=像素/秒），和机位/分辨率强相关，现场用 `analyze` 大屏标定；
`slowCount` / `slowSpeed` 决定什么时候显示「缓行」，调好这一档大屏上不容易来回跳。

### 参数按摄像头单独配置（不同机位不能共用一套）

俯视、平视、只看得到正面的机位差别很大，所以拥堵参数支持**每路一份**：

```yaml
congestion:            # 全局默认：某一路没写 congestion 时用这里
  mode: "countAndRatio"
  jamCount: 6
  slowCount: 4
  stopCount: 5
  stopSpeed: 16
  stopRatio: 0.4
  jamSpeed: 8.0
  slowSpeed: 15.0
  smoothN: 5

cameras:
  - id: "cam-01"
    src: "rtsp://.../hall"        # 平视机位：看车数 + 停车占比
    congestion:
      mode: "countAndRatio"
      jamCount: 6
      slowCount: 4
      stopRatio: 0.4
      stopSpeed: 16
      smoothN: 5
  - id: "cam-02"
    src: "rtsp://.../bridge"      # 俯视机位：只看车数
    congestion:
      mode: "count"
      jamCount: 12
      slowCount: 6
      smoothN: 3
```

规则：

- 每路 `cameras[].congestion` **覆盖**全局 `congestion` 的同名项，没写的继承全局
- 设置页里每路一张卡片，**只显示当前判定方式用得上的参数**（换判定方式，输入框立刻跟着变，用不到的不会被提交）
- 「恢复继承全局默认」按钮会删掉这一路的 `congestion` 子块
- 保存立即生效，无需重启；`/api/config` 里能看到 `cameraCongestion[camId].effective / override`

示例里 cam-01 和 cam-02 就用了不同口径：cam-01 判「车多且停得多」，cam-02 判「车数超 4 辆」。

## 调试分析大屏：不用看日志也能定阈值

打开 **http://127.0.0.1:8081/analyze**（预览页每路下方、设置页/ROI 页右上角都有入口），
一屏看清「画面 + 判定链路 + 跟踪 + 速度 + 平滑 + 每辆车明细」，专门用来调参和排查问题。

页面 0.5 秒刷新一次数据，画面走实时视频流，所以看到的一定是最新状态；**画面上的叠字与整页文案都是中文**。

**左半边：实时画面（已叠画好调试信息）**

| 叠加内容 | 含义 |
|---|---|
| `#12 小车 34像素/秒 移15.2` | 跟踪编号 + 类别 + 中心点像素速度 + 相邻两帧的像素位移 |
| `停` | 该车速度低于 `congestion.stopSpeed`，被判定为「停车」（计入停车占比） |
| `新目标` | 本帧刚出现，还没有上一帧位置，暂时算不出速度 |
| `区域外` | 中心点不在检测区域内，只画灰框、不参与计数（标签也简化，避免遮挡） |
| 黄线 + 灰点 | 上一帧中心点 → 本帧中心点的位移轨迹，直观看出"动了多少像素" |
| 绿框 / 红框 / 灰框 | 计入且在移动 / 计入且停车 / 检测区域外（不计数） |
| 橙色多边形「检测区域」 | 当前生效的检测区域 |
| 顶部第一行 | `缓行 \| 车辆 5 \| 停车 33% \| 原始判定 缓行 \| 跟踪生效 6/6`（6/6 = 区域内 6 辆全都有编号） |
| 顶部第二行 | `平均 10像素/秒 \| 平滑窗口[5] 缓 缓 缓 缓 缓 \| 区域外跳过 3 \| 推理 535毫秒` |

> 画面中文是用 **Pillow + 系统中文字体**画的（OpenCV 自带字体只有英文）。
> Windows 直接可用（优先微软雅黑）；Linux/Docker 请装 Noto CJK：
> `apt install fonts-noto-cjk`，字体路径见 `edge_agent.py` 里的 `_FONT_BOLD` / `_FONT_REGULAR`。

**右半边：数据分析面板**

| 面板 | 看什么 / 怎么用 |
|---|---|
| 判定链路 | 最终状态（平滑后）与本帧原始状态并排；进度条把**当前值 / 阈值**同框对比 |
| 进度条 | 车辆数（黄刻度=缓行线、红刻度=拥堵线）、停车占比、平均速度（黄刻度 = 停车速度阈值） |
| 状态平滑窗口 | 最近 `smoothN` 帧的原始判定彩块（绿=畅、黄=缓、红=堵），下面列出各档票数 |
| 跟踪与性能 | 跟踪器是否生效（区域内 有编号数/车辆数）、平均/最快速度、推理耗时、区域外跳过数、最慢速度 |
| 最近 240 帧趋势 | 车辆数 / 停车占比 / 平均速度三条曲线，抖动大说明阈值卡在临界值 |
| 每辆车明细 | 编号、类别、速度（像素/秒）、位移（像素）、耗时（秒）、是否停车、区域、是否计入、中心点坐标 |

**录像分析：截取本地片段 → 分析本地文件（仅 src 为本地视频时可用）**

打开 **http://<盒子IP>:8081/recording**（或从调试分析页点「录像分析」）：

1. 选摄像头：只列出 `src` 是本地视频文件的摄像头（如 `demo-jam.mp4` / 本地 mp4/avi）；USB 摄像头和 RTSP 源不显示、也不能用
2. 页面直接加载该本地视频，拖进度条选开始/结束（或输入秒数、点「把当前播放位置设为开始/结束」）；「分段长度」> 0 时自动把所选区间拆成多段分别分析
3. 点「截取并分析」：先把这段时间录入本地文件 `runs/analysis/<会话ID>/clip.mp4`（不占内存缓存），再对该本地文件逐帧检测/跟踪/判定
4. 分析结果（逐帧画面 `frames/*.jpg`、明细 `details/*.json`、索引 `index.json`、会话 `session.json`）全部落盘；刷新页面/重启服务后仍可在「本地分析记录」里点开回看或删除
5. 结果区给出整段统计（共多少帧、三档状态各多少帧、车辆数/停车占比/速度范围、原始≠平滑帧数），用「首帧 / 上一帧 / 播放 / 下一帧 / 末帧」或滑块逐帧看画面、车辆数、停车占比、平均速度、每辆车明细
6. 下方「阈值试算」：改判定方式/阈值**只影响前端模拟结果，不会写配置**。它用这一帧的实际车辆速度重算「停着的车/占比/平均速度」，再按平滑窗口投票给出
   `本帧 → 原始判定 → 平滑后`，并额外给出整段试算分布（与原结果不同多少帧）

> 旧的「逐帧回放保留帧数（`runtime.historyFrames`）」内存缓存已移除：录像分析只分析磁盘上的本地片段文件。
> 分析队列单线程串行执行，加载模型/推理会占用 CPU；片段越长分析越久，可先用「分段长度」拆成短片段逐段分析。

**典型调试路径**

1. 车明明在动却标了「停」→ `stopSpeed` 定高了（像素速度口径），把它降到曲线下方
2. 状态来回跳（畅通↔拥堵）→ 曲线在阈值附近抖，调 `smoothN`（加大窗口）或让 `jamCount`/`stopRatio` 与实测值拉开距离
3. 画面里车很多但「车辆」数很小 → 看「区域外跳过」和灰框，说明画区域偏了；或 `conf` 太高漏检
4. 框在但全显示「新目标」/ 跟踪器显示「未生效」→ 跟踪器没生效（`runtime.tracker` 写错，或误用了 `model.predict()` 而非 `track()`）
5. 想让速度更平滑 → 减小 `frameInterval`（提高帧率）；像素速度会随抽帧频率变化，标定阈值要在固定帧率下做

对应的 JSON 接口（便于自己接监控/脚本，字段名保持英文以便后端对接）：

```powershell
Invoke-RestMethod "http://127.0.0.1:8081/api/debug/cam-01"
# 返回 { ok, cameraId, seq, ts, age, meta{...}, vehicles[{id,speed,disp,dt,stopped,inRoi,...}], history[最近240帧] }
```

录像分析接口（本地视频源专用）：

```powershell
# 截取 0~5 秒并按每 2 秒拆段，返回创建的会话列表
Invoke-RestMethod "http://127.0.0.1:8081/api/recording/create" -Method Post -ContentType "application/json" `
  -Body '{"cameraId":"cam-01","startSec":0,"endSec":5,"segmentSec":2}'
# 会话列表 / 详情 / 某帧明细 / 某帧画面 / 删除
Invoke-RestMethod "http://127.0.0.1:8081/api/recording/sessions"
Invoke-RestMethod "http://127.0.0.1:8081/api/recording/session/<会话ID>"
Invoke-RestMethod "http://127.0.0.1:8081/api/recording/session/<会话ID>/frame/1"
Invoke-RestMethod "http://127.0.0.1:8081/api/recording/session/<会话ID>/delete" -Method Post
```

## 模型与演示素材（都是网上找的）

| 文件 | 来源 | 说明 |
|---|---|---|
| `vehicle_yolov8s.pt` | Hugging Face `dgwon/yolov8s-coco2017-vehicle-detection` | YOLOv8s，4 类（car/motorcycle/bus/truck）。实测比通用 COCO 模型多检出 2~4 倍车辆（同一帧 7 辆 vs 2 辆）。**该仓库未标 license**，仅建议演示/评估；商用请换成有明确许可的权重，或用 COCO 权重自己微调 |
| `yolo26n.pt` | Ultralytics 官方（COCO 80 类，AGPL-3.0） | 备用；`config.yaml` 里把 weights 换回它即可，类别过滤改回 `[2,3,5,7]` |
| `demo-jam.mp4` | Mixkit #3304「Traffic jam on a highway in a pine forest」https://mixkit.co/free-stock-video/traffic-jam/ | 已用 ffmpeg 重采样成 2fps；Mixkit 许可免费商用，但**不要再分发视频文件本身** |
| `demo-highway.mp4` | Mixkit #42367「Traveling down a highway on a sunny day」 | 已重采样成 1fps |

三份配置与模型的对应关系：

| 配置 | 权重 | 类别编号（`vehicleClasses`） | 说明 |
|---|---|---|---|
| `config.yaml` | `vehicle_yolov8s.pt` | `[0, 1, 2, 3]` | 车辆专用 4 类（car/motorcycle/bus/truck） |
| `config.yolo26n.yaml` | `yolo26n.pt` | `[2, 3, 5, 7]` | 官方 COCO 80 类（car/motorcycle/bus/truck） |
| `config.coal-truck.yaml` | `runs/detect/coal_truck/weights/last.pt` | `[0]` | 自己训练的单类煤车模型 |

### 查模型类别映射（class id → 名称）

类别表在权重文件内部，换模型后以 `YOLO('xxx.pt').names` 为准（不要把网上博客的 COCO 编号直接套到微调模型上）：

```powershell
cd yolo26-edge

# yolo26n：官方 COCO 80 类（0 person / 2 car / 3 motorcycle / 5 bus / 7 truck ...）
.venv\Scripts\python.exe -c "from ultralytics import YOLO; print(YOLO('yolo26n.pt').names)"

# vehicle_yolov8s：车辆专用微调，4 类（0 car / 1 motorcycle / 2 bus / 3 truck）
.venv\Scripts\python.exe -c "from ultralytics import YOLO; print(YOLO('vehicle_yolov8s.pt').names)"

# coal_truck：自己练的单类模型（0 coal_truck）
.venv\Scripts\python.exe -c "from ultralytics import YOLO; print(YOLO('runs/detect/coal_truck/weights/last.pt').names)"
```

- 本机 COCO 80 类完整名单：`.venv\Lib\site-packages\ultralytics\cfg\datasets\coco.yaml`（第 18~98 行）
- 程序里实际使用的显示名在每份配置的 `model.classLabels`（编号 → 中文名），`model.vehicleClasses` 要与模型类别编号一致

> 视频必须重采样成 1~2fps 才能和 `frameInterval: 0.5` 的抽帧节奏对齐（否则会变成 15~30 倍慢放）：
> `ffmpeg -i 原片.mp4 -vf fps=2 -c:v libx264 -crf 26 -pix_fmt yuv420p demo.mp4`
> 播放到结尾会自动「循环重播」（日志里有提示）。
>
> ⚠️ **源视频 fps 要 ≥ 1/frameInterval**：`frameInterval: 0.5` 时源视频最好 2fps。
> 若源只有 1fps（如 `demo-highway.mp4`），同一帧会被重复读取，车辆像素位移恒为 0 →
> 停车占比会虚高到 100%（状态仍按车辆数判定，影响不大，但趋势图上的 stopRatio 不准）。
> 真实摄像头/RTSP 不受影响（帧率远高于抽帧率）。

### 演示阈值

演示素材是低速/实时回放（`frameInterval: 0.5`，每路约 2fps），`config.yaml` 的阈值是按这两个视频调过的：

```yaml
congestion:
  mode: "countAndRatio"   # 默认：车多且大部分不动
  jamCount: 6
  slowCount: 4
  stopCount: 5
  stopSpeed: 16
  stopRatio: 0.4
  jamSpeed: 8.0
  slowSpeed: 15.0
  smoothN: 5
```

**接真实摄像头必须重新标定**：不同模式只看自己那几个阈值，没用到的不影响判定。
标定方法见下面「阈值标定」，或者在 `analyze` 大屏的「逐帧分析 → 阈值试算」里直接试。

## 上报协议（边缘 → 后端）

完整字段表、示例报文、在线判定、告警去重、大屏读取接口与参考实现，**全部见 [BACKEND_API.md](BACKEND_API.md)**。

速览三个接口（盒子 → 后端，`Content-Type: application/json`）：

| 接口 | 频率 | 主要字段 |
|---|---|---|
| `POST /api/camera/register` | 启动一次 | `agentId, cameras[{id,src,roi,congestion}], congestion{...}, streamPort` |
| `POST /api/camera/frame` | 每 `pushInterval` 秒 / 路 | `agentId, cameraId, timestamp, status, carCount, stopRatio, inferMs, image(base64 JPEG)` |
| `POST /api/camera/heartbeat` | 每 10 秒 | `agentId, cameras, ts` |

`status` ∈ `畅通 / 缓行 / 拥堵`；`image` 是已叠画检测框+状态条的 JPEG（可关：`runtime.drawOverlay: false`）。

后端对前端（大屏/App）需要什么接口，取决于你用哪份前端。接口契约见 [BACKEND_API.md](BACKEND_API.md) 第 4 节
（`GET /api/cameras`、可选 JSONP 版 `GET /api/snapshot` 等）；仓库不再附带前端大屏，按需自建。

## 架构原则

- 视频流留在本地，后端只收 JSON + 抓拍图
- 每路一个工作线程（取帧 → 推理 → 判定 → 发布实时帧 + 入上报队列）
- 每处理一帧就画框并编码一次：同时喂 MJPEG 实时流（`StreamHub`）和定时上报（`_push` 复用同一张 JPEG，不重复编码）
- 单线程串行上报（`Repoter`），网络慢时不拖死检测线程；队列上限 40 条，丢最旧
- **每路独立 YOLO 模型实例 + 独立 ByteTrack 跟踪状态**（`persist=True`），互不串路；重开数据源（视频循环/断流重连）会清空该路跟踪器（`model.predictor = None`）
- 多路推理用全局 `MODLE_LOCK` 串行（CPU 上避免多线程抢核）
- 代价：每路多一份模型内存（yolov8s 约几十 MB/路），10 路要留意内存

## 阈值标定

`congestion` 里的阈值是**像素口径**，和摄像头角度、高度强相关，**必须现场标定**：

1. 先跑起来，观察日志里的 `车 N / 停 %` 和 `--probe` 画面
2. 人工对照画面：畅通 / 缓行 / 拥堵 三档
3. 反推阈值；有 ROI 时按 ROI 内车辆统计（`cameras[].roi: [[x,y],...]`）

## 纯 CPU 性能预期

| 模型 | CPU 单帧（本机实测） | 10 路×1fps 可行性 |
|---|---|---|
| yolo26n（COCO 通用） | ~55~90ms | ✅ 可行（多线程+抽帧） |
| vehicle_yolov8s（车辆 4 类） | ~110~230ms | ✅ 可行，比通用模型准，代价是慢一倍 |
| yolo26s | ~90ms+ | ⚠️ 吃紧 |
| yolo26m | ~220ms | ❌ 不建议 |

有 N 卡 / Jetson 时可升 `yolo26s`（`model.device: "0"`），精度更好。本机当前装的是 CPU 构建的 torche，
`config.yaml` 写 `devise: auto` 时会自动回退 cpu（日志有提示）；要上 GPU 需装 CUDA 构建的 torche。

## AGPL 合规（路线A）

Ultralytics YOLO26 为 **AGPL-3.0**。选择「盒子侧全开源」路线，需：

- [ ] 本仓库公开到公网 GitHub（不只对客户）
- [ ] 保留 `LICENSE`（AGPL-3.0 全文）、源文件头声明、README 署名
- [ ] 公开微调后的权重、训练/导出脚本、Dockerfile、配置样例
- [ ] Java 后端保持独立进程 + HTTP 通信，不 import ultralytics、不链接 YOLO 库 → 可闭源
- [ ] 商用前让律师过一遍架构；或向 Ultralytics 申请企业许可（闭源）

### LICENSE 文件

AGPL-3.0 全文请从 https://www.gnu.org/licenses/agpl-3.0.txt 复制保存为 `LICENSE`。

## 常见坑（本项目已踩过的）

- 追踪器文件名是 `bytetrack.yaml`（不是 `bytecode.yaml`，写错会报追踪器载不到）
- `config.yaml` 用 YAML 读进来，键名保持大小写（`cameras` / `congestion` / `pushInterval` 等）
- 摄像头打不开时：`--probe` 看是哪一路；代码自带 2 秒重试和断流重连
- RTSP 断流：`VideoCapture` 可能假死，代码内有重连
- 内存泄漏：`Mat` 和 `results` 不要长期持有引用（推理后即 `del`）
- 画面中文靠 Pillow + 系统中文字体（OpenCV 的 HERSHEY 字体只有英文）；Linux/Docker 记得装 `fonts-noto-cjk`，否则画面中文会变方块
- 画面标签在车辆密集时会互相压住：`config.yaml` 里把 `frameInterval` 调大（降帧率）不影响标签，但换成更高分辨率视频会明显改善可读性
- 自建大屏若要让浏览器直连边缘端 `http://<盒子IP>:8081`，页面与盒子需在同一可路由网段，且防火墙放行 8081
- 大屏卡片若显示「快照」而非「实时流」：说明浏览器连不到盒子 8081（防火墙/跨网段），或 `streamPort: 0`；看 http://127.0.0.1:8081/ 是否可打开
- 车牌/人脸隐私：政企项目需加隐私政策、数据本地化说明
- 堵车判定只作辅助参考，合同里写明免责条款
