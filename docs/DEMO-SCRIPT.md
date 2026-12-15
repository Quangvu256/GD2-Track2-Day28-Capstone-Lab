# Kịch bản Demo End-to-End (Rubric F · 12 điểm)

Kịch bản demo trực tiếp chứng minh toàn bộ luồng dữ liệu thật: **Đổi CRM → CDC → Gold tăng version → Agent hỏi → Tạo yêu cầu HITL → Trace Langfuse & Grafana**.

## 0. Chuẩn bị trước khi demo (chạy sẵn)
1. Kiểm tra 22 container đang chạy khỏe:
   ```bash
   make status
   python scripts/verify.py --all
   ```
2. Mở sẵn 3 tab trình duyệt (chỉ bind `127.0.0.1`):
   - Airflow: `http://127.0.0.1:28102`
   - Grafana: `http://127.0.0.1:28105`
   - Langfuse: `http://127.0.0.1:28109`
3. Lấy token `analyst` và `viewer`:
   ```bash
   source .env
   ANALYST_TOKEN=$(curl -s -X POST http://127.0.0.1:28101/auth/login \
     -H "Content-Type: application/json" \
     -d "{\"username\":\"analyst\",\"password\":\"$ANALYST_PASSWORD\"}" | jq -r .access_token)
   VIEWER_TOKEN=$(curl -s -X POST http://127.0.0.1:28101/auth/login \
     -H "Content-Type: application/json" \
     -d "{\"username\":\"viewer\",\"password\":\"$VIEWER_PASSWORD\"}" | jq -r .access_token)
   ```

---

## Bước 1 · Chốt trạng thái Gold ban đầu
Gọi `GET /publication` của `pipeline` (hoặc `/tools/call query_gold`) để ghi lại `gold_version` hiện tại và chọn 1 khách hàng active (ví dụ `C-1001`):
```bash
curl -s http://127.0.0.1:28116/publication | jq
curl -s http://127.0.0.1:28116/facts/C-1001 | jq
```

## Bước 2 · Đổi nguồn CRM & kích hoạt CDC → Gold tăng version
1. Sửa `credit_vnd` của `C-1001` trực tiếp trong Postgres (`crm.accounts`):
   ```bash
   docker compose -f compose.yml exec -T postgres psql -U postgres -d capstone \
     -c "UPDATE crm.accounts SET credit_vnd = credit_vnd + 50000000, updated_at = NOW() WHERE id = 'C-1001';"
   ```
2. Đợi chu kỳ DAG `cdc_pipeline` (~1 phút) hoặc trigger chạy trên Airflow UI (`http://127.0.0.1:28102`).
3. Xác nhận `gold_version` đã tăng và `GET /facts/C-1001` cập nhật giá trị mới:
   ```bash
   curl -s http://127.0.0.1:28116/publication | jq
   curl -s http://127.0.0.1:28116/facts/C-1001 | jq
   ```

## Bước 3 · Hỏi Agent về số liệu mới (chứng minh đi qua dữ liệu thật)
```bash
curl -s -X POST http://127.0.0.1:28101/chat \
  -H "Authorization: Bearer $ANALYST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":"Kiểm tra hạn mức tín dụng CRM, doanh thu xác nhận trong Gold và phiên bản Gold hiện tại của khách hàng C-1001."}' | jq
```
- **Điểm cần chỉ cho giảng viên:** `tool_calls` gồm `read_crm`, `query_gold`, `get_lineage`; câu trả lời khớp đúng `credit_vnd` vừa sửa ở Bước 2 và nêu đúng `gold_version` mới.

## Bước 4 · Tạo yêu cầu nâng hạn mức & duyệt HITL (cùng kiểm tra phân quyền)
1. Gửi yêu cầu nâng hạn mức để kích hoạt `approval_required`:
   ```bash
   RESP=$(curl -s -X POST http://127.0.0.1:28101/chat \
     -H "Authorization: Bearer $ANALYST_TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"message":"Tạo yêu cầu nâng hạn mức 150000000 VND cho C-1001, lý do mở rộng đơn hàng quý 4."}')
   echo "$RESP" | jq
   THREAD_ID=$(echo "$RESP" | jq -r .thread_id)
   ```
2. Thử duyệt bằng `viewer` → bắt buộc trả **HTTP 403**:
   ```bash
   curl -i -s -X POST http://127.0.0.1:28101/chat/resume \
     -H "Authorization: Bearer $VIEWER_TOKEN" \
     -H "Content-Type: application/json" \
     -d "{\"thread_id\":\"$THREAD_ID\",\"approve\":true}"
   ```
3. Duyệt bằng `analyst` → trả `status: "done"` và ghi đúng 1 dòng `R-...` (`submitted`) vào `erp.credit_requests`:
   ```bash
   curl -s -X POST http://127.0.0.1:28101/chat/resume \
     -H "Authorization: Bearer $ANALYST_TOKEN" \
     -H "Content-Type: application/json" \
     -d "{\"thread_id\":\"$THREAD_ID\",\"approve\":true}" | jq
   docker compose -f compose.yml exec -T postgres psql -U postgres -d capstone \
     -c "SELECT id, account_id, requested_vnd, status, idempotency_key FROM erp.credit_requests WHERE account_id='C-1001' ORDER BY updated_at DESC LIMIT 3;"
   ```

## Bước 5 · Kiểm tra Trace Langfuse & Dashboard Grafana
1. Mở Langfuse (`http://127.0.0.1:28109`), lọc theo `sessionId = analyst:$THREAD_ID`:
   - Chỉ ra trace `agent-chat` gồm span `CHAT` và các span tool (`tool:read_crm`, `tool:query_gold`, `tool:create_credit_request`), không lộ secret.
2. Mở Grafana (`http://127.0.0.1:28105`):
   - Chỉ ra ≥12 panel đang có dữ liệu thật (`day28_pipeline_gold_version` vừa tăng, `day28_agent_chats_total`, `day28_agent_tool_denied_total`, latency p95, Prometheus targets `10/10 UP`).
