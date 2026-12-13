FROM python:3.12-slim

WORKDIR /app

RUN groupadd --gid 1000 webnav && useradd --uid 1000 --gid webnav --no-create-home webnav \
    && install -d -o webnav -g webnav /data

COPY server.py newtab.html admin.html ./
COPY css ./css
COPY js ./js
COPY icons ./icons
COPY default_icons ./default_icons

ENV WEBNAV_DATA_DIR=/data PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

USER webnav

VOLUME ["/data"]

EXPOSE 19792

CMD ["python3", "/app/server.py", "--host", "0.0.0.0", "--port", "19792", "--data-dir", "/data"]
