# Kết quả kiểm tra cục bộ · Track 2 · Thành viên 2

- Ngày kiểm tra: 15/12/2026.
- Môi trường: Windows, Docker Desktop Linux containers, máy 8 GiB RAM, Docker Engine báo 3.984.228.352 byte RAM.
- Phạm vi: chạy theo từng nhóm dịch vụ bằng `compose.track2.yaml` và `compose.track2.local.yaml`. Các kết quả dưới đây được trích từ đầu ra và ảnh màn hình người chạy gửi trong phiên hỗ trợ.

## Kết quả đã quan sát

| Hạng mục | Đầu ra quan sát được | Phạm vi xác nhận |
|---|---|---|
| Postgres và LiteLLM | Cả hai báo `Healthy`. `track2-local-db` thoát thành công. | Gateway khởi động được với Postgres. |
| Virtual key | `track2-keys` báo cấp key cho `agent-api`, `research-agent`, `knowledge` và `pipeline`, sau đó `Exited (0)`. | Job cấp key hoàn tất. |
| Gemini qua LiteLLM | Request dùng virtual key của `research-agent` và alias `llm` trả `HTTP 200` và `Xin chào!`. | Luồng gọi Gemini qua gateway hoạt động. |
| JWT/RBAC tại MCP Data | `PASS: viewer can describe datasets and is denied ERP access` | Viewer gọi được `describe_dataset` và bị từ chối khi gọi `read_erp`. |
| vLLM Embedding | `PASS: vLLM returned a 384-dimensional embedding` | Endpoint embedding trực tiếp của vLLM trả đúng 384 chiều. |
| A2A Research Agent | Agent card trả `research-agent` phiên bản `1.0.0`, skill `policy-research`. POST thiếu bearer trả `HTTP 401`. | Agent card công khai và kiểm tra bearer. |
| Prometheus | Lượt đầu báo `prometheus` và `research-agent` là `up`. Lượt kiểm tra tiếp theo xác nhận `mcp-actions`, `mcp-data` và `qdrant` là `up`, với `lastError` rỗng. | Đã quan sát 5 target scrape thành công qua hai lượt kiểm tra. |
| Grafana | Ảnh màn hình mở dashboard `Day 28 · Track 2`. Panel `Trạng thái scrape` có dữ liệu. | Dashboard đã nạp và đọc dữ liệu Prometheus. |

Lượt khởi động cả stack từng gặp HTTP 500 từ Docker Engine. Các phép thử thành công ở trên được thực hiện theo từng nhóm dịch vụ. vLLM cần tăng `/dev/shm` lên 256 MiB và mất hơn ba phút để sẵn sàng trong lượt kiểm tra đã ghi nhận.

## Kiểm tra còn lại sau khi ghép với nhóm

1. Chạy smoke test xuyên LiteLLM cho alias `embed` và xác nhận chuyển tiếp JWT qua gateway tới cả ba MCP server.
2. Nạp dữ liệu mẫu, kiểm tra lọc tài liệu theo vai trò, thử tạo yêu cầu hạn mức và gửi lại cùng idempotency key.
3. Chạy A2A với tài liệu thật và kiểm tra hai artifact `answer` và `sources`.
4. Kiểm tra đủ 10/10 target cùng lúc, các panel Grafana có dữ liệu và trace Langfuse có span chat/tool.
5. Lưu bằng chứng tích hợp, thời điểm chạy, ảnh Grafana và trace Langfuse theo [yêu cầu nộp bài](../SUBMISSION.md).

Hướng dẫn chạy và ghép với các phần của nhóm nằm ở [Track 2 · Thành viên 2](../docs/TRACK2-MEMBER2.md).
