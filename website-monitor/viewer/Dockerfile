# Viewer Service Dockerfile
FROM python:3.11-slim

WORKDIR /app

# Copy shared modules
COPY shared/ /app/shared/

# Copy viewer service
COPY viewer/requirements.txt /app/viewer/
RUN pip install --no-cache-dir -r /app/viewer/requirements.txt

COPY viewer/ /app/viewer/

# Copy config
COPY config/ /app/config/

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV CONFIG_PATH=/app/config/default.yaml

# Run the service
WORKDIR /app/viewer
CMD ["python", "main.py"]
