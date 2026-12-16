FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DATA_DIR=/data
WORKDIR /srv
# ffmpeg converts audio and video files uploaded on the dashboard (only the sound is kept).
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY tools ./tools

RUN useradd --uid 1000 --create-home gravador && mkdir -p /data && chown gravador /data
USER gravador
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
