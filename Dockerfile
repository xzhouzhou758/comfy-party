FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    COMFYPARTY_HOST=0.0.0.0 \
    COMFYPARTY_PORT=18288 \
    COMFYPARTY_DATA_DIR=/app/data

COPY hub/requirements.txt /app/hub/requirements.txt
RUN pip install --no-cache-dir -r /app/hub/requirements.txt

COPY hub /app/hub
COPY worker /app/worker
COPY web /app/web

RUN mkdir -p /app/data
EXPOSE 18288

CMD ["python", "hub/app.py"]
