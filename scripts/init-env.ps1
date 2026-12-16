Param(
    [string]$EnvFile = ".env",
    [string]$ExampleFile = ".env.example"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $ExampleFile)) {
    throw "Missing $ExampleFile"
}

if (-not (Test-Path $EnvFile)) {
    New-Item -ItemType File -Path $EnvFile | Out-Null
}

function New-HexSecret([int]$Bytes = 16) {
    $buf = New-Object byte[] $Bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buf)
    return ($buf | ForEach-Object { $_.ToString("x2") }) -join ""
}

$existing = @{}
foreach ($line in Get-Content $EnvFile) {
    if ($line -match '^\s*#' -or $line -match '^\s*$') { continue }
    $parts = $line -split '=', 2
    if ($parts.Count -eq 2 -and $parts[1].Trim() -ne "") {
        $existing[$parts[0].Trim()] = $parts[1].Trim()
    }
}

function Ensure-Var([string]$Key, [string]$Value) {
    if (-not $existing.ContainsKey($Key)) {
        Add-Content -Path $EnvFile -Value "$Key=$Value"
        $existing[$Key] = $Value
    }
}

foreach ($line in Get-Content $ExampleFile) {
    if ($line -match '^\s*#' -or $line -match '^\s*$') { continue }
    $parts = $line -split '=', 2
    $key = $parts[0].Trim()
    if ($key -in @("LLM_API_KEY", "LLM_MODEL")) { continue }
    Ensure-Var $key (New-HexSecret 16)
}

Ensure-Var "MINIO_ROOT_USER" "minioadmin"
Ensure-Var "ADMIN_PASSWORD" (New-HexSecret 16)
Ensure-Var "CLICKHOUSE_PASSWORD" (New-HexSecret 16)
Ensure-Var "REDIS_PASSWORD" (New-HexSecret 16)
Ensure-Var "LANGFUSE_ENCRYPTION_KEY" (New-HexSecret 32)
Ensure-Var "LANGFUSE_INIT_PROJECT_PUBLIC_KEY" ("pk-lf-" + (New-HexSecret 8))
Ensure-Var "LANGFUSE_INIT_PROJECT_SECRET_KEY" ("sk-lf-" + (New-HexSecret 8))

if (-not (Test-Path ".work")) {
    New-Item -ItemType Directory -Path ".work" | Out-Null
}
[System.IO.File]::WriteAllText(
    (Join-Path (Resolve-Path ".work").Path "qdrant_api_key"),
    $existing["QDRANT_API_KEY"],
    [System.Text.UTF8Encoding]::new($false)
)
[System.IO.File]::WriteAllText(
    (Join-Path (Resolve-Path ".work").Path "litellm_master_key"),
    $existing["LITELLM_MASTER_KEY"],
    [System.Text.UTF8Encoding]::new($false)
)

Write-Host "Initialized $EnvFile idempotently. Create .llm.env with LLM_API_KEY and LLM_MODEL before running make up."
