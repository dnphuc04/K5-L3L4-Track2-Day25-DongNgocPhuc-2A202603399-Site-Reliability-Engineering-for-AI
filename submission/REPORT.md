# Báo cáo Day 25 · SRE cho dịch vụ LLM

**Họ tên**: Đồng Ngọc Phúc · **MSSV** 2A202603399

**Máy đo**: AMD Ryzen 7 H 255, 8 lõi và 16 luồng, Windows 11 Home, Python 3.14.6.

## Phần A · SLI, SLO và baseline

**A1.** SLI availability là số request HTTP 200 chia cho tổng request. SLI latency là p95 TTFT của các request thành công. TTFT đo từ lúc gateway nhận request tới token đầu, gồm cả thời gian xếp hàng và retry. TPOT đo trung bình thời gian giữa các token sau token đầu, phản ánh tốc độ stream. Một response có thể bắt đầu chậm rồi stream nhanh. Theo dõi thêm `good_rate` (HTTP 200 và TTFT ≤ 800 ms trên tổng số request) để thấy cả phần request lỗi bị loại khỏi p95. SLO trong 30 ngày là availability ≥ 99% và p95 TTFT ≤ 800 ms. SLA là cam kết với khách hàng, có thể kèm chế tài.

**A2.** Từ [JSONL baseline](../results/baseline.requests.jsonl), lọc HTTP 200, sắp xếp TTFT tăng dần và lấy phần tử chỉ số `min(n - 1, int(0.95 * n))` (đếm từ 0), đúng quy ước của harness. Có 137/137 request thành công. TTFT tại chỉ số 130 là 182,1 ms, khớp `ttft_ms.p95`. Availability 100%, p95 TPOT 8,51 ms/token. Baseline đạt cả hai ngưỡng. [Tổng hợp baseline](../results/baseline.json)

```python
import json
from pathlib import Path

records = map(json.loads, Path("results/baseline.requests.jsonl").read_text(
    encoding="utf-8").splitlines())
ttft = sorted(row["ttft_ms"] for row in records if row["status"] == 200)
print(len(ttft), ttft[min(len(ttft) - 1, int(0.95 * len(ttft)))])
```

**A3.** SLO 99% cho phép lỗi 1%. Với 30 × 24 × 60 = 43.200 phút, budget tương đương 432 phút mất dịch vụ hoàn toàn nếu lưu lượng đều. Với 300 request/phút, tổng là 12.960.000 request và budget là 129.600 request lỗi. [SLO dùng trong phép đo](../results/baseline.json)

## Phần B · Resilience dưới chaos

**B1.** Mỗi ô ghi success (%) / p95 TTFT (ms) / amplification (lượt gọi provider trên mỗi request). Dấu — biểu thị không có HTTP 200 để tính TTFT.

| Thay đổi tích lũy | errors | outage | ratelimit |
|---|---:|---:|---:|
| [Starter](../results/before/chaos.json) | 76,81% / 163,4 / 1,0× | 0% / — / 1,0× | 85,19% / 179,1 / 1,0× |
| [Retry lỗi tạm thời, full jitter và timeout](../results/retry/chaos.json) | 94,2% / 223,4 / 1,232× | 0% / — / 2,0× | 85,19% / 179,6 / 1,0× |
| [Thêm fallback](../results/fallback/chaos.json) | 100% / 180,6 / 1,29× | 100% / 148,6 / 3,0× | 85,19% / 183,2 / 1,16× |
| [Thêm circuit breaker](../results/breaker/chaos.json) | 100% / 190,8 / 1,29× | 100% / 139,1 / 1,319× | 85,19% / 175,6 / 1,148× |
| [Thêm token bucket và shedding, bản cuối](../results/chaos.json) | 100% / 206,9 / 1,29× | 100% / 124,9 / 1,319× | 85,19% / 201,0 / 1,074× |

