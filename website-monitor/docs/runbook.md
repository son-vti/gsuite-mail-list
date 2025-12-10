# Website Monitor - Runbook

Tài liệu hướng dẫn vận hành và xử lý sự cố cho hệ thống Website Monitoring.

## Tổng quan vận hành

### Lịch crawl mặc định
- Chạy mỗi 6 giờ: 00:00, 06:00, 12:00, 18:00 (timezone: Asia/Ho_Chi_Minh)
- Có thể thay đổi trong Cloud Scheduler hoặc Terraform

### Giám sát hàng ngày
1. Kiểm tra dashboard Viewer để xem findings mới
2. Review các findings High/Critical
3. Kiểm tra Cloud Logging cho errors

## Kiểm tra sức khỏe hệ thống

### 1. Kiểm tra Cloud Run services

```bash
# Liệt kê services
gcloud run services list --region=asia-southeast1

# Kiểm tra logs
gcloud run services logs read crawler --region=asia-southeast1 --limit=50
gcloud run services logs read diff-scorer --region=asia-southeast1 --limit=50
gcloud run services logs read notifier --region=asia-southeast1 --limit=50
```

### 2. Kiểm tra Cloud Scheduler

```bash
# Xem job status
gcloud scheduler jobs describe crawl-trigger --location=asia-southeast1

# Xem lịch sử chạy
gcloud scheduler jobs list --location=asia-southeast1
```

### 3. Kiểm tra Pub/Sub

```bash
# Xem subscription backlog
gcloud pubsub subscriptions list

# Kiểm tra messages chưa xử lý
gcloud pubsub subscriptions pull diff-scorer-push --limit=10 --auto-ack=false
```

## Xử lý sự cố

### Sự cố: Crawler không chạy

**Triệu chứng**: Không có batch mới trong nhiều giờ

**Kiểm tra**:
```bash
# Kiểm tra Cloud Scheduler
gcloud scheduler jobs describe crawl-trigger --location=asia-southeast1

# Kiểm tra logs
gcloud run services logs read crawler --region=asia-southeast1 --limit=100 --format="table(timestamp,severity,textPayload)"
```

**Xử lý**:
1. Nếu scheduler job paused: `gcloud scheduler jobs resume crawl-trigger --location=asia-southeast1`
2. Nếu service lỗi: Kiểm tra logs và fix code/config
3. Chạy thủ công nếu cần: `curl -X POST https://crawler-xxx.run.app/crawl/run`

### Sự cố: Notifications không gửi

**Triệu chứng**: Có findings mới nhưng không nhận được thông báo

**Kiểm tra**:
```bash
# Kiểm tra notifier logs
gcloud run services logs read notifier --region=asia-southeast1 --limit=100

# Kiểm tra Pub/Sub subscription
gcloud pubsub subscriptions describe notifier-push
```

**Xử lý**:
1. Kiểm tra webhook URL trong Secret Manager
2. Verify subscription push config đúng
3. Test thủ công: `curl -X POST https://notifier-xxx.run.app/notify/test`

### Sự cố: Quá nhiều false positives

**Triệu chứng**: Nhiều findings không liên quan

**Xử lý**:
1. Review và adjust checklist rules trong `config/default.yaml`
2. Thêm exclude patterns cho URLs không cần giám sát
3. Điều chỉnh severity thresholds

### Sự cố: Crawl quá chậm

**Triệu chứng**: Batch mất quá nhiều thời gian

**Kiểm tra**:
```bash
# Xem batch details
curl https://crawler-xxx.run.app/crawl/status/BATCH_ID
```

**Xử lý**:
1. Tăng concurrency trong config (cẩn thận với rate limits)
2. Giảm delay_seconds nếu website cho phép
3. Thu hẹp scope nếu quá nhiều URLs

### Sự cố: Storage đầy

**Triệu chứng**: Lỗi khi lưu snapshots

**Xử lý**:
```bash
# Kiểm tra bucket size
gsutil du -s gs://YOUR_BUCKET/

# Xóa snapshots cũ thủ công (nếu cần)
gsutil -m rm -r gs://YOUR_BUCKET/snapshots/OLD_BATCH_ID/

# Điều chỉnh lifecycle rule trong Terraform
```

## Thao tác thường dùng

### Chạy crawl thủ công

```bash
# Với config mặc định
curl -X POST https://crawler-xxx.run.app/crawl/run \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  -H "Content-Type: application/json"

# Với config tùy chỉnh
curl -X POST https://crawler-xxx.run.app/crawl/run \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  -H "Content-Type: application/json" \
  -d '{"config_path": "gs://bucket/config/custom.yaml"}'
```

### Chạy diff-scoring thủ công

```bash
curl -X POST https://diff-scorer-xxx.run.app/diff-score/run \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  -H "Content-Type: application/json" \
  -d '{"batch_id": "20241210_0600"}'
```

### Gửi notification thủ công

```bash
curl -X POST https://notifier-xxx.run.app/notify/dispatch \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  -H "Content-Type: application/json" \
  -d '{"batch_id": "20241210_0600"}'
```

### Export findings

```bash
curl "https://viewer-xxx.run.app/api/export?batch_id=20241210_0600" \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  -o findings.csv
```

### Cập nhật config

```bash
# Upload config mới
gsutil cp config/default.yaml gs://YOUR_BUCKET/config/default.yaml

# Service sẽ load config mới ở lần chạy tiếp theo
```

### Scale services

```bash
# Tăng max instances
gcloud run services update crawler \
  --max-instances=10 \
  --region=asia-southeast1

# Tăng CPU/Memory
gcloud run services update crawler \
  --cpu=4 \
  --memory=4Gi \
  --region=asia-southeast1
```

## Monitoring & Alerting

### Cloud Logging queries

```
# Errors từ crawler
resource.type="cloud_run_revision"
resource.labels.service_name="crawler"
severity>=ERROR

# High severity findings
resource.type="cloud_run_revision"
jsonPayload.severity IN ("High", "Critical")

# Slow requests (> 30s)
resource.type="cloud_run_revision"
httpRequest.latency>"30s"
```

### Dashboards
- Cloud Run > Services > [service_name] > Metrics
- Cloud Logging > Logs Dashboard
- Viewer Web UI: https://viewer-xxx.run.app/

## Contacts

- On-call: ops-team@company.com
- Escalation: security-team@company.com
- Slack: #website-monitor-alerts
