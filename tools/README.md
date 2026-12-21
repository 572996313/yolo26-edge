# 煤车（coal_truck）数据集与训练流程

> 完整实战记录（含本次实测数据、耗时、踩坑与验收清单）见
> [煤车检测实战手册.md](../docs/煤车检测实战手册.md)；本文只保留最短命令速查。
>
> 标注方案怎么选、怎么指导别人标、YOLO txt 与 COCO JSON 的区别，见
> [标注方案与数据格式.md](../docs/标注方案与数据格式.md)。

目标：在矿区门口 / 磅房 / 装车点场景，用自训的单类 YOLO26 模型识别并统计拉煤的车。
下面的命令都在 `yolo26-edge` 目录下运行（`.venv` 已建好，Python 3.11 + ultralytics 8.4.246）。

## 目录约定

```
datasets/coal_truck/
├── data.yaml          # 数据集描述（单类：0 = coal_truck）
├── raw/               # 抽帧得到的原始图片（待标注）
├── prelabel/          # prelabel.py 产物（图片 + txt 扁平存放，可打包上传 Roboflow）
├── images/{train,val}/
└── labels/{train,val}/
runs/detect/coal_truck/weights/best.pt   # 训练产物
```

## 网上素材采集（已执行）

素材来自可免费使用的公开源，工具已留在 `tools/` 里，可随时补数据：

```powershell
# Wikimedia Commons：按关键词搜索煤车/自卸车/矿卡图片（记录许可与来源到 raw/_sources_commons.json）
.venv\Scripts\python.exe tools\fetch_commons.py --limit 12

# Mixkit：下载卡车/矿场免费视频（720p，来源记录到 videos/_sources_mixkit.json）
.venv\Scripts\python.exe tools\fetch_mixkit.py

# 把预标注目录打成 Roboflow 上传用 zip
.venv\Scripts\python.exe tools\package_prelabel.py
```

当前已采集（筛选后）：

- `raw/`：45 张图 —— Wikimedia Commons 27 张（煤车/自卸车/矿用卡车照片）+ Mixkit 2 个矿场自卸车视频抽出的 18 帧
- `prelabel/`：45 张图 + 45 个同名 txt（41 张有框、4 张空标签，共 53 个框）
- `datasets/coal_truck/coal_truck_images.zip`：只有图片，先传到 Roboflow
- `datasets/coal_truck/coal_truck_prelabel_annotations.zip`：txt + `data.yaml`，作为标注上传
- `datasets/coal_truck/coal_truck_prelabel_bundle.zip`：图片 + txt + `data.yaml` 整包

许可注意：Commons 图片含 CC BY / CC BY-SA / CC0 / Public domain，署名信息见 `raw/_sources_commons.json`；
Mixkit 视频遵循 Mixkit License（不要单独再分发视频文件本身）。仅建议学习/非商用；
预标注来自 `vehicle_yolov8s.pt` 的 truck → `coal_truck`，**必须人工检查修正/补漏框**。

## 步骤

### 1. 抽帧（把视频变成图片）

素材可选 Roboflow Universe 现成数据集、Pexels/Pixabay/Mixkit 免费视频、自己拍摄的录像。非商用学习用途均可。

```powershell
# 单个视频，每秒抽 1 帧
.venv\Scripts\python.exe tools\extract_frames.py --source D:\videos\mine.mp4 --fps 1

# 整个目录，递归查找视频，每个视频最多取 100 张
.venv\Scripts\python.exe tools\extract_frames.py --source D:\videos --fps 1 --recursive --max-frames 100
```

默认输出到 `datasets/coal_truck/raw/`。数量建议 200~400 张，覆盖白天/夜间、远/近、车头/车尾/侧面、遮挡等情况。

### 2. （可选）预标注

用现有 `vehicle_yolov8s.pt` 把图里的 truck 预标成 `coal_truck`，省掉手工拉框的起步成本：

