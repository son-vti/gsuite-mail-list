# Diff & Scoring Service Dockerfile
FROM python:3.11-slim

WORKDIR /app

# Copy shared modules
COPY shared/ /app/shared/

# Copy diff-scorer service
COPY diff-scorer/requirements.txt /app/diff-scorer/
RUN pip install --no-cache-dir -r /app/diff-scorer/requirements.txt

COPY diff-scorer/ /app/diff-scorer/

# Copy config
COPY config/ /app/config/

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV CONFIG_PATH=/app/config/default.yaml

# Run the service
WORKDIR /app/diff-scorer
CMD ["python", "main.py"]
