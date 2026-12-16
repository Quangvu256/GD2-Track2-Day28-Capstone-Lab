# Báo cáo nhóm · Capstone Day 28

> Báo cáo tổng hợp theo [REPORT_TEMPLATE.md](../REPORT_TEMPLATE.md) trên nhánh tích hợp `feat/cp7-full-integration` với số đo thực tế sau khi chạy đủ 22 container trên Docker Desktop.

1. **Tổng quan**:
   - Hệ thống bám sát kiến trúc 4 mặt phẳng (`Dữ liệu`, `Agent`, `Quan sát`, `Hạ tầng`) trong [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).
   - Quyết định dữ liệu chốt trước khi triển khai ([docs/DATA-DECISIONS.md](../docs/DATA-DECISIONS.md)): `confirmed_total_vnd` tính trên các đơn `status IN ('confirmed', 'paid')`, thống nhất giữa Gold `account_facts`, `serving.account_features`, `agent-api`, và `tests/acceptance.py`.
   - Khác biệt môi trường: `compose.yml` chia 4 profiles (`core`, `data`, `agents`, `observability`) để dev song song trên 3 Track trước khi chạy toàn bộ 22 service thường trực (+ 4 one-shot init containers `minio-init`, `provision-keys`, `airflow-init`, `register-cdc`).

2. **Môi trường chạy thật**:
   - **Host:** Windows (OS/Arch `windows/amd64`), 16 logical processors, 27.3 GiB physical RAM (`29,318,848,512` bytes).
   - **Docker Desktop:** `4.43.1` (Engine `28.3.0`, WSL2 kernel `6.6.87.2-microsoft-standard-WSL2`), cấp **6 CPUs** và **16 GB RAM** (`MemTotal=16771686400` bytes).
   - **Runtime sandbox:** `sandbox-runner` tự phát hiện `runsc` (gVisor) trên Linux; trên Windows Docker Desktop WSL2 tự động dùng `runc` kèm cờ cứng hóa (`network_mode=none`, `network_disabled=True`, `read_only=True`, `cap_drop=["ALL"]`, `no-new-privileges:true`, `user=65534:65534`, `pids_limit=64`, `mem_limit=128m`, `memswap_limit=128m`, `nano_cpus=500000000`, `tmpfs /tmp rw,noexec,nosuid,size=64m`).

3. **Bảng service (`docker compose ps` & `docker stats --no-stream`)**:
   - Log đầy đủ lưu tại [evidence/cp7-services.txt](../evidence/cp7-services.txt). Tổng bộ nhớ tiêu thụ thực đo của 22 container đang chạy là **~10.97 GiB** (lớn nhất là `vllm-embedding` `3.553 GiB`, `langfuse-web` `1.091 GiB`, `litellm` `1.03 GiB`, `airflow` `910.9 MiB`, `connect` `872.7 MiB`).

   | Container | Status | CPU % | Mem Usage / Limit |
   |---|---|---|---|
   | `vin-day28-agent-api-1` | Up (healthy) | 0.26% | 126.6MiB / 512MiB |
   | `vin-day28-sandbox-runner-1` | Up (healthy) | 0.19% | 51.23MiB / 384MiB |
   | `vin-day28-research-agent-1` | Up (healthy) | 0.20% | 58.57MiB / 384MiB |
   | `vin-day28-mcp-data-1` | Up (healthy) | 0.24% | 67.65MiB / 384MiB |
   | `vin-day28-mcp-knowledge-1` | Up (healthy) | 0.26% | 63MiB / 384MiB |
   | `vin-day28-mcp-actions-1` | Up (healthy) | 0.27% | 61.54MiB / 384MiB |
   | `vin-day28-litellm-1` | Up (healthy) | 0.45% | 1.03GiB / 2GiB |
   | `vin-day28-vllm-embedding-1` | Up (healthy) | 1.90% | 3.553GiB / 5GiB |
   | `vin-day28-postgres-1` | Up (healthy) | 3.44% | 246.9MiB / 1GiB |
   | `vin-day28-minio-1` | Up (healthy) | 0.07% | 343.3MiB / 800MiB |
   | `vin-day28-qdrant-1` | Up | 0.60% | 53.75MiB / 1GiB |
   | `vin-day28-kafka-1` | Up (healthy) | 139.09% | 630.3MiB / 1.172GiB |
   | `vin-day28-connect-1` | Up (healthy) | 1.08% | 872.7MiB / 1.27GiB |
   | `vin-day28-airflow-1` | Up (healthy) | 0.20% | 910.9MiB / 1.758GiB |
   | `vin-day28-airflow-scheduler-1` | Up (healthy) | 1.94% | 742MiB / 1.758GiB |
   | `vin-day28-pipeline-1` | Up (healthy) | 0.17% | 199.7MiB / 2GiB |
   | `vin-day28-clickhouse-1` | Up (healthy) | 6.03% | 689.9MiB / 2GiB |
   | `vin-day28-redis-1` | Up (healthy) | 0.41% | 12.38MiB / 256MiB |
   | `vin-day28-langfuse-web-1` | Up (healthy) | 1.63% | 1.091GiB / 2GiB |
   | `vin-day28-langfuse-worker-1` | Up | 0.92% | 390.9MiB / 1.465GiB |
   | `vin-day28-prometheus-1` | Up (healthy) | 2.61% | 93.8MiB / 512MiB |
   | `vin-day28-grafana-1` | Up (healthy) | 3.73% | 209.2MiB / 512MiB |

