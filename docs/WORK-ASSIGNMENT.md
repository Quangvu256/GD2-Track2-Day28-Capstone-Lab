# Phân công công việc theo Checkpoint (Nhóm 3 người)

Tài liệu này chia toàn bộ lab Capstone Day 28 (22 container chạy nền + 1 container one-shot `register-cdc`) cho **nhóm 3 thành viên** theo ranh giới Checkpoint, kèm hợp đồng giao tiếp (Interface Contracts) để 3 người code song song trên 3 nhánh git mà không xung đột.

> [!IMPORTANT]
> **Cảnh báo về Rubric G (8 điểm) & Vấn đáp cá nhân:**
> Giảng viên chấm `git log --format='%an'`, lịch sử Pull Request có review chéo, bảng [TEAM.md](../TEAM.md) (MSSV + GitHub) và **vấn đáp từng thành viên**. AI không có MSSV và không tham gia vấn đáp được:
> - Nếu nhóm có **2 sinh viên + AI hỗ trợ**: một bạn phải đứng tên commit/PR cho Track 3 (CP0 + CP5 + CP7) và **nắm vững toàn bộ logic** trong `services/agent-api`, `services/sandbox-runner`, `compose.yml`, `tests/acceptance.py` để trả lời vấn đáp.
> - Nếu nhóm có **3 sinh viên + AI hỗ trợ**: mỗi bạn nhận đúng 1 Track dưới đây; bạn nhận Track 3 tiếp nhận khung code đã dựng, review/chỉnh sửa theo nhu cầu và chủ trì tích hợp CP7.

---

## 1. Bảng phân công theo Checkpoint

| Thành viên | Checkpoint phụ trách | Thành phần & Thư mục sở hữu | Điểm Rubric gắn trực tiếp |
|---|---|---|---|
| **Thành viên 1** *(Data & Lakehouse)* | **CP1 (Data Core) + CP2 + CP3** | • `./data/postgres-init/` (5 DB, 7 roles tối thiểu quyền, `wal_level=logical`, `day28_publication`)<br>• `./data/generator/` (sinh dữ liệu xác định theo seed: ≥200 KH, ≥2000 đơn, ≥300 credit_requests, ≥40 docs gồm `min_role=analyst` và `DOC-VENDOR-07`)<br>• `./data/debezium/` (`register.sh` + JSON config 3 bảng `vin.*`)<br>• `./data/contracts/` (≥15 kiểm tra ODCS YAML trên Silver)<br>• `./data/airflow/dags/` (`cdc_pipeline` mỗi 1 phút có `ShortCircuit` + không retry khi 422; `docs_pipeline` mỗi 10 phút)<br>• `./services/pipeline/` (FastAPI + DuckDB + Delta + OpenLineage + quarantine + `docs_*` + `/metrics`)<br>• Bằng chứng: `evidence/cp2-cdc.txt`, `evidence/cp3-lakehouse.txt` | **B (22đ)** + phần Data của A, E (`/metrics` pipeline), F |
| **Thành viên 2** *(Gateway, MCP, A2A & Obs)* | **CP1 (AI Gateway) + CP4 + CP6** | • `./infra/litellm/config.yaml` (alias `llm` & `embed`, virtual keys có budget, `/mcp` forward JWT, OTel → Langfuse, `/metrics/`)<br>• `./libs/auth_jwt/` (hoặc dùng chung chuẩn `HS256`, `iss="vin-day28"`)<br>• `./services/mcp-data/`, `./services/mcp-knowledge/`, `./services/mcp-actions/` (verify JWT độc lập, streamable HTTP `/mcp`, `idempotency_key` ở `mcp-actions`)<br>• `./services/research-agent/` (A2A `/.well-known/agent-card.json` công khai + `POST /` cần `A2A_TOKEN`)<br>• `./observability/prometheus/prometheus.yml` (10/10 targets, nhớ `/metrics/` cho LiteLLM) & `slo.yaml` (`PipelineStalled` dùng nhịp tim `bronze`, **không** đo từ lần publish cuối)<br>• `./observability/grafana/` (provisioning datasource + dashboard ≥12 panels)<br>• Langfuse bootstrap (`clickhouse`, `redis`, `langfuse-web`, `langfuse-worker`)<br>• Bằng chứng: `evidence/cp1-core.txt`, `evidence/cp4-gateway.txt`, `evidence/cp6-obs.txt` | **C (16đ) + E (12đ) = 28đ** + phần Gateway/Obs của A, F |
| **Thành viên 3 / AI** *(Platform, Agent & QA)* | **CP0 + CP5 + CP7** *(Đã triển khai khung & code ở nhánh `feat/cp5-cp7-platform-agent`)* | • `./compose.yml` (22+1 containers, 4 profiles, 5 networks, `mem_limit`, bind `127.0.0.1:28101-28116`)<br>• `./Makefile` (`models`, `up`, `test`, `verify`, `stop`, `status`)<br>• `./scripts/` (`init-env.sh`, `init-env.ps1`, `download-models.py`, `wait-healthy.py`, `verify.py`)<br>• `./services/sandbox-runner/` (Docker SDK hardening, `runsc`/`runc`, `/run`, `/probe`, `/metrics`)<br>• `./services/agent-api/` (FastAPI, LangChain `create_agent`, LangGraph Postgres checkpointer, HITL `interrupt`/`resume`, RBAC lớp 1, system prompt chống prompt injection, Langfuse `agent-chat` + `traceparent`)<br>• `./tests/acceptance.py` (10 cases, assert 3 nguồn, không hardcode) & `./tests/test_unit.py`<br>• `./docs/DATA-DECISIONS.md`, `./submission/REPORT.md` (khung báo cáo) | **A (10đ) + D (20đ) + F (12đ) = 42đ** *(cùng cả nhóm giữ G: 8đ)* |

