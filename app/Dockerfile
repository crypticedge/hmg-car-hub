FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/
RUN pip install --no-cache-dir -r /tmp/requirements.txt && mkdir /data && chown 1000:1000 /data
WORKDIR /app
COPY car.py dogmode.py notify.py photos.py tripcheck.py security.py server.py carctl car.html setup.html security.html ./
USER 1000:1000
ENV DATA_DIR=/data PYTHONUNBUFFERED=1 FEED_HOST=0.0.0.0
EXPOSE 8082
CMD ["python", "server.py"]
