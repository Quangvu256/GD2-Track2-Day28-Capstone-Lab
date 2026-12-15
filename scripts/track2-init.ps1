param(
    [Parameter(Mandatory)]
    [string]$Model,
    [string]$LangfuseEmail = 'track2@example.test'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$encoding = [Text.UTF8Encoding]::new($false)
$envPath = Join-Path $root '.env'
$llmPath = Join-Path $root '.llm.env'

function New-Track2Secret {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}

$names = @(
    'PG_ADMIN_PASSWORD', 'APP_DB_PASSWORD', 'LITELLM_DB_PASSWORD', 'LANGFUSE_DB_PASSWORD',
    'MINIO_ROOT_PASSWORD', 'QDRANT_API_KEY', 'JWT_SECRET', 'PIPELINE_TOKEN', 'A2A_TOKEN',
    'CLICKHOUSE_PASSWORD', 'REDIS_PASSWORD', 'LANGFUSE_NEXTAUTH_SECRET', 'LANGFUSE_SALT',
    'LANGFUSE_ENCRYPTION_KEY', 'LANGFUSE_USER_PASSWORD', 'GRAFANA_ADMIN_PASSWORD'
)
$values = [ordered]@{}
foreach ($name in $names) { $values[$name] = New-Track2Secret }
$values['LITELLM_MASTER_KEY'] = 'sk-' + (New-Track2Secret)
$values['LANGFUSE_PUBLIC_KEY'] = 'pk-lf-' + (New-Track2Secret)
$values['LANGFUSE_SECRET_KEY'] = 'sk-lf-' + (New-Track2Secret)
$values['LANGFUSE_USER_EMAIL'] = $LangfuseEmail

$lines = @()
if (Test-Path -LiteralPath $envPath) {
    $lines = @([IO.File]::ReadAllLines($envPath))
}
foreach ($name in $values.Keys) {
    $pattern = '^\s*' + [regex]::Escape($name) + '\s*='
    $existing = @($lines | Where-Object { $_ -match $pattern })
    if ($existing.Count -gt 0 -and ($existing[-1] -split '=', 2)[1].Trim()) { continue }
    $lines = @($lines | Where-Object { $_ -notmatch $pattern })
    $lines += "$name=$($values[$name])"
}
[IO.File]::WriteAllLines($envPath, [string[]]$lines, $encoding)

if (-not (Test-Path -LiteralPath $llmPath)) {
    if ($Model -notmatch '^[a-zA-Z0-9][a-zA-Z0-9_./:-]+$') { throw 'Invalid model identifier' }
    $secureKey = Read-Host 'LLM API key' -AsSecureString
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    try {
        $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
        if ($key -notmatch '^[a-zA-Z0-9_.-]+$') { throw 'Invalid or empty API key' }
        [IO.File]::WriteAllLines($llmPath, [string[]]@("LLM_MODEL=$Model", "LLM_API_KEY=$key"), $encoding)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    }
}

Write-Host 'Track 2 environment files are ready.'
