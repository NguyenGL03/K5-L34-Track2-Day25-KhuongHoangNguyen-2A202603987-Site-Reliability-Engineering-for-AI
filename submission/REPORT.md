# Báo cáo Day 25: SRE cho dịch vụ LLM

Họ tên: Khương Hoàng Nguyên, MSSV: 2A202603987

Máy đo dùng Intel Core i7-11800H (8 lõi, 16 luồng), Windows 11 và Python 3.13.17.

Lượt starter nằm ở `results/before/`. `results/steps/` lưu các phép đo riêng từng thay đổi. `results/` chứa lượt chốt với policy và alert hiện tại.

## Phần A: SLI, SLO và baseline

**A1.** SLI khả dụng là số request HTTP 200 chia tổng số request. SLI độ trễ là p95 thời gian từ khi gateway nhận request đến token đầu tiên (TTFT) trên request thành công. TTFT đo thời gian chờ đến khi người dùng bắt đầu nhận phản hồi. TPOT đo thời gian trung bình giữa các token sau token đầu, phản ánh tốc độ sinh khi stream đã bắt đầu. `good_rate` bổ sung góc nhìn về tỷ lệ request vừa thành công vừa có TTFT ≤ 800 ms. SLO giữ p95 TTFT ≤ 800 ms và khả dụng ≥ 99% trong 30 ngày.

**A2.** Lọc HTTP 200 và sắp xếp `ttft_ms` từ [log baseline](../results/baseline.requests.jsonl). Với 137 mẫu, phần tử chỉ số `min(136, int(0.95 × 137)) = 130` (từ 0) là **218,6 ms**, khớp [baseline.json](../results/baseline.json). Lượt này có 137/137 HTTP 200 và p50 TPOT 8,51 ms. `correlation_id` trong log khớp `trace_id` trong [span baseline](../results/baseline.spans.jsonl) để nối thông tin model và token usage. Đây là phép đo ngắn để kiểm tra baseline. SLO khả dụng cần được theo dõi đủ 30 ngày.

**A3.** Error budget là 1% của 30 × 24 × 60 = 43.200 phút. Khi lưu lượng đều, nó tương đương **432 phút** lỗi toàn phần hay **129.600 request lỗi** ở 300 request/phút. Khi lưu lượng thay đổi, tính 1% trên tổng số request của cửa sổ.

## Phần B: Resilience dưới chaos

**B1.** Mỗi ô ghi tỷ lệ thành công / p95 TTFT (ms) / số lượt gọi provider trên mỗi request. Dấu `—` biểu thị kịch bản không có request thành công để tính p95.

| Thay đổi | `errors` | `outage` | `ratelimit` |
|---|---|---|---|
| [Starter](../results/before/chaos.json) | 76,81% / 168,0 / 1,000× | 0% / — / 1,000× | 85,19% / 205,4 / 1,000× |
| [Retry và backoff](../results/steps/retry/chaos.json) | 94,20% / 212,7 / 1,232× | 0% / — / 2,000× | 88,89% / 1.112,4 / 1,160× |
| [Thêm breaker](../results/steps/breaker/chaos.json) | 94,20% / 203,2 / 1,232× | 0% / — / 0,174× | 86,42% / 1.122,1 / 1,136× |
| [Thêm fallback](../results/steps/fallback/chaos.json) | 100% / 165,4 / 1,290× | 100% / 100,8 / 1,174× | 80,25% / 283,4 / 0,988× |
| [Policy cuối có admission control](../results/chaos.json) | 100% / 185,3 / 1,290× | 100% / 120,7 / 1,203× | 81,48% / 1.083,1 / 1,012× |