---

## 2. Thứ tự chạy theo Checkpoint (Gate phụ thuộc)

1. **CP0 (Cả nhóm cùng chốt — trước khi code):**
   - Merge nhánh `feat/cp5-cp7-platform-agent` (hoặc lấy làm nền) sau khi review.
   - Chạy `scripts/init-env.ps1` (hoặc `.sh`) để tạo `.env` cục bộ (tuyệt đối không commit).
   - Tạo `.llm.env` chứa `LLM_API_KEY` và `LLM_MODEL` (nạp ~5 USD, đặt hard limit).
   - Chạy `make models` tải mô hình embedding 384 chiều vào `./models/`.
   - Điền thông tin 3 thành viên vào [TEAM.md](../TEAM.md).
2. **CP1 + CP2 (Song song: Thành viên 1 & Thành viên 2):**
   - Bật profile `core`: `docker compose --profile core up -d`.
   - TV1 dựng Postgres init SQL + MinIO buckets (`lake`, `artifacts`, `langfuse`) + seed generator + Debezium `register-cdc`.
   - TV2 cấu hình `litellm/config.yaml` + kiểm tra `vllm-embedding` (384d) + virtual keys.
   - Chốt: `evidence/cp1-core.txt`, `evidence/cp2-cdc.txt`.
3. **CP3 + CP4 (Song song: Thành viên 1 & Thành viên 2):**
   - TV1 bật `core + data`: code `pipeline` + 2 Airflow DAGs + 15 contract checks → chụp `evidence/cp3-lakehouse.txt`.
   - TV2 bật `core + agents` (trừ `agent-api` nếu chưa cần): code 3 MCP servers + `/mcp` LiteLLM + `research-agent` → chụp `evidence/cp4-gateway.txt`.
4. **CP5 + CP6 (Tích hợp Agent & Quan sát):**
   - TV3 / cả nhóm bật `core + data + agents`: chạy `agent-api` + `sandbox-runner` nối với `pipeline`, `litellm /mcp`, `research-agent` → chạy thử 10 case → `evidence/cp5-agent.txt`.
   - TV2 bật `observability`: kiểm tra 10/10 targets UP trên Prometheus, test tắt `pipeline` kích hoạt `PipelineStalled`, chụp dashboard Grafana ≥12 panels và trace Langfuse `agent-chat` → `evidence/cp6-obs.txt`.
5. **CP7 (Tích hợp máy mạnh nhất & Nộp bài):**
   - Trên máy ≥16 GiB RAM (Docker ≥12 GiB RAM, 6 CPU): xóa sạch volume → `make up` → `make test` **3 lần liên tiếp** (ghi log vào `evidence/`).
   - Chạy `python scripts/verify.py --all` và `--secrets`.
   - Hoàn thiện số liệu thật trong [submission/REPORT.md](../submission/REPORT.md), đính kèm ảnh Grafana + Langfuse (đã che thông tin nhạy cảm).

---

## 3. Hợp đồng giao diện bắt buộc (Interface Contracts)

`compose.yml` và `agent-api` đã gắn cứng các đường dẫn, tên host nội bộ, cổng và biến môi trường sau. **Thành viên 1 và Thành viên 2 phải giữ đúng tên này để `make up` chạy ngay không cần sửa compose:**

