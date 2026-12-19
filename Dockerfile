FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
RUN useradd --create-home --uid 10001 ilmdosh
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
USER ilmdosh

# Copies of the database. The version of the client is the version of the server.
FROM app AS backup
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o ilmdosh -g ilmdosh -m 700 /backups
USER ilmdosh

# LibreOffice finds pages and makes PDF; Liberation has the metrics of Times New Roman.
FROM python:3.12-slim AS office
RUN apt-get update \
    && apt-get install -y --no-install-recommends libreoffice-writer-nogui fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
RUN useradd --create-home --uid 10001 ilmdosh
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# The only image that opens files of students.
FROM office AS engine
COPY . .
USER ilmdosh

FROM office AS test
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY . .
USER ilmdosh
