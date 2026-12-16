# Capstone Day 28 · Trợ lý dữ liệu nội bộ

Nền tảng trợ lý dữ liệu nội bộ chạy bằng Docker Compose (22+ containers), tích hợp Postgres (CRM/ERP) -> Debezium CDC -> Kafka -> Lakehouse Delta (Bronze/Silver/Gold + Data Contract + OpenLineage) -> Qdrant (RAG lọc theo vai trò) -> LiteLLM Gateway -> 3 MCP Servers + Research Agent (A2A) + Sandbox Runner -> Agent API (LangGraph HITL + memory Postgres) + Prometheus/Grafana/Langfuse.

## Thành viên nhóm

| Họ tên | MSSV | GitHub | Vai chính | Vai phụ |
|---|---|---|---|---|
| Nguyễn Thị Thanh Bình | 2A202603497 | `@ThanhBinh101` | Data (Track 1: Postgres, Debezium, Kafka, Airflow, Delta, Contract, Lineage, Qdrant) | Kiểm thử dữ liệu |
| Nguyễn Ngọc Vinh | 2A202603877 | `@cuakicuc4444` | Gateway/Tools & Observability (Track 2: LiteLLM, JWT/RBAC, 3 MCP, A2A, Prometheus, Grafana, Langfuse) | Review bảo mật |
| Vũ Trọng Quang | 2A202603535 | `@Quangvu256` | Platform, Agent & Tích hợp/Báo cáo (Track 3: Compose, Makefile, Agent API, Sandbox, QA/Acceptance) | Demo E2E |

## Chạy từ máy trống (<= 10 lệnh)

Yêu cầu: Docker Desktop cấp **>= 12 GiB RAM (khuyến nghị 14–16 GiB), 6 CPU**, Python >= 3.11.

```bash
git clone https://github.com/Quangvu256/GD2-Track2-Day28-Capstone-Lab.git && cd GD2-Track2-Day28-Capstone-Lab
bash scripts/init-env.sh                 # Hoặc trên Windows: powershell -ExecutionPolicy Bypass -File scripts/init-env.ps1
cat <<'EOF' > .llm.env && chmod 600 .llm.env
LLM_API_KEY=<YOUR_PROVIDER_KEY>
LLM_MODEL=<PROVIDER_MODEL_ID>            # Ví dụ: openrouter/anthropic/claude-haiku-4.5 hoặc openai/gpt-4o-mini
EOF
make models                              # Tải model embedding 384d vào ./models/ (chỉ 1 lần)
make up                                  # Dựng 4 profiles, chờ healthy, bootstrap CDC/Gold/Qdrant
make test                                # Chạy bộ test chấp nhận 10 cases
make verify                              # Kiểm tra bảo mật & các chặng CP0–CP7
make status                              # Xem trạng thái các container
make stop                                # Dừng hệ thống
```

## Kiến trúc & Bảng cổng (`127.0.0.1`)

![Tổng quan kiến trúc](assets/diagrams/overview.png)

| Service | Cổng host (`127.0.0.1`) | Mô tả |
|---|---|---|
| `agent-api` | `28101` | FastAPI + LangChain/LangGraph Agent API (`/chat`, `/chat/resume`, `/tools/call`) |
| `airflow` | `28102` | Apache Airflow Web UI (`cdc_pipeline`, `docs_pipeline`) |
| `minio` | `28103` (S3) / `28104` (Console) | Object storage (`lake`, `artifacts`, `langfuse`) |
| `grafana` | `28105` | Grafana Dashboards (`day28` ≥ 12 panels) |
| `prometheus` | `28106` | Prometheus metrics & SLO alerts (10/10 targets) |
| `qdrant` | `28107` | Vector DB (`docs` collection, lọc `min_role`) |
| `litellm` | `28108` | AI Gateway (`llm`, `embed`, `/mcp`, `/metrics/`) |
| `langfuse-web` | `28109` | Langfuse tracing UI (`agent-chat` + LiteLLM OTel) |
| `research-agent` | `28111` | A2A Research Agent (`/.well-known/agent-card.json`) |
| `mcp-data` | `28112` | MCP Server đọc CRM/ERP/Gold/Lineage |
| `mcp-knowledge` | `28113` | MCP Server tìm kiếm tài liệu Qdrant |
| `mcp-actions` | `28114` | MCP Server tạo `credit_request` idempotent |
| `connect` | `28115` | Debezium Kafka Connect REST API |
| `pipeline` | `28116` | Lakehouse Pipeline API (Bronze/Silver/Contract/Gold/Publish/Docs) |

## Tài liệu tham chiếu

- [TEAM.md](TEAM.md) · [submission/REPORT.md](submission/REPORT.md)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/DATA-DECISIONS.md](docs/DATA-DECISIONS.md) · [docs/DEMO-SCRIPT.md](docs/DEMO-SCRIPT.md)
- [docs/SERVICES.md](docs/SERVICES.md) · [docs/DATA-SPEC.md](docs/DATA-SPEC.md) · [docs/API-SPEC.md](docs/API-SPEC.md)