Breaker theo model mở sau bốn lỗi liên tiếp, đợi hai giây rồi cấp một probe half-open. Kết quả của request được nhận ở trạng thái cũ không quyết định kết quả probe. Gateway kiểm tra breaker một lần mỗi model, nên request đã vào vòng retry có thể tiếp tục. Ở `outage`, breaker giảm amplification từ 2,000× xuống 0,174× trước khi có fallback. Bật fallback phục hồi 69/69 request, với 81 lượt gọi provider ở lượt thêm fallback và 83 lượt gọi ở lượt chốt. Ở `errors`, 7,25% request thành công dùng model nhỏ. Theo dõi tỷ lệ này vì chất lượng trả lời có thể thay đổi. [Lượt thêm fallback](../results/steps/fallback/chaos.json) · [Kết quả chaos](../results/chaos.json)

**B2.** Thử tối đa hai lần mỗi model cho `500`, `502`, `503`, `504` vì có thể là lỗi tạm thời. Với `429`, chờ tối thiểu `retry-after` trước khi thử lại cùng model. Backoff mũ dùng full jitter với trần bước đầu 40 ms và giới hạn phần jitter ở 200 ms. `400` và `401` cần sửa request hoặc xác thực trước khi thử lại. Production cần xét tính idempotent và dừng retry khi đã phát token đến client để tránh trùng thao tác hoặc chi phí. Gateway lab có thể thử model dự phòng sau khi thoát vòng retry, kể cả sau `4xx`.

**B3.** Thử riêng retry làm `ratelimit.success_rate` tăng từ 85,19% lên 88,89%, nhưng p95 vượt 1,1 giây. Policy cuối giữ một lần retry có chờ để tái thử khi quota có thể hồi phục. Do hai model dùng chung quota theo key và breaker chỉ nhận kết quả đúng/sai, `429` liên tiếp có thể mở breaker trên cả hai model. Lượt chốt còn 66/81 HTTP 200, trong đó bốn request vượt 800 ms, p99 là **2.107,8 ms**, và 13 lỗi có `reason=breaker_open`. Kết quả này cho thấy cần deadline theo request để bỏ retry khi `retry-after` vượt phần TTFT còn lại, cùng phân loại `429` riêng trước khi dùng policy trong production. [Lượt retry](../results/steps/retry/chaos.json) · [Kết quả cuối](../results/chaos.json) · [Log ratelimit](../results/chaos-ratelimit.requests.jsonl)

## Phần C: Công bằng giữa tenant và load shedding

**C1.** Sáu slot với thời gian phục vụ xấp xỉ 0,39 giây cho khoảng 15 req/s (D2). Bucket nạp 10 token/giây cho mỗi tenant, đủ chỗ cho tải `shop` bình thường và giới hạn mức sử dụng duy trì của một tenant. Burst 12 chứa một cụm request ngắn khi bucket còn đầy. Ngưỡng 12 in-flight tương đương khoảng sáu slot đang chạy và một nhóm chờ. Gateway đọc rồi tăng in-flight ở hai bước, nên số thực tế có thể vượt ngưỡng tức thời khi nhiều thread đến đồng thời.

**C2.** `shop.good_rate` tăng từ **11,11%** lên **94,44%** và p95 TTFT giảm từ **9.962,7 ms** xuống **354,9 ms**. Lượt chỉ bật bucket đạt 97,22% good và p95 650,8 ms cho `shop`. Thêm shedding đổi một phần tỷ lệ thành công lấy độ trễ thấp hơn khi có hàng đợi. `noisy.good_rate` tăng từ 5,57% lên 34,75%. Lượt cuối có 194 lỗi `429 tenant_rate_limit` của `noisy` và bảy lỗi `503 shed` (hai `shop`, năm `noisy`), với `total_ms` làm tròn về 0,0 ms cho cả bảy. Từ chối sớm giữ chỗ cho request còn cơ hội đạt TTFT. [Starter](../results/before/fairness.json) · [Chỉ bucket](../results/steps/bucket/fairness.json) · [Lượt cuối](../results/fairness.json) · [Log fairness](../results/fairness.requests.jsonl)

