FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data HF_HOME=/models IMAGEIO_FFMPEG_EXE=/usr/bin/ffmpeg
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 fonts-dejavu-core fonts-noto-core ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements-web.txt requirements-studio.txt ./
RUN pip install --no-cache-dir -r requirements-studio.txt
RUN useradd --create-home --uid 10001 shortlist && mkdir /data /models && chown shortlist:shortlist /data /models
COPY --chown=shortlist:shortlist engine.py .
COPY --chown=shortlist:shortlist service service
COPY --chown=shortlist:shortlist web web
COPY --chown=shortlist:shortlist vendor/peakcut vendor/peakcut
USER shortlist
EXPOSE 8080
CMD ["uvicorn", "service.gateway:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--workers", "1", "--no-access-log"]
