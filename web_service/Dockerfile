FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1

WORKDIR /app

# 先装依赖，利用镜像层缓存
COPY week10_service/requirements.txt ./week10_service/requirements.txt
RUN pip install --no-cache-dir -r week10_service/requirements.txt

# 只复制运行需要的东西（不要把 env/ 打进去）
COPY week03_react_agent ./week03_react_agent
COPY week04_rag ./week04_rag
COPY week05_memory ./week05_memory
COPY week09_observability ./week09_observability
COPY week10_service ./week10_service

WORKDIR /app/week10_service

EXPOSE 8000

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]