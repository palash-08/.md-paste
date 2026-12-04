FROM python:3.12-alpine

WORKDIR /app

COPY app.py ./
COPY mdpaste ./mdpaste
COPY static ./static

ENV HOST=0.0.0.0 \
    PORT=8080 \
    DATA_DIR=/data

VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python3 -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"SERVER_PORT\") or os.environ.get(\"PORT\", 8080)}/api/health')" || exit 1

CMD ["python3", "app.py"]