Backoff dùng full jitter với khoảng 0–50 ms cho lần retry đầu. Giới hạn hai lượt gọi mỗi model cho lỗi thoáng qua thêm một cơ hội phục hồi. Timeout socket 2 s giới hạn thời gian giữ tài nguyên khi một thao tác mạng bị treo. Breaker riêng mỗi model mở sau 5 lần gọi lỗi liên tiếp. Ngưỡng này tránh mở vì một lỗi đơn lẻ. Sau 1 s, breaker cho một request thăm dò, đóng khi thành công hoặc mở lại khi thất bại. Gateway kiểm breaker trước vòng retry của mỗi model, nên request đã qua cửa vẫn có thể hoàn tất lượt retry. Fallback dùng model nhỏ khi model chính thất bại hoặc breaker mở. Kết quả outage cho thấy fallback khôi phục availability, còn breaker hạ amplification nhờ bỏ qua model đang lỗi.

**B2.** Retry 502, 503 và 504 vì lỗi upstream, quá tải ngắn hoặc timeout có thể hết ở lần sau. Dừng retry cùng model với 400/401 vì payload hoặc quyền cần được sửa, và với 429 vì quota cần thời gian hồi. Gateway vẫn có thể thử fallback sau khi dừng retry cùng model. Production cần idempotency key nếu request có tác dụng phụ, và khi đã gửi token cho client cần xử lý stream dở thay vì tự phát lại cả request.

**B3.** Với retry 429 có chờ, success là 87,65%, good_rate 79,01%, p95 TTFT 1135,5 ms, p99 TTFT 2065,3 ms và amplification 1,284×. Bản cuối đạt success 85,19%, good_rate 85,19%, p95 TTFT 201,0 ms và amplification 1,074×. Quota đầu vào trong mock dùng chung theo key giữa hai model. Chờ đúng `retry-after` tránh retry sớm nhưng một lần ngủ 1 s đã vượt mục tiêu TTFT 800 ms trước cả khi provider bắt đầu sinh token. Trong lần đo này, retry có chờ cứu thêm một số HTTP 200 nhưng làm giảm tỷ lệ request thành công đúng hạn. Policy cuối ưu tiên trả sớm để client có thể thử lại sau, giảm thời gian giữ chỗ ở gateway. Giới hạn retry theo deadline và chỉ fallback nếu có quota độc lập là hướng cho production. [Lượt đo cuối](../results/chaos.json) · [Thử retry 429 có chờ](../results/retry-after/chaos.json)

## Phần C · Công bằng giữa tenant và load shedding

**C1.** Công suất provider xấp xỉ 6 slot chia cho thời gian phục vụ trung bình (tính ở D2). Chọn refill 10 request/s mỗi tenant, chừa khoảng 5 request/s cho tenant thứ hai trong bài fairness. Burst 12 token cho phép dồn ngắn ở tải bình thường, còn tenant gửi vượt mức lâu chỉ được nhận khoảng 10 request/s sau khi cạn burst. Gateway cắt ở 12 request đang xử lý, gồm 6 slot provider và dư địa cho khoảng 6 request trong hàng đợi hoặc đang retry. Hook dùng số in-flight hiện tại vì p95 gần nhất là tín hiệu trễ và chỉ chứa request thành công. Gateway đọc in-flight rồi tăng ở hai vùng khóa riêng, nên đây là giới hạn gần đúng của harness.

**C2.** `shop` có good_rate từ 11,11% thành 94,44% và p95 TTFT từ 9954,2 còn 352,8 ms. `noisy` có good_rate từ 5,9% thành 34,75% và p95 TTFT từ 9908,1 còn 462,8 ms. Lượt cuối có 7 phản hồi 503 và 194 phản hồi 429. 429 do bucket hết token và 503 do shedding đều kết thúc trước khi gọi provider. 503 sớm giúp người dùng nhận phản hồi nhanh và tránh để request quá tải chiếm slot chờ tới lúc quá hạn. Đánh đổi thể hiện ở success của `noisy` giảm, còn tỷ lệ nhận được response đúng hạn của `shop` tăng. [Starter](../results/before/fairness.json) · [Lượt đo cuối](../results/fairness.json)

**C3.** Với 3 replica, 3 bucket độc lập có thể cấp tổng cộng 3 lần quota nếu tenant trải request qua cả ba. Dùng Redis key theo tenant và Lua nguyên tử để đọc thời gian/trạng thái, refill, trừ quota rồi lưu cùng TTL trong một lần. Tính phí theo input token thực tế, dự trữ phần output theo giới hạn sinh và đối soát phần đã dùng khi stream kết thúc. Tách quota theo tenant khỏi giới hạn concurrency của model.

