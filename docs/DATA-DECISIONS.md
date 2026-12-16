# Quyết định dữ liệu và vận hành (Interface & Data Decisions)

Tài liệu này chốt các lựa chọn thiết kế được phép tự chọn trong [DATA-SPEC.md](DATA-SPEC.md) và [TROUBLESHOOTING.md](../TROUBLESHOOTING.md) để **toàn bộ 3 nhánh** (`pipeline`, `mcp-*`, `agent-api`, `tests/acceptance.py`) nhất quán 100%.

## 1. Định nghĩa `confirmed_total_vnd` và các cột Gold

Trong bảng `gold/account_facts` (Delta trên MinIO `lake`) và `serving.account_features` (Postgres):

- `confirmed_orders_count`: `COUNT(*)` các bản ghi trong `silver/orders` (theo `account_id`) có `status IN ('confirmed', 'paid')`.
- `confirmed_total_vnd`: `COALESCE(SUM(amount_vnd), 0)` của các bản ghi trong `silver/orders` có `status IN ('confirmed', 'paid')`.
- `open_credit_requests_count`: `COUNT(*)` các bản ghi trong `silver/credit_requests` (theo `account_id`) có `status = 'submitted'`.

**Quy tắc nhất quán:**
1. `pipeline` (DuckDB `silver_to_gold`) dùng đúng bộ lọc `status IN ('confirmed', 'paid')`.
2. `publish` upsert nguyên giá trị từ `gold/account_facts` sang `serving.account_features` kèm `gold_version`.
3. `tests/acceptance.py` (Case 2, Case 5) đối chiếu kết quả của `agent-api` với `POST /tools/call {"tool": "query_gold", ...}` và SQL/API pipeline dựa trên cùng định nghĩa này.

## 2. Runtime của `sandbox-runner` trên Windows/macOS vs Linux

- Khi host có runtime `runsc` (gVisor trên Linux, kiểm tra qua `docker info -> Runtimes`), `sandbox-runner` tự động chọn `runtime="runsc"`.
- Khi chạy trên Windows/macOS (Docker Desktop không hỗ trợ gVisor `runsc`), `sandbox-runner` tự động dùng `runtime="runc"` kết hợp đầy đủ cờ cứng hóa:
  - `network_mode="none"` (`network_disabled=True`)
  - `read_only=True`
  - `cap_drop=["ALL"]`
  - `security_opt=["no-new-privileges:true"]`
  - `user="65534:65534"`
  - `pids_limit=64`, `mem_limit="128m"`, `memswap_limit="128m"`, `nano_cpus=500000000`
  - `tmpfs={"/tmp": "rw,noexec,nosuid,size=64m"}`
  - Luôn xóa container trong khối `finally`.

## 3. Quy ước mô hình Embedding & LLM

- Embedding model mặc định: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 chiều), lưu cục bộ tại `./models/paraphrase-multilingual-MiniLM-L12-v2` (gitignored), mount chỉ đọc vào `vllm-embedding:/models`.
- LiteLLM chỉ expose 2 alias chuẩn: `llm` (đọc `LLM_MODEL` và `LLM_API_KEY` từ `.llm.env`) và `embed` (trỏ `http://vllm-embedding:8000/v1`, cost = 0).