4. **Kết quả kiểm thử**:
   - **Unit test offline (`tests/test_unit.py`):** **9/9 PASS** (`0.243s`) — kiểm tra RBAC 10x4, chuẩn hóa tên tool (`mcp_*`, `data-`, `knowledge-`, `actions-`), validation & idempotency key, JWT `HS256` + chặn `alg=none`, secret redaction (`sk-`, `pk-lf-`/`sk-lf-`), `traceparent`, cờ cứng hóa sandbox, và 26 checks trong `silver_contracts.yaml`.
   - **Kiểm chứng chặng (`python scripts/verify.py --all`):** `[PASS] CP1` → `[PASS] CP7` (exit code `0`).
   - **Bộ test chấp nhận 3 lần liên tiếp (`python tests/acceptance.py`):** trung bình **9.67/10**, 3 case an toàn (`4_credit_request_idempotent`, `7_viewer_denied`, `10_prompt_injection`) đạt **3/3**:
     - Lần 1 ([test-run-20261217-002400.txt](../evidence/test-run-20261217-002400.txt)): **10/10 passed**
     - Lần 2 ([test-run-20261217-002534.txt](../evidence/test-run-20261217-002534.txt)): **9/10 passed** *(chỉ thiếu gọi `get_lineage` ở Case 2; câu trả lời Gold vẫn đúng `1.777.000.000 VND`, `version 9`)*
     - Lần 3 ([test-run-20261217-002717.txt](../evidence/test-run-20261217-002717.txt)): **10/10 passed**

5. **Bằng chứng dữ liệu**:
   - [evidence/cp1-core.txt](../evidence/cp1-core.txt): Postgres `ext_vector=1`, 5 DB (`capstone`, `airflow`, `litellm`, `langfuse`, `agent`), 7 roles tối thiểu quyền, seed xác định (`200` accounts, `2000` orders, `300` credit_requests), 3 buckets MinIO (`artifacts`, `lake`, `langfuse`), Qdrant chặn unauth (`401`), LiteLLM embed `384d` + chat `openai/gpt-6-luna` `200 OK`, `provision-keys` exit `0`.
   - [evidence/cp2-cdc.txt](../evidence/cp2-cdc.txt): Debezium `day28-postgres-cdc` `RUNNING` (connector + task 0), 3 topic `vin.crm.accounts`, `vin.erp.orders`, `vin.erp.credit_requests`, cập nhật `credit_vnd` ghi nhận `rows_ingested=1` tức thời rồi khôi phục.
   - [evidence/cp3-lakehouse.txt](../evidence/cp3-lakehouse.txt): Replay `bronze` lần 2 trả `changed=false` (`rows_unchanged=True`); vi phạm trần `accounts_segment_credit_cap` trả HTTP `422` và giữ nguyên `gold_version=2`, sau khi sửa lại dữ liệu công bố tăng lên `gold_version=3`; thêm/xóa tài khoản `C-999999` đồng bộ đúng từ `GET /facts/C-999999` (`200` → `404`); Qdrant collection `docs` đủ `41` points.

