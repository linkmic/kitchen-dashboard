# Playwright's image already has Chromium and its system libraries for rendering the frame.
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble

RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-inter tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY config.example.yaml ./

ENV TZ=Europe/Oslo PYTHONUNBUFFERED=1 DATA_DIR=/srv/data CONFIG_FILE=/srv/config.yaml
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
