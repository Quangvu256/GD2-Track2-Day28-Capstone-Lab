# Phân công công việc nhóm 3 người (Theo 3 Track & Lộ trình CP0–CP7)

Tài liệu này chốt phân công theo **3 Track độc lập** (Data & Lakehouse; Gateway, MCP, A2A & Observability; Platform, Agent Core, Sandbox & QA/Tích hợp) kết hợp lộ trình kiểm thử **CP0–CP7** và hợp đồng giao tiếp (Interface Contracts) để 3 người code song song trên 3 nhánh git mà không xung đột.

> [!IMPORTANT]
> **Cảnh báo về Rubric G (8 điểm) & Vấn đáp cá nhân:**
> Giảng viên chấm `git log --format='%an'`, lịch sử Pull Request có review chéo, bảng [TEAM.md](../TEAM.md) (MSSV + GitHub) và **vấn đáp từng thành viên**. AI không có MSSV và không tham gia vấn đáp được:
> - Nếu nhóm có **2 sinh viên + AI hỗ trợ**: một bạn phải đứng tên commit/PR cho **Track 3** và **nắm vững toàn bộ logic** trong `compose.yml`, `services/agent-api`, `services/sandbox-runner`, `tests/acceptance.py` để trả lời vấn đáp.
> - Nếu nhóm có **3 sinh viên + AI hỗ trợ**: mỗi bạn sở hữu đúng 1 Track dưới đây; bạn nhận **Track 3** tiếp nhận khung code đã dựng trên nhánh `feat/cp5-cp7-platform-agent`, review/chỉnh sửa theo nhu cầu và chủ trì tích hợp + demo.

---

## 1. Bảng phân công theo 3 Track

| Track | Phụ trách | Phạm vi sở hữu (Services, Thư mục & Checkpoints) | Điểm Rubric gắn trực tiếp |
|---|---|---|---|
| **Track 1 · Data & Lakehouse** | **Thành viên 1** | **Checkpoints: CP1 (Data Core) + CP2 + CP3**<br>• `./data/postgres-init/` (5 DB: `capstone`, `airflow`, `litellm`, `langfuse`, `agent`; 7 roles tối thiểu quyền; `wal_level=logical`; `day28_publication`)<br>• `./data/generator/` (bộ sinh dữ liệu xác định theo seed: ≥200 KH, ≥2000 đơn, ≥300 `credit_requests`, ≥40 docs gồm `min_role=analyst` và `DOC-VENDOR-07`)<br>• `./data/debezium/` (`register.sh` + JSON config 3 bảng `vin.*`)<br>• `./data/contracts/` (≥15 kiểm tra ODCS YAML trên Silver)<br>• `./data/airflow/dags/` (`cdc_pipeline` mỗi 1 phút có `ShortCircuit` + không retry khi 422; `docs_pipeline` mỗi 10 phút)<br>• `./services/pipeline/` (FastAPI + DuckDB + Delta + OpenLineage + quarantine + `docs_*` + `/metrics`)<br>• Bằng chứng: `evidence/cp2-cdc.txt`, `evidence/cp3-lakehouse.txt` | **B (22đ)** + phần Data của A, E (`/metrics` pipeline), F |
| **Track 2 · Gateway, MCP, A2A & Observability** | **Thành viên 2** | **Checkpoints: CP1 (AI Gateway) + CP4 + CP6**<br>• `./infra/litellm/config.yaml` (alias `llm` & `embed`, `vllm-embedding` 384d, virtual keys có budget, `/mcp` forward JWT, OTel → Langfuse, `/metrics/`)<br>• `./libs/auth_jwt/` (hoặc dùng chung chuẩn `HS256`, `iss="vin-day28"`)<br>• `./services/mcp-data/`, `./services/mcp-knowledge/`, `./services/mcp-actions/` (verify JWT độc lập, streamable HTTP `/mcp`, `idempotency_key` ở `mcp-actions`)<br>• `./services/research-agent/` (A2A `/.well-known/agent-card.json` công khai + `POST /` cần `A2A_TOKEN`)<br>• `./observability/prometheus/prometheus.yml` (10/10 targets, nhớ `/metrics/` cho LiteLLM) & `slo.yaml` (`PipelineStalled` dùng nhịp tim `bronze`, **không** đo từ lần publish cuối)<br>• `./observability/grafana/` (provisioning datasource + dashboard ≥12 panels)<br>• Langfuse stack (`clickhouse`, `redis`, `langfuse-web`, `langfuse-worker`)<br>• Bằng chứng: `evidence/cp1-core.txt`, `evidence/cp4-gateway.txt`, `evidence/cp6-obs.txt` | **C (16đ) + E (12đ) = 28đ** + phần Gateway/Obs của A, F |
| **Track 3 · Platform, Agent Core, Sandbox & QA/Tích hợp** | **Tôi (AI)** *(cùng bạn đứng tên PR/vấn đáp)* | **Checkpoints: CP0 + CP5 + CP7** *(Đã dựng sẵn trên nhánh `feat/cp5-cp7-platform-agent`)*<br>• `./compose.yml` (22+1 containers, 4 profiles `core/data/agents/observability`, 5 networks, `mem_limit`, bind `127.0.0.1:28101-28116`)<br>• `./Makefile` (`models`, `up`, `test`, `verify`, `stop`, `status`)<br>• `./scripts/` (`init-env.sh`, `init-env.ps1`, `download-models.py`, `wait-healthy.py`, `verify.py`)<br>• `./services/sandbox-runner/` (Docker SDK hardening, `runsc`/`runc`, `/run`, `/probe`, `/metrics`)<br>• `./services/agent-api/` (FastAPI, LangChain `create_agent`, LangGraph Postgres checkpointer, HITL `interrupt`/`resume`, `idempotency_key` ổn định theo ý định, RBAC lớp 1, system prompt chống injection, Langfuse trace `agent-chat` + `traceparent`)<br>• `./tests/acceptance.py` (10 cases, assert 3 nguồn, không hardcode) & `./tests/test_unit.py`<br>• `./docs/DATA-DECISIONS.md`, `./docs/DEMO-SCRIPT.md`, `./submission/REPORT.md` (khung báo cáo) | **A (10đ) + D (20đ) + F (12đ) = 42đ** *(cùng cả nhóm giữ G: 8đ)* |

