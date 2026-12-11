# Observability cho AI Agent với OpenTelemetry và Jaeger

## Chạy và tự kiểm tra

Từ thư mục gốc của repo, chạy các lệnh sau với Docker Engine và Docker Compose v2.

```sh
cd assignments/otel-jaeger/submission
docker compose up -d --build
curl -fsS http://localhost:8000/health
cd ..
python -X utf8 check_assignment.py
```

Agent nghe ở `http://localhost:8000`. Mở [Jaeger](http://localhost:16686) để tìm trace hoặc xem Monitor và [Prometheus](http://localhost:9090) để truy vấn metrics. Các cổng host chỉ bind vào loopback.

Lượt kiểm tra với 27 request đạt **67/67 điểm tự động** và **10/10 điểm gợi ý**. Rubric dành 23 điểm cho phần chấm tay.

## Luồng request và telemetry

```text
Client ── POST /chat ──► ai-agent-service ── POST /weather ──► weather-tool-service
                               │                    W3C traceparent
                               └── gọi mock LLM trong tiến trình

ai-agent-service ────┐
                     ├── OTLP/HTTP ──► OTel Collector ── OTLP/gRPC ──► Jaeger
weather-tool-service ┘                      │                             │
                                      spanmetrics                         │ truy vấn RED
                                            │                             ▼
                                      /metrics ◄──── scrape ─────── Prometheus
```

Agent giữ trace ID từ `traceparent` gửi vào. Mỗi lần gọi HTTP tạo một span CLIENT riêng và inject context của span đó để tool tạo span SERVER con. Sampler `parentbased_traceidratio` dùng tỷ lệ 1,0 cho trace mới và giữ quyết định sampling của parent. Cả hai service lấy `OTEL_SERVICE_NAME`, địa chỉ exporter và sampler từ biến môi trường trong Compose.

## API và tình huống lỗi

Gửi `POST /chat` với body `{"query":"Thời tiết Hà Nội?","fault":null}`. `fault` nhận các giá trị trong bảng dưới đây.

| `fault` | HTTP | Dấu hiệu trong trace |
|---|---:|---|
| `null` | 200 | Span SERVER của tool nằm dưới span CLIENT của agent. Span mock LLM có model và token usage. |
| `tool_error` | 503 | Ba lần gọi tool đều trả 500. Hai span CLIENT retry có `http.request.resend_count` bằng 1 và 2. |
| `tool_timeout` | 504 | Agent ngừng đợi sau 0,5 giây và ghi exception trên span CLIENT. Tool mô phỏng độ trễ 1,25 giây. |
| `llm_error` | 502 | Tool thành công, sau đó span mock LLM có status ERROR và exception event. |

Retry áp dụng cho HTTP 5xx của tool, với exponential backoff và full jitter, giới hạn ở ba lần gọi. Span chỉ ghi metadata có cấu trúc và số token ước lượng. Query, nội dung câu trả lời và header chứa dữ liệu người dùng không được ghi vào telemetry.

## Ảnh Jaeger

### Trace bình thường

![Trace xuyên agent và weather tool](screenshots/trace-normal.png)

### Trace lỗi và retry

![Trace lỗi có ba lần gọi weather tool và span ERROR](screenshots/trace-error.png)

### Monitor của ai-agent-service

![Biểu đồ request rate, error rate và latency trên Jaeger](screenshots/monitor.png)

Ảnh ghi nhận `POST /chat` có **33% error rate** trong cửa sổ đã chọn sau khi chạy tải mô phỏng trộn request bình thường và request lỗi. Để tái hiện, chạy script tự kiểm, chọn `ai-agent-service` trên tab Monitor và dùng cửa sổ bao gồm thời điểm gửi request. Collector flush metrics và Prometheus scrape mỗi 2 giây. Đồ thị có thể cần thêm thời gian để tính rate từ các mẫu liên tiếp.

Khi xong, chạy `docker compose down` trong thư mục chứa Compose. Trace nằm trong bộ nhớ của Jaeger và mất khi container bị dừng.

## Tài liệu tham chiếu

- [OpenTelemetry HTTP span conventions](https://opentelemetry.io/docs/specs/semconv/http/http-spans/)
- [OpenTelemetry GenAI conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/)
- [OpenTelemetry Python sampling](https://opentelemetry-python.readthedocs.io/en/stable/sdk/trace.sampling.html)
- [Jaeger 2.11 Service Performance Monitoring](https://www.jaegertracing.io/docs/2.11/architecture/spm/)