```powershell
.venv\Scripts\python.exe tools\prelabel.py
# 输出在 datasets/coal_truck/prelabel/，每张图一个同名 .txt（类别 0）
```

也可以在 Roboflow 里直接用 Auto-Label。**预标注结果必须人工检查修正**：漏检的煤车要补框，框歪的要调。

### 3. Roboflow 标注与导出

1. 新建项目，类型 **Object Detection**，类别只填 `coal_truck`。
2. 上传图片（或把 `prelabel/` 里的图片和 txt 一起打成 zip 以 YOLO 格式导入标注）。
3. 人工修正/补齐框；按 80/20 划分 `train / valid`。
4. Preprocessing 统一 resize 到 640；增强适度开亮度/对比度/模糊。
5. 导出 **YOLOv8 (txt)** 格式（YOLO11 同理），下载并解压 zip。

### 4. 整理并校验数据集

```powershell
# 方式 A：Roboflow 导出目录（自动识别 train/valid/images 结构）
.venv\Scripts\python.exe tools\split_dataset.py --export-dir D:\downloads\coal_truck.v1i.yolov8

# 方式 B：散装图片 + 标签目录（按 80/20 随机划分）
.venv\Scripts\python.exe tools\split_dataset.py --images-dir D:\imgs --labels-dir D:\labels
```

脚本会校验：标签是否 5 列合法、类别是否为 0、坐标是否归一化且在框内、图片与标签是否同名对应，
有问题会列出来并中止。校验通过后写入 `images/{train,val}`、`labels/{train,val}` 和 `data.yaml`。
重复导入时加 `--clean` 先清空旧划分。

### 5. 训练

```powershell
# 默认：yolo26n.pt + 50 轮 + imgsz 512 + batch 8，自动选 GPU/CPU
.venv\Scripts\python.exe tools\train_coal_truck.py

# 常用覆盖
.venv\Scripts\python.exe tools\train_coal_truck.py --epochs 100 --imgsz 640 --device cpu
# 有 GPU 的机器：--device 0
```

当前机器是 CPU 版 torch（2.16.0+cpu，无 CUDA），训练会比较慢，建议先用默认参数小规模试跑；
也可以把 `datasets/coal_truck` 传到有 GPU 的机器或免费云 GPU（Colab/Kaggle）上训练。

产物在 `runs/detect/coal_truck/weights/best.pt`（重名会自动变成 `coal_truck2`、`coal_truck3`）。
加 `--export-onnx` 可在训练后顺带导出 ONNX（当前 `.venv` 还没装 `onnx`/`onnxruntime`，需要先 `uv pip install -p .venv onnx onnxruntime`）。

### 6. 验证

```powershell
.venv\Scripts\python.exe -c "from ultralytics import YOLO; m=YOLO('runs/detect/coal_truck/weights/best.pt'); print(m.val(data='datasets/coal_truck/data.yaml', 512, device='cpu').results_dict)"
```

学习阶段关注：mAP50、召回率；再抽验证集图片肉眼检查漏检/误检。不够好优先补“错的那类场景”数据。

### 7. 接入边缘程序

```powershell
# 用煤车配置启动（模型权重、imgsz、vehicleClasses 已改好）
.venv\Scripts\python.exe edge_agent.py -c config.coal-truck.yaml
```

- `config.coal-truck.yaml` 的 `model.imgsz` 要和训练时 `--imgsz` 一致；
- `edge_agent.py` 的 `_CLASS_CN` 已加 `coal_truck -> 煤车`，画面标签会显示中文；
- 阈值（`conf`、`jamCount` 等）是按旧模型调的，换模型后请用 `/analyze` 大屏重新标定；
- 换权重需重启进程。

## 还没做的（下一步）

- **跨线累计计数**：现有程序只统计“当前帧 ROI 内车辆数”，要“过一辆算一辆”需要加跨线 + 唯一 ID 计数（基于现有 ByteTrack ID）。
- 空车/重车区分：先跑通单类后，再考虑扩成多类并重新标注。
