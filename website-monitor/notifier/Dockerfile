# Notifier Service Dockerfile
FROM python:3.11-slim

WORKDIR /app

# Copy shared modules
COPY shared/ /app/shared/

# Copy notifier service
COPY notifier/requirements.txt /app/notifier/
RUN pip install --no-cache-dir -r /app/notifier/requirements.txt

COPY notifier/ /app/notifier/

# Copy config
COPY config/ /app/config/

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV CONFIG_PATH=/app/config/default.yaml

# Run the service
WORKDIR /app/notifier
CMD ["python", "main.py"]
