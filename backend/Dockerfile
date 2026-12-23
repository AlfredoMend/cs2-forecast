FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv/backend
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cs2ml cs2ml
RUN useradd --create-home app && mkdir -p /srv/data && chown app /srv/data
USER app
ENV CS2_DATA_DIR=/srv/data PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn cs2ml.api:app --host 0.0.0.0 --port ${PORT}"]
