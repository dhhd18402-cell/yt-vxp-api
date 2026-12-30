FROM node:22-bookworm-slim AS potbuild
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch 2.0.2 https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /opt/bgutil
WORKDIR /opt/bgutil/server
RUN npm ci && npx tsc

FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Node runtime + bgutil PO-token provider for yt-dlp EJS/BotGuard challenges
COPY --from=potbuild /usr/local/bin/node /usr/local/bin/node
COPY --from=potbuild /opt/bgutil/server /opt/bgutil/server

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .

# Render routes external HTTPS traffic to port 8080
EXPOSE 8080
CMD ["sh", "-c", "node /opt/bgutil/server/build/main.js --port 4416 & exec uvicorn app:app --host 0.0.0.0 --port 8080 --http h11"]