**C3.** Ba gateway giữ bucket riêng có thể cấp gấp ba rate/burst khi tải một tenant trải đều cả ba. Đặt bucket theo tenant trong Redis và dùng Lua để nạp, kiểm tra và trừ token nguyên tử. Với LLM, tính chi phí theo token đầu vào và ngân sách đầu ra, rồi đối soát lượng đầu ra thực dùng sau stream.

## Phần D: Capacity, đầu gối, Little's law

**D1.** Tải Poisson open-loop tiếp tục đến theo lịch kể cả khi server chậm. Bảng ghi request tốt/giây từ [ramp trước](../results/before/ramp.csv) và [ramp sau](../results/ramp.csv).

| Offered req/s | Starter | Policy cuối |
|---:|---:|---:|
| 4 | 3,50 | 3,50 |
| 8 | 6,33 | 6,33 |
| 12 | 11,83 | 11,83 |
| 16 | 17,33 | 16,83 |
| 20 | 7,33 | 16,33 |
| 24 | 8,83 | 16,83 |
| 28 | 3,00 | 16,67 |

Bậc đầu có `good_rate` dưới 99% là 20 req/s ở starter và 16 req/s ở lượt cuối. Policy chấp nhận giảm availability khi quá tải để giữ TTFT cho request được nhận. Ở bậc 28, p95 TTFT giảm từ 5.011,2 xuống 500,3 ms. Goodput đạt 16,67/16,83, tức **99,05%** đỉnh của lượt cuối. Bậc đầu trượt SLO và bậc đạt đỉnh goodput đo hai điều khác nhau. [Meta trước](../results/before/ramp_meta.json) · [Meta sau](../results/ramp_meta.json)

**D2.** Lấy trung vị `total_ms` của 137 HTTP 200 ở baseline là **396,8 ms** làm xấp xỉ `W`. Dùng `L = 6` slot và `W ≈ 0,3968 s` cho `λ ≈ 6 / 0,3968 = 15,12 req/s`, gần đỉnh goodput đo được 16,83 req/s. `total_ms` có overhead gateway và có thể gồm thời gian chờ. Harness còn tính request đến trong bậc và hoàn tất sau cửa sổ gửi tải, nên bậc sáu giây có thể cho giá trị khác công suất ổn định. [Log baseline](../results/baseline.requests.jsonl) · [Ramp meta](../results/ramp_meta.json)

**D3.** Lấy 10 req/s làm mục tiêu mỗi cặp gateway–provider, thấp hơn bậc 12 req/s offered đạt SLO và khoảng hai phần ba công suất theo Little. Dự kiến **sáu cặp hoạt động** cho 60 req/s, hoặc bảy nếu vẫn phải giữ 60 req/s khi mất một cặp. Giả định chia tải đều, workload tương đương về độ dài prompt/output, quota tenant/provider đủ cho tổng tải và mỗi provider có sáu slot riêng. Số gateway trên là theo mô hình ghép cặp. Đổi tỷ lệ gateway/provider cần benchmark riêng từng tầng. [Ramp sau](../results/ramp.csv)

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Burn rate bằng tỷ lệ lỗi chia cho error budget 1%. Hai cửa sổ phải cùng vượt ngưỡng thì rule mới kích hoạt. Tỷ lệ ngân sách ở đúng ngưỡng là `burn_rate × cửa sổ dài / 43.200 phút`, giả định lưu lượng đều.

| Rule | Dài / ngắn | Burn rate | Ngân sách ở ngưỡng | Kết quả replay |
|---|---:|---:|---:|---|
| `page-fast` | 60 / 5 phút | 14,4× | 2% | `fast_burn` page sau 34 phút |
| `page-slow` | 360 / 30 phút | 6× | 5% | `slow_burn` page sau 273 phút |
| `ticket-chronic` | 4.320 / 360 phút | 1× | 10% | `chronic` có ticket sau 2.200 phút và không page |

`blip` không bị page và `noise_pages` bằng 0. Ngân sách thực tế của sự cố trong replay tính theo tổng request cả tháng và trừ lỗi nền, nên có thể khác phần trăm ở đúng ngưỡng. [Replay 30 ngày](../results/alerts.json)

