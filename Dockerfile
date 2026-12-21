# 边缘程序容器化（可选）。注意：路线A要求盒子侧源码公开。
FROM python:3.10-slim

# OpenCV 运行依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 默认启动；生产可用 docker-compose 挂载 config.yaml
CMD ["python", "edge_agent.py"]
