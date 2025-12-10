# Crawler Service Dockerfile
FROM python:3.11-slim

# Install system dependencies for Playwright
RUN apt-get update && apt-get install -y \
    wget \
    gnupg \
    ca-certificates \
    fonts-liberation \
    libasound2 \
    libatk-bridge2.0-0 \
    libatk1.0-0 \
    libcups2 \
    libdbus-1-3 \
    libdrm2 \
    libgbm1 \
    libgtk-3-0 \
    libnspr4 \
    libnss3 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    libxkbcommon0 \
    libxrandr2 \
    xdg-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy shared modules
COPY shared/ /app/shared/

# Copy crawler service
COPY crawler/requirements.txt /app/crawler/
RUN pip install --no-cache-dir -r /app/crawler/requirements.txt

# Install Playwright browsers
RUN playwright install chromium

COPY crawler/ /app/crawler/

# Copy config
COPY config/ /app/config/

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV CONFIG_PATH=/app/config/default.yaml

# Run the service
WORKDIR /app/crawler
CMD ["python", "main.py"]
