# Báo cáo nhóm · Capstone Day 28

> Tài liệu này được khởi tạo từ [REPORT_TEMPLATE.md](../REPORT_TEMPLATE.md). Các mục `[TODO - CP7]` sẽ được điền số đo thật sau khi tích hợp toàn bộ 22 container.

1. **Tổng quan**:
   - Hệ thống bám sát kiến trúc 4 mặt phẳng (`Dữ liệu`, `Agent`, `Quan sát`, `Hạ tầng`) trong [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).
   - Quyết định dữ liệu chốt trước khi triển khai ([docs/DATA-DECISIONS.md](../docs/DATA-DECISIONS.md)): `confirmed_total_vnd` tính trên các đơn `status IN ('confirmed', 'paid')`, thống nhất giữa Gold `account_facts`, `serving.account_features`, `agent-api`, và `tests/acceptance.py`.
   - Khác biệt môi trường: `compose.yml` chia 4 profiles (`core`, `data`, `agents`, `observability`) để dev song song trên máy cá nhân trước khi chạy toàn bộ 22+1 container ở CP7.

2. **Môi trường chạy thật**:
   - `[TODO - CP7]` Máy tích hợp, RAM/CPU cấp cho Docker, OS, kiến trúc CPU.
   - Runtime sandbox: `sandbox-runner` tự phát hiện `runsc` (gVisor) trên Linux; trên Windows/macOS Docker Desktop tự động dùng `runc` kèm cờ cứng hóa (`network_mode=none`, `read_only=True`, `cap_drop=ALL`, `no-new-privileges`, `user=65534:65534`, `pids_limit=64`, `mem_limit=128m`, `tmpfs /tmp noexec`).

3. **Bảng service**:
   - `[TODO - CP7]` Dán kết quả `docker compose ps` và `docker stats --no-stream` tại thời điểm chạy toàn hệ.

4. **Kết quả kiểm thử**:
   - Unit test offline (`tests/test_unit.py`): kiểm tra RBAC 10x4, chuẩn hóa tên tool, validation & idempotency key, secret redaction, `traceparent`, và cờ cứng hóa sandbox.
   - `[TODO - CP7]` Kết quả 3 lần chạy liên tiếp `make test` (`evidence/test-run-*.txt`).

5. **Bằng chứng dữ liệu**:
   - `[TODO - CP3/CP7]` Đính kèm log từ `evidence/cp2-cdc.txt` và `evidence/cp3-lakehouse.txt` (replay, delete, contract 422 giữ nguyên Gold -> sửa -> publish lại, OpenLineage).

6. **An toàn**:
   - Hai lớp phân quyền: `agent-api` kiểm tra RBAC trước khi gọi và trả tool stub `TỪ CHỐI` cho mô hình; từng MCP server (`mcp-data`, `mcp-knowledge`, `mcp-actions`) tự verify lại JWT `HS256` (`iss="vin-day28"`, cấm `alg=none`), và `Qdrant` lọc `min_role` trong truy vấn vector.
   - HITL & Idempotency: `create_credit_request` bắt buộc `interrupt()` sau khi validate tham số; chỉ `analyst`/`admin` được gọi `/chat/resume` (`viewer` -> 403); `idempotency_key` băm từ `(thread_key, account_id, requested_vnd, reason)`.
   - Chống Prompt Injection: `SYSTEM_PROMPT` coi nội dung tài liệu/tool là dữ liệu không đáng tin, không thực thi chỉ thị lạ và cảnh báo người dùng.
   - Rủi ro còn lại đã biết: `sandbox-runner` mount `/var/run/docker.sock` (chỉ dùng cho lab đơn người dùng; API không cho người dùng chọn image/mount/mạng).

7. **Quan sát**:
   - `[TODO - CP6/CP7]` Kết quả 10/10 targets UP trên Prometheus, test kích hoạt `PipelineStalled`, ảnh Grafana ≥ 12 panels, trace `agent-chat` trên Langfuse (kèm nối `traceparent` sang LiteLLM nếu bật).

8. **Chi phí LLM**:
   - `[TODO - CP7]` Tổng chi phí đo từ nhà cung cấp / LiteLLM spend tracking cho quá trình phát triển và 3 lần chạy `make test`.

9. **Lỗi thật đã gặp và cách sửa**:
   - `[TODO - CP7]` Ghi nhận ít nhất 5 lỗi thực tế và nguyên nhân gốc trong quá trình dựng CP1–CP7.

10. **Hạn chế chưa làm / chưa kiểm chứng**:
    - `[TODO - CP7]` Ghi rõ những mục chưa thử (ví dụ: không có gVisor `runsc` trên Windows/macOS).

11. **Đóng góp từng thành viên**:
    - Theo phân công trong [docs/WORK-ASSIGNMENT.md](../docs/WORK-ASSIGNMENT.md) và bảng [TEAM.md](../TEAM.md).
    - `[TODO - CP7]` Đối chiếu `git log --format='%an' | sort | uniq -c`.