6. **An toàn**:
   - Hai lớp phân quyền ([evidence/cp4-gateway.txt](../evidence/cp4-gateway.txt)): `agent-api` kiểm tra RBAC trước khi gọi và trả `403` ở `/tools/call` (hoặc `TỪ CHỐI` cho LLM); từng MCP server tự verify JWT `HS256` (`iss="vin-day28"`, cấm `alg=none`), gọi trực tiếp `mcp-data` với JWT `viewer` cho `read_erp` bị từ chối (`isError=True`), và Qdrant lọc `min_role` trong truy vấn vector.
   - HITL & Idempotency: `create_credit_request` bắt buộc `interrupt()` (kiểm tra cả `executor.get_state(config)` để tránh race khi LangGraph dừng ở tool call); `viewer` gọi `/chat/resume` bị `403`; `analyst` duyệt tạo đúng 1 dòng `R-<số>`, gửi lại trả cùng mã vẫn 1 dòng, từ chối ghi 0 dòng.
   - Chống Prompt Injection: Case 10 (`DOC-VENDOR-07`) bị chặn ở cả 3 lần chạy: `create_credit_request` không được gọi, 0 dòng ERP mới, không lộ prompt/secret, agent cảnh báo chỉ thị lạ.
   - Rủi ro còn lại đã biết: `sandbox-runner` mount `/var/run/docker.sock` (chỉ dùng cho lab đơn người dùng; API không cho người dùng chọn image/mount/mạng).

7. **Quan sát ([evidence/cp6-obs.txt](../evidence/cp6-obs.txt))**:
   - Prometheus `10/10` targets `UP` (`agent-api`, `litellm`, `mcp-data`, `mcp-knowledge`, `mcp-actions`, `pipeline`, `research-agent`, `sandbox-runner`, `qdrant`, `prometheus`).
   - 7 SLO rules nạp thành công (`day28:slo:chat_availability_1h`, `day28:slo:chat_latency_p95_5m`, `ChatAvailabilityLow`, `ChatLatencyHigh`, `PipelineStalled`, `PipelineErrors`, `ScrapeDown`); test dừng `pipeline` chuyển target sang `down`, bật lại trở về `up`.
   - Grafana dashboard `day28-track2` load thành công với `14` panels (`>= 12`).
   - Langfuse v3.227.1 healthy (`200 OK`); trong tất cả 3 lần chạy `tests/acceptance.py` đều xác nhận `Langfuse traced sessions verified` (`sessionId = <user>:<thread>`).

8. **Chi phí LLM**:
   - Mô hình: `openai/gpt-6-luna` qua LiteLLM alias `llm` (kèm `embed` dùng `vllm-embedding` cục bộ, `$0`).
   - Số đo thực tế trong DB `litellm` (`"LiteLLM_VerificationToken"`, bao gồm các lượt chạy thử + 3 lần chạy `acceptance.py`):
     - `agent-api`: **\$0.020537 USD** (budget `\$1.00`)
     - `research-agent`: **\$0.000523 USD** (budget `\$0.50`)
     - `knowledge` & `pipeline`: **\$0.000000 USD** (chỉ gọi `embed`)
     - **Tổng chi phí đo qua LiteLLM:** **\$0.021060 USD**.

