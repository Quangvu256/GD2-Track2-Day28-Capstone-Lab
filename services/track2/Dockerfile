FROM python:3.12-slim
WORKDIR /app
COPY services/track2/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/track2/day28 ./day28
USER 65534:65534
