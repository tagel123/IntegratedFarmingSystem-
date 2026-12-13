# Root Dockerfile (same as deploy/render/Dockerfile) so Render web services find it by default.
# Dashboard + API in one container; data are SYNTHETIC, irrigation is SIMULATED.
FROM node:22-alpine AS web
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libexpat1 postgresql-client gzip \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install -r requirements.txt
COPY backend/ /app/
COPY database/ /app/database/
COPY data/ /data/
COPY --from=web /src/dist /app/static
COPY deploy/render/start.sh /app/start.sh
ENV DATA_DIR=/data RUNTIME_DIR=/app/runtime FRONTEND_DIST=/app/static
EXPOSE 10000
CMD ["/app/start.sh"]