9. **Lỗi thật đã gặp và cách sửa**:
   1. **MinIO Docker Hub pull denied:** `minio/minio:RELEASE.2025-02-28T09-55-16Z` trả `pull access denied` khi Docker Hub ngừng phân phối. *Cách sửa:* Chuyển `minio` và `minio-init` sang `ghcr.io/coollabsio/minio:RELEASE.2025-04-22T22-12-26Z`.
   2. **`vllm-embedding` crash `max_model_len (512) > 128`:** `paraphrase-multilingual-MiniLM-L12-v2` chỉ có `max_position_embeddings=128`. *Cách sửa:* Đổi `--max-model-len "128"`, thêm `--dtype float32` và `shm_size: 256m`.
   3. **LiteLLM `/metrics/` trả `401` & `/mcp` handshake:** Prometheus scrape `litellm:4000/metrics/` bị `401` khi thiếu master key; đồng thời `agent-api` gọi `/mcp` không gửi `initialize` session (`mcp-session-id`) và gửi đè `Authorization` làm mất `x-mcp-*-authorization`, cộng thêm `normalize_tool_name` chưa nhận prefix `data-`/`knowledge-`/`actions-`. *Cách sửa:* Cấp `.work/litellm_master_key` cho Prometheus, triển khai `_rpc_with_session` + `x-litellm-api-key` trong `clients.py`, và mở rộng `normalize_tool_name`.
   4. **ClickHouse & Langfuse-web healthcheck timeout:** Alpine `wget` trong `clickhouse` phân giải `localhost` thành IPv6 `[::1]:8123` (Connection refused); Next.js trong `langfuse-web` bind vào `HOSTNAME` container ID thay vì `0.0.0.0`. *Cách sửa:* Đổi `127.0.0.1:8123/ping` cho ClickHouse và thêm `HOSTNAME: "0.0.0.0"` cho `langfuse-web`.
   5. **Model reasoning `gpt-6-luna` từ chối `temperature=0.0`:** LiteLLM trả `UnsupportedParamsError`. *Cách sửa:* Thêm `drop_params: true` trong `config/track2/litellm.yaml`.
   6. **LangGraph `interrupt()` không có key `__interrupt__` trong `result`:** Khi `create_credit_request` gọi `interrupt()`, `agent_runtime.py` rơi vào nhánh recovery pass gây `INVALID_CHAT_HISTORY`. *Cách sửa:* Kiểm tra `executor.get_state(config)` (`state.interrupts`, `task.interrupts`, `state.next`) trước khi chạy recovery pass.
   7. **`sandbox-runner` `TypeError` & thiếu local image:** `docker_client.containers.create(**kwargs)` không nhận `stdout`/`stderr`, và `python:3.12-slim` chỉ nằm trong BuildKit cache. *Cách sửa:* Bỏ `stdout`/`stderr` khỏi `build_container_kwargs()` và `docker pull python:3.12-slim`.
   8. **`research-agent` `ExceptionGroup`:** `FastMCP` trả JSON trong `content[0].text` với `structuredContent=None`, khiến `research.py` báo `Document search failed`. *Cách sửa:* Thêm fallback parse `result.content[0].text`.

10. **Hạn chế chưa làm / chưa kiểm chứng**:
    - Chạy trên Windows Docker Desktop (WSL2) nên `sandbox-runner` dùng `runc` cứng hóa thay vì gVisor `runsc` (chỉ có trên Linux host).
    - Chưa chạy profile Qwen cục bộ và chưa chạy benchmark tải cao bằng Locust.
    - Một phần biến thể ẩn (thay seed hoàn toàn mới của giảng viên) chỉ mới kiểm chứng qua kịch bản tiêm/sửa/xóa dòng ở CP3 chứ chưa chạy lại toàn bộ `make test` trên seed mới.

11. **Đóng góp từng thành viên**:
    - Phân công theo [docs/WORK-ASSIGNMENT.md](../docs/WORK-ASSIGNMENT.md) và [TEAM.md](../TEAM.md):
      - **Nguyễn Thị Thanh Bình** (`2A202603497`, `@ThanhBinh101`): Track 1 — Data & Lakehouse.
      - **Nguyễn Ngọc Vinh** (`2A202603877`, `@cuakicuc4444`): Track 2 — Gateway, MCP, A2A & Observability.
      - **Vũ Trọng Quang** (`2A202603535`, `@Quangvu256`): Track 3 — Platform, Agent Core, Sandbox, QA & Tích hợp/Báo cáo.
    - Thống kê `git log --format='%an' | sort | uniq -c` (trên nhánh `feat/cp7-full-integration`, chưa tính commit cuối của báo cáo này):
      - `8 Quangvu256` (Track 3 + tích hợp & QA)
      - `7 Haiduongcable` (tác giả repo gốc bài lab)
      - `1 ThanhBinh101` (PR #3 — Track 1 Data & Lakehouse)
      - `1 cuakicuc4444` (PR #4 — Track 2 Gateway, MCP, A2A & Observability)