**E2. Runbook cho `page-fast`**

1. Nhận page và mở kênh sự cố. Xác nhận burn vượt ngưỡng ở cả hai cửa sổ, xem volume, tỷ lệ HTTP 200 và p95 TTFT theo tenant/model để biết phạm vi ảnh hưởng.
2. Xem `status`, `reason`, `tenant`, `model`, `fallback` và `attempts`. `tenant_rate_limit` chỉ ra quota tenant, `provider_429` chỉ ra quota upstream, `shed` chỉ ra admission control và `breaker_open` chỉ ra breaker đang chặn một model. So `provider_calls / requests`, `ttft_ms`, `tpot_ms` và `total_ms`. Tra span bằng `correlation_id` để kiểm tra model và token usage. Kiểm tra provider riêng vì `/readyz` của gateway chỉ phản ánh việc gateway có đang draining. [Log chaos](../results/chaos-outage.requests.jsonl) · [Log fairness](../results/fairness.requests.jsonl)
3. Nếu lỗi tập trung ở model chính, xác nhận model dự phòng còn đủ tải rồi dùng fallback. Nếu amplification tiếp tục tăng, giảm số lần retry. Nếu một tenant chiếm tải, siết quota tenant đó và xem lại tỷ lệ tốt của các tenant khác cùng số `503 shed`. Nếu sự cố trùng thời điểm deploy và có bản ổn định để khôi phục, rollback. Ghi lại thời điểm và tác động của từng thao tác.
4. Escalate cho nhóm provider khi cả hai model lỗi hoặc burn chưa hạ sau một cửa sổ ngắn kể từ khi giảm thiểu. Điều phối sự cố nếu nhiều tenant vẫn bị ảnh hưởng. Đóng khi lỗi và TTFT về mục tiêu, page đã ngừng và chỉ số ổn định trong hai cửa sổ ngắn. Ghi budget đã dùng, thay đổi tạm thời và người phụ trách theo dõi.

**E3. Postmortem mô phỏng `fast_burn`**

- **Tác động.** Lỗi kéo dài 60 phút với tỷ lệ lỗi cấu hình 25%. Replay ghi nhận tiêu **4,66% ngân sách tháng** sau khi trừ lỗi nền. Timeline không có dữ liệu chia theo tenant. [Replay](../results/alerts.json)
- **Timeline.** Lỗi bắt đầu ở phút 7.800, page ở phút 7.834 và đoạn bơm lỗi kết thúc ở phút 7.860. Hai mốc sau được suy từ độ trễ page và thời lượng sự cố. [Replay](../results/alerts.json)
- **Giả thuyết nguyên nhân.** Công suất upstream giảm đột ngột và retry làm tăng lượng gọi vào tài nguyên đang nghẽn. Để xác nhận ngoài replay cần đối chiếu số call, status và trace theo model.
- **Điểm tốt và điều cần cải thiện.** Rule mới phân biệt được burst ngắn và sự cố kéo dài. Page nhanh vẫn cần 34 phút để tích lũy đủ dữ liệu cửa sổ dài. Tín hiệu saturation và fallback theo model có thể giúp chẩn đoán sớm hơn. [Replay](../results/alerts.json)
- **Hành động.** Nhóm Gateway bổ sung dashboard amplification, reason và fallback theo model trong một tuần. Nhóm Provider diễn tập mất công suất và kiểm tra tải fallback trong hai tuần. SRE phát lại cả tháng sau mọi thay đổi rule và kiểm tra độ trễ phát hiện cùng số page nhiễu.

## Ghi chú dùng AI

Codex đã triển khai policy, cấu hình cảnh báo, chạy benchmark và soạn báo cáo. Số đo được kiểm chứng bằng cách tính lại p95 từ JSONL, chạy chaos theo từng thay đổi, đối chiếu ramp trước/sau và phát lại burn rate trong 30 ngày. Các kết quả gốc được liên kết ở từng mục.