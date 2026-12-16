# Track 2 · Thành viên 2

Chạy các lệnh dưới đây trong PowerShell tại thư mục repo, sau khi mở Docker Desktop ở chế độ Linux containers. Lệnh khởi tạo tạo bí mật ngẫu nhiên và giữ các giá trị hiện có trong `.env`. Chọn mã model theo nhà cung cấp của nhóm. Ví dụ dưới đây dùng Gemini 3.8 Flash qua Google AI Studio. Script sẽ hỏi API key khi tạo `.llm.env`.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\track2-init.ps1 -Model 'gemini/gemini-3.8-flash'
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install huggingface_hub
.\.venv\Scripts\hf.exe download intfloat/multilingual-e5-small model.safetensors config.json tokenizer.json tokenizer_config.json special_tokens_map.json sentencepiece.bpe.model modules.json sentence_bert_config.json 1_Pooling/config.json --local-dir .\models\multilingual-e5-small
```

Chỉ LiteLLM đọc `.llm.env`. Nếu đã tạo file trước đó, mở file và cập nhật `LLM_MODEL=gemini/gemini-3.8-flash` cùng `LLM_API_KEY` lấy từ Google AI Studio. Nếu LiteLLM đang chạy, dùng `docker compose @stack up -d --force-recreate litellm` sau khi khai báo `$stack` theo phần dưới. [Cấu hình Gemini trong LiteLLM](https://docs.litellm.ai/docs/providers/gemini) Nếu nhóm dùng OpenRouter, đặt `LLM_MODEL` theo dạng `openrouter/<provider>/<model>` và dùng key OpenRouter trong file đó. Sau khi tải model, vLLM đọc từ thư mục `models` trên mạng Docker nội bộ `models`. Hai dịch vụ trên mạng này là vLLM và LiteLLM.

## Chạy riêng phần thành viên 2

```powershell
$stack = @('-f', 'compose.track2.yaml', '-f', 'compose.track2.local.yaml')
docker compose @stack config --quiet
docker compose @stack up -d --build
docker compose @stack ps -a
```

Đợi LiteLLM, vLLM và các service báo `healthy`. `track2-keys`, `track2-local-db` và `track2-local-bucket` là job khởi tạo và cần thoát mã 0.

```powershell
docker compose @stack --profile track2-smoke run --rm --no-deps track2-smoke
Invoke-RestMethod 'http://127.0.0.1:28111/.well-known/agent-card.json'
$targets = (Invoke-RestMethod 'http://127.0.0.1:28106/api/v1/targets').data.activeTargets
$targets | Select-Object @{N='Service'; E={$_.labels.job}}, health, lastError
```

Bài kiểm tra trên dùng vLLM cục bộ và kiểm tra JWT qua LiteLLM, quyền viewer, danh sách 8 tool và cổng A2A. Ba target `agent-api`, `pipeline` và `sandbox-runner` cần service của nhóm. Overlay local tạo schema CRM/ERP rỗng và Qdrant rỗng. Các bài test Gold, tra cứu chính sách, tạo yêu cầu hạn mức và A2A có nguồn cần dữ liệu của nhóm.

| Giao diện | Địa chỉ | Đăng nhập |
|---|---|---|
| Prometheus | http://127.0.0.1:28106/targets | |
| Grafana | http://127.0.0.1:28105/d/day28-track2 | `admin` và `GRAFANA_ADMIN_PASSWORD` trong `.env` |
| Langfuse | http://127.0.0.1:28109 | `LANGFUSE_USER_EMAIL` và `LANGFUSE_USER_PASSWORD` trong `.env` |

Khi cần xem lỗi khởi động hoặc dừng stack, dùng các lệnh sau. Volume dữ liệu được giữ lại.

```powershell
docker compose @stack logs --tail 100 litellm vllm-embedding track2-keys langfuse-web langfuse-worker
docker compose @stack stop
```

## Ghép với Compose của nhóm

Dùng `compose.track2.yaml` cùng file Compose chung, bỏ overlay `compose.track2.local.yaml`. Dùng chung tên mạng `agents-net`, `core-net`, `obs-net` và `sandbox-net` trong cùng Compose project. Xem lại đường dẫn bind mount nếu file Compose chính nằm ngoài gốc repo.

- **Postgres và MinIO.** Postgres cần DB `capstone`, `litellm`, `langfuse`, user `agent_app`, `litellm`, `langfuse` với các mật khẩu tương ứng trong `.env`. Cấp `agent_app` quyền SELECT CRM/ERP và INSERT bảng `erp.credit_requests`. Tạo bucket MinIO `langfuse`. Các dependency khởi tạo DB và bucket cần có trong Compose chung.
- **Pipeline.** Gắn volume `track2-pipeline-key:/keys:ro` và đọc bearer key từ `/keys/pipeline` bằng UID 65534 hoặc root. Dùng LiteLLM `http://litellm:4000`, alias `embed`, và lưu tài liệu vào collection `docs` (Cosine, 384 chiều, payload chứa `id` hoặc `doc_id`, `title`, `category`, `min_role`, `content`). Với E5, prefix văn bản cần lập chỉ mục bằng `passage: `. Trả `gold_version` trong cùng kết quả của `/facts/{account_id}` và `/gold/region_summary`. Tăng bộ đếm bronze với `outcome="ok"` cả khi `changed=false` để SLO nhận heartbeat.
- **Agent API.** Đưa package `day28` từ `services/track2/day28` vào image, dùng cùng `JWT_SECRET`, gắn `track2-agent-key:/keys:ro` và đọc `/keys/agent-api` bằng UID 65534 hoặc root. Dùng `auth.verify` và `auth.authorize` trước mỗi lần dispatch, trả 403 cho lỗi quyền và 404 cho tool lạ. Dùng `gateway.gateway_session` để mở `/mcp` và `gateway.visible_tools` để lọc schema theo vai trò. Nếu cache schema, tách theo vai trò và dùng TTL khoảng 5 phút. Chỉ gọi `create_credit_request` sau khi người dùng duyệt trong HITL. Đọc kết quả A2A từ `http://research-agent:28111/` bằng `A2A_TOKEN`.
- **Trace và metric.** Agent API tham gia `obs-net`, dùng `LANGFUSE_HOST=http://langfuse-web:3000` cùng public/secret key của project. Bọc chat/resume trong `telemetry.chat_trace(sub, thread_id)` và từng bước phân quyền/gọi tool trong `telemetry.tool_trace(tool, role)`. Dùng `telemetry.traced_headers` cho lời gọi LiteLLM và expose registry mặc định của `prometheus_client` ở `/metrics`. LiteLLM gửi trace OTel qua callback `langfuse_otel`. [LiteLLM Langfuse OTel](https://docs.litellm.ai/docs/observability/langfuse_otel_integration)
- **Sandbox runner.** Prometheus mặc định scrape `sandbox-runner:28117/metrics` qua `sandbox-net`. Nếu nhóm chọn cổng nội bộ khác, cập nhật `config/track2/prometheus/prometheus.yml`.

Sau khi nạp tài liệu, có thể chạy một lượt A2A thật với model của nhóm. Lệnh sau đọc token từ file môi trường và giữ trong biến PowerShell.

```powershell
$tokenLine = Select-String -Path '.env' -Pattern '^A2A_TOKEN=' | Select-Object -Last 1
$token = ($tokenLine.Line -split '=', 2)[1].Trim()
$body = @{
    jsonrpc = '2.0'
    id = 1
    method = 'message/send'
    params = @{
        message = @{
            messageId = [guid]::NewGuid().ToString()
            role = 'user'
            parts = @(@{ kind = 'text'; text = 'Tìm trần hạn mức theo phân khúc' })
        }
    }
} | ConvertTo-Json -Depth 8
$a2a = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:28111/' -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($body))
$a2a.result.status
$a2a.result.artifacts | ConvertTo-Json -Depth 8
```

Khi ghép xong, chạy lại lệnh xem target để kiểm tra đủ 10/10 UP. Gửi vài lượt chat có gọi tool để Grafana có dữ liệu và mở trace `agent-chat` theo session `<sub>:<thread_id>` để kiểm tra span `CHAT` và `TOOL`. Các panel latency/rate cần ít nhất hai mẫu scrape và các panel theo vai trò cần phát sinh lượt từ chối thật.