### A. Đường dẫn file mà `compose.yml` mount / build
- **Thành viên 1:**
  - `./data/postgres-init/*.sql` (hoặc `.sh`) — chạy khi Postgres volume rỗng, tạo 5 DB (`capstone`, `airflow`, `litellm`, `langfuse`, `agent`), 7 roles (`cdc`, `ingest`, `agent_app`, `airflow`, `litellm`, `langfuse`, `agent_state`), publication `day28_publication`.
  - `./data/debezium/register.sh` — script chạy 1 lần trong container `register-cdc` (đợi `http://connect:8083/connectors` sẵn sàng rồi `POST` connector Debezium, thoát mã `0`).
  - `./data/airflow/dags/` — chứa các DAGs Airflow.
  - `./data/contracts/` — chứa file YAML ODCS (≥15 rules).
  - `./services/pipeline/Dockerfile` — expose cổng `8000`, endpoint `/health`, `/metrics`, `/steps/{step}`, `/publication`, `/facts/{account_id}`, `/gold/region_summary`, `/tables`, `/lineage/events`.
- **Thành viên 2:**
  - `./infra/litellm/config.yaml` — cấu hình LiteLLM (`llm`, `embed`, `mcp_servers`, Prometheus + Langfuse callbacks).
  - `./services/mcp-data/Dockerfile` — expose cổng `8000`, `/health`, `/metrics`, `/mcp`.
  - `./services/mcp-knowledge/Dockerfile` — expose cổng `8000`, `/health`, `/metrics`, `/mcp`.
  - `./services/mcp-actions/Dockerfile` — expose cổng `8000`, `/health`, `/metrics`, `/mcp`.
  - `./services/research-agent/Dockerfile` — expose cổng `8000`, `/health`, `/metrics`, `/.well-known/agent-card.json`, `POST /`.
  - `./observability/prometheus/prometheus.yml` & `./observability/prometheus/slo.yaml`.
  - `./observability/grafana/provisioning/` (datasources + dashboards JSON ≥12 panels).

### B. DNS nội bộ, cổng & Authentication
- **LiteLLM:** `http://litellm:4000` (host `127.0.0.1:28108`). Scrape metrics tại **`litellm:4000/metrics/`** (có dấu `/` cuối).
- **MCP qua LiteLLM:** `POST http://litellm:4000/mcp` (chuyển tiếp JWT người dùng qua header `Authorization` và `x-mcp-data-authorization`, `x-mcp-knowledge-authorization`, `x-mcp-actions-authorization`).
- **3 MCP trực tiếp (mạng `agents-net`):** `http://mcp-data:8000/mcp`, `http://mcp-knowledge:8000/mcp`, `http://mcp-actions:8000/mcp`. Mỗi MCP tự verify JWT `HS256`, `iss="vin-day28"`, secret `JWT_SECRET` (cấm `alg=none`, bắt buộc `exp`, `sub`, `role`).
- **Research Agent (A2A):** `http://research-agent:8000` (host `127.0.0.1:28111`), yêu cầu `Authorization: Bearer $A2A_TOKEN` cho `POST /`.
- **Pipeline:** `http://pipeline:8000` (host `127.0.0.1:28116`), yêu cầu `Authorization: Bearer $PIPELINE_TOKEN` cho `POST /steps/*`.
- **Sandbox Runner:** `http://sandbox-runner:8000` (chỉ nội bộ `agents-net`), yêu cầu `Authorization: Bearer $SANDBOX_TOKEN`.

### C. Danh sách Metrics cố định (để Prometheus/Grafana khớp)
- `day28_agent_chats_total{outcome}`
- `day28_agent_chat_seconds` (histogram)
- `day28_agent_tool_denied_total{tool,role}`
- `day28_pipeline_steps_total{step,outcome}`
- `day28_pipeline_gold_version`
- `day28_pipeline_published_seconds`
- `day28_pipeline_cdc_delay_seconds`
- `day28_sandbox_runs_total{outcome}`
- `day28_a2a_tasks_total{outcome}`

---

## 4. Quy trình Git bắt buộc (Tránh mất 8đ mục G)

1. Nhánh `main` chỉ nhận code qua **Pull Request** có ít nhất 1 thành viên khác review & approve.
2. Đặt tên nhánh theo vai:
   - TV1: `feat/cp1-cp3-data-lakehouse`
   - TV2: `feat/cp4-cp6-gateway-obs`
   - TV3: `feat/cp5-cp7-platform-agent`
3. **Không** commit `.env`, `.llm.env`, `models/`, hoặc file chứa API key. Chạy `python scripts/verify.py --secrets` trước mỗi lần push.
4. **Không** `git push --force` hay squash xóa lịch sử commit của thành viên.