---

## 2. Lộ trình đồng bộ theo Checkpoint (CP0 → CP7)

1. **CP0 (Cả nhóm chốt nền tảng — Track 3 chủ trì):**
   - Review & merge nhánh `feat/cp5-cp7-platform-agent` vào `main`.
   - Chạy `scripts/init-env.ps1` (hoặc `.sh`) tạo `.env` cục bộ; tạo `.llm.env` chứa `LLM_API_KEY`, `LLM_MODEL` (nạp ~5 USD, bật hard limit).
   - Chạy `make models` tải mô hình embedding 384 chiều vào `./models/`.
   - Điền thông tin 3 thành viên vào [TEAM.md](../TEAM.md).
2. **CP1 + CP2 (Song song: Track 1 & Track 2):**
   - Bật profile `core`: `docker compose --profile core up -d`.
   - Track 1 dựng Postgres init SQL + MinIO buckets (`lake`, `artifacts`, `langfuse`) + seed generator + Debezium `register-cdc`.
   - Track 2 cấu hình `litellm/config.yaml` + kiểm tra `vllm-embedding` (384d) + virtual keys.
   - Chốt bằng chứng: `evidence/cp1-core.txt`, `evidence/cp2-cdc.txt`.
3. **CP3 + CP4 (Song song: Track 1 & Track 2):**
   - Track 1 bật `core + data`: hoàn thiện `pipeline` + 2 Airflow DAGs + ≥15 contract checks → `evidence/cp3-lakehouse.txt`.
   - Track 2 bật `core + agents`: hoàn thiện 3 MCP servers + `/mcp` LiteLLM + `research-agent` → `evidence/cp4-gateway.txt`.
4. **CP5 + CP6 (Tích hợp Agent & Quan sát):**
   - Track 3 bật `core + data + agents`: nối `agent-api` + `sandbox-runner` với `pipeline`, `litellm /mcp`, `research-agent`, chạy thử 10 case → `evidence/cp5-agent.txt`.
   - Track 2 bật `observability`: xác nhận Prometheus 10/10 targets UP, test tắt `pipeline` kích hoạt `PipelineStalled`, chụp Grafana ≥12 panels và Langfuse trace `agent-chat` → `evidence/cp6-obs.txt`.
5. **CP7 (Tích hợp toàn hệ & Nộp bài — Track 3 chủ trì):**
   - Trên máy mạnh nhất (≥16 GiB RAM, Docker ≥12 GiB RAM, 6 CPU): xóa sạch volume → `make up` → `make test` **3 lần liên tiếp** (`evidence/test-run-*.txt`).
   - Chạy `python scripts/verify.py --all` và `--secrets`.
   - Hoàn thiện số liệu thật trong [submission/REPORT.md](../submission/REPORT.md) và chạy thử kịch bản ở [DEMO-SCRIPT.md](DEMO-SCRIPT.md).

---

## 3. Hợp đồng giao diện bắt buộc (Interface Contracts)

`compose.yml` và `agent-api` đã gắn cứng các đường dẫn, tên host nội bộ, cổng và biến môi trường sau. **Track 1 và Track 2 phải giữ đúng tên này để `make up` chạy ngay không cần sửa compose:**

### A. Đường dẫn file mà `compose.yml` mount / build
- **Track 1 (Data & Lakehouse):**
  - `./data/postgres-init/*.sql` (hoặc `.sh`) — chạy khi Postgres volume rỗng, tạo 5 DB (`capstone`, `airflow`, `litellm`, `langfuse`, `agent`), 7 roles (`cdc`, `ingest`, `agent_app`, `airflow`, `litellm`, `langfuse`, `agent_state`), publication `day28_publication`.
  - `./data/debezium/register.sh` — script chạy 1 lần trong container `register-cdc` (đợi `http://connect:8083/connectors` sẵn sàng rồi `POST` connector Debezium, thoát mã `0`).
  - `./data/airflow/dags/` — chứa 2 DAGs Airflow (`cdc_pipeline`, `docs_pipeline`).
  - `./data/contracts/` — chứa file YAML ODCS (≥15 rules).
  - `./services/pipeline/Dockerfile` — expose cổng `8000`, endpoint `/health`, `/metrics`, `/steps/{step}`, `/publication`, `/facts/{account_id}`, `/gold/region_summary`, `/tables`, `/lineage/events`.
- **Track 2 (Gateway, MCP, A2A & Obs):**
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
2. Đặt tên nhánh theo Track:
   - Track 1 (Data & Lakehouse): `feat/track1-data-lakehouse`
   - Track 2 (Gateway, MCP, A2A & Obs): `feat/track2-gateway-obs`
   - Track 3 (Platform, Agent, Sandbox & QA): `feat/cp5-cp7-platform-agent` *(đã mở sẵn)*
3. **Không** commit `.env`, `.llm.env`, `models/`, hoặc file chứa API key. Chạy `python scripts/verify.py --secrets` trước mỗi lần push.
4. **Không** `git push --force` hay squash xóa lịch sử commit của thành viên.