## Phần D · Capacity, đầu gối và định luật Little

**D1.** Harness gọi đầu gối SLO là bậc offered đầu tiên có `good_rate < 0,99`. Bậc đó là 20 req/s ở starter và 16 req/s ở bản cuối. Tại 28 req/s, goodput cuối là 16,83 req/s, bằng 99% đỉnh 17,0 req/s. p95 TTFT giảm từ 4949,8 xuống 518,4 ms ở bậc này. Bản cuối từ chối sớm nên có thể rơi khỏi ngưỡng good_rate trước khi thấy TTFT tăng mạnh. Ramp phát request theo lịch Poisson độc lập với thời gian phản hồi để hệ thống chậm không vô tình làm giảm tải đầu vào. [Ramp starter](../results/before/ramp.csv) · [Ramp cuối](../results/ramp.csv) · [Tổng hợp ramp](../results/ramp_meta.json)

| Offered (req/s) | Goodput starter (req/s) | Goodput cuối (req/s) |
|---:|---:|---:|
| 4 | 3,5 | 3,5 |
| 8 | 6,33 | 6,33 |
| 12 | 11,83 | 11,83 |
| 16 | 17,5 | 16,83 |
| 20 | 7,83 | 16,33 |
| 24 | 9,0 | 17,0 |
| 28 | 3,0 | 16,83 |

**D2.** Ở baseline, lấy trung bình `total_ms` của 137 request thành công trên `main-large` làm xấp xỉ thời gian phục vụ W ≈ 0,399 s. Số này gồm độ trễ gateway, loopback và phần chờ ngắn nên dùng để ước lượng. Cấu hình provider có 6 slot và thời gian danh nghĩa 0,120 + 31 × 0,008 = 0,368 s. Theo L = λW, công suất xấp xỉ 6/W = 15,1 req/s. Thay goodput đỉnh 17,0 req/s cho λ cho L ≈ 6,78 request, cùng cỡ với 6 slot. Ramp chỉ giữ mỗi bậc 6 s và tính goodput theo số lượt đến trong cửa sổ, gồm request hoàn tất sau cửa sổ, nên đỉnh có thể cao hơn ước lượng trạng thái ổn định. [Log baseline](../results/baseline.requests.jsonl) · [Đỉnh goodput](../results/ramp_meta.json)

**D3.** Bậc cao nhất giữ good_rate ≥ 99% là offered 12 req/s, đạt 11,83 good req/s. Giả sử các provider độc lập, cùng cấu hình, được chia đều tải và có đủ quota, lấy công suất đã đo ở bậc đó để ước lượng ceil(60 / 11,83) = 6 provider. Với gateway, giữ mục tiêu sử dụng 80% ngưỡng 12 in-flight, cần ceil(60 × 0,399 / (12 × 0,8)) = 3 replica theo Little. Cộng một gateway nếu muốn chịu mất một replica ở tải mục tiêu. Đây là số để bắt đầu kiểm tải 60 req/s, với load balancer chia tải đều, quota tenant được điều chỉnh theo nhu cầu và TTFT/TPOT tương đương baseline. [Ramp](../results/ramp.csv)

## Phần E · Cảnh báo, runbook, postmortem

**E1.** Burn rate = tỷ lệ lỗi trong cửa sổ / 1%. Luật bắn khi **cả hai** cửa sổ vượt ngưỡng. Cửa sổ dài kiểm mức tiêu budget, cửa sổ ngắn xác nhận sự cố vẫn diễn ra. Tỷ lệ budget tiêu ở ngưỡng được tính bằng burn × số phút cửa sổ dài / 43.200, giả định lưu lượng đều. Replay đếm lỗi và request thực tế theo phút nên tỷ lệ thực tế có thể lệch.

| Rule | Cửa sổ dài / ngắn | Burn | Tỷ lệ lỗi tại ngưỡng | Budget ở ngưỡng |
|---|---:|---:|---:|---:|
| page-fast | 60 / 5 phút | 14,4× | 14,4% | 2% |
| page-slow | 360 / 30 phút | 6× | 6% | 5% |
| ticket-chronic | 4.320 / 360 phút | 1× | 1% | 10% |

