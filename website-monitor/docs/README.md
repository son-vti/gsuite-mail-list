# Website Monitoring System

Hệ thống giám sát website tự động phát hiện thay đổi nội dung, đánh giá rủi ro bảo mật/truyền thông, và gửi thông báo cho quản lý.

## Tổng quan

### Mục tiêu
- Phát hiện kịp thời mọi thay đổi nội dung trên website công ty
- Tự động đánh giá rủi ro bảo mật/truyền thông theo checklist
- Thông báo và cảnh báo cho quản lý

### Kiến trúc

```
┌──────────────────┐     ┌──────────────────┐     ┌──────────────────┐
│  Cloud Scheduler │────▶│  Crawler Service │────▶│  Cloud Storage   │
└──────────────────┘     └────────┬─────────┘     │  (Snapshots)     │
                                  │               └──────────────────┘
                                  │ Pub/Sub
                                  ▼
                         ┌──────────────────┐
                         │  Diff & Scoring  │────▶ Firestore
                         │     Service      │      (URLs, Findings)
                         └────────┬─────────┘
                                  │ Pub/Sub
                                  ▼
                         ┌──────────────────┐     ┌──────────────────┐
                         │ Notifier Service │────▶│  Google Chat     │
                         └──────────────────┘     │  Slack / Email   │
                                                  └──────────────────┘
                         ┌──────────────────┐
                         │  Viewer Web UI   │◀──── Reviewers
                         └──────────────────┘
```

## Cấu trúc thư mục

```
website-monitor/
├── crawler/           # Cloud Run Service A - Web Crawler
├── diff-scorer/       # Cloud Run Service B - Diff & Scoring
├── notifier/          # Cloud Run Service C - Notifications
├── viewer/            # Cloud Run - Web UI for reviewing
├── shared/            # Shared Python modules
├── config/            # Configuration files
├── terraform/         # Infrastructure as Code
└── docs/              # Documentation
```

## Triển khai

### Yêu cầu
- GCP Project với các API đã bật
- Terraform >= 1.0
- Docker
- Python 3.11+

### Bước 1: Cấu hình Terraform

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Chỉnh sửa terraform.tfvars với project ID của bạn
```

### Bước 2: Triển khai hạ tầng

```bash
terraform init
terraform plan
terraform apply
```

### Bước 3: Build và deploy services

```bash
# Build images
cd ..
gcloud builds submit --config cloudbuild.yaml

# Hoặc build từng service
docker build -t crawler ./crawler
docker build -t diff-scorer ./diff-scorer
docker build -t notifier ./notifier
docker build -t viewer ./viewer
```

### Bước 4: Cấu hình secrets

```bash
# Google Chat webhook
echo "YOUR_WEBHOOK_URL" | gcloud secrets versions add chat_webhook --data-file=-

# OpenAI API key (nếu dùng AI evaluation)
echo "sk-..." | gcloud secrets versions add openai-api-key --data-file=-
```

### Bước 5: Upload config

```bash
gsutil cp config/default.yaml gs://YOUR_BUCKET/config/default.yaml
```

## Cấu hình

Xem file `config/default.yaml` để cấu hình:
- Seeds và scope crawl
- Include/exclude patterns
- Checklist rules
- Notification channels
- Thresholds

## API Endpoints

### Crawler Service
- `POST /crawl/run` - Chạy crawl batch
- `GET /crawl/status/{batch_id}` - Lấy trạng thái batch
- `GET /crawl/batches` - Liệt kê batches

### Diff-Scorer Service
- `POST /diff-score/run` - Chạy diff/scoring cho batch
- `POST /diff-score/single` - Diff/score một URL

### Notifier Service
- `POST /notify/dispatch` - Gửi thông báo
- `POST /notify/test` - Test notification channel

### Viewer
- `/` - Dashboard
- `/findings` - Danh sách findings
- `/findings/{id}` - Chi tiết finding
- `/batches` - Danh sách batches
- `/api/export` - Export CSV

## Monitoring

### Metrics
- `pages_fetched` - Số trang đã crawl
- `pages_changed` - Số trang thay đổi
- `findings_created` - Số findings tạo ra
- `error_rate` - Tỷ lệ lỗi

### Alerts
- Crawler errors > 5 trong 5 phút
- High severity findings detected

## Runbook

Xem `docs/runbook.md` để xử lý sự cố.