Replay page `fast_burn` sau 34 phút và `slow_burn` sau 273 phút. `chronic` tạo ticket sau 2200 phút và không page. `blip` dài 3 phút không page. Có 0 page nhiễu, giảm từ 5 ở starter. [Replay cuối](../results/alerts.json) · [Replay starter](../results/before/alerts.json)

**E2. Runbook `page-fast`**

1. On-call xác nhận page, mở incident và xem tỷ lệ lỗi, lượng request và burn ở cả hai cửa sổ. So theo model và tenant, kiểm p95 TTFT/TPOT cùng lượng in-flight và số lượt provider gọi trên mỗi request.
2. Khoanh vùng bằng `status`, `reason`, `tenant`, `model`, `attempts`, `fallback`, `ttft_ms`, `tpot_ms` trong request log. Nối `correlation_id` với `trace_id` của span. Kiểm provider nếu 502/503/504 và attempts cùng tăng. Với 429, phân biệt quota tenant và quota provider. Đối chiếu deploy gần nhất và trạng thái readiness trước khi loại một replica khỏi cân bằng tải.
3. Nếu lỗi tập trung ở model chính, xác minh quota/công suất rồi bật hoặc tăng tỷ lệ fallback, theo dõi chất lượng phản hồi và khuếch đại retry. Nếu một tenant chiếm tải, hạ refill/burst cho tenant đó và bật shedding sớm. Nếu lỗi đi theo một rollout, rollback bản liên quan. Theo dõi goodput, TTFT, burn ngắn và lỗi ở fallback sau mỗi thay đổi.
4. Escalate cho đội provider nếu lỗi upstream tiếp diễn hoặc fallback thiếu công suất, và báo điều phối sự cố nếu tác động lan nhiều tenant hay availability tiếp tục giảm. Khi burn ngắn về dưới ngưỡng, availability và p95 phục hồi, đưa tải về dần. Đóng incident khi cả hai cửa sổ hết báo động và số đo ổn định qua ít nhất một cửa sổ ngắn.

**E3. Postmortem giả lập · `fast_burn`**

- **Tóm tắt và tác động.** Replay đặt tỷ lệ lỗi 25% trong 60 phút, tiêu 4,66% budget 30 ngày.
- **Timeline.** Sự cố bắt đầu ở phút 7800, page đầu ở phút 7834, đoạn lỗi kết thúc ở phút 7860. [Replay](../results/alerts.json)

- **Giả thuyết nguyên nhân.** Provider chính suy giảm và các lượt retry đồng loạt có thể làm hàng đợi tăng. Replay chỉ sinh chuỗi request/lỗi. Muốn kiểm chứng giả thuyết cần log attempts/status theo model, pending queue và lịch deploy. Thời điểm hết đoạn lỗi là mốc của mô phỏng.
- **Điều làm tốt.** Hai cửa sổ bắt sự cố kéo dài và giữ im lặng với `blip`. **Điều cần cải thiện.** Đo burn riêng theo model, đo thời gian từ page tới chuyển tải và diễn tập fallback khi mô hình chính và fallback dùng chung quota.
- **Hành động.** SRE bổ sung dashboard burn và amplification theo model trước buổi diễn tập tiếp theo. Đội gateway bổ sung retry budget và thử canary fallback dưới tải, đạt khi giữ p95 ≤ 800 ms và availability ≥ 99% trong bài test đã định. Đội provider bổ sung dashboard quota/slot và cung cấp tín hiệu quá tải để trực ca xác nhận nguyên nhân.

## Ghi chú dùng AI

Dùng OpenAI Codex để đọc harness, triển khai policy và cảnh báo, chạy phép đo đối chứng và cung cấp thông tin cần thiết cho học viên có thể tự viết báo cáo. Các lần chạy đối chứng theo từng nhóm thay đổi dùng cùng seed và tham số tải. Số đo được lấy từ kết quả do `lab.py` sinh trên máy ghi ở đầu báo cáo. Học viên đã tự đối chiếu p95 với log JSONL, tính lại tỷ lệ goodput và chạy `labkit` kiểm tệp và checksum.
