param(
  [string]$ProjectRoot = "",
  [string]$HostAddress = "127.0.0.1",
  [int]$Port = 8765,
  [switch]$Mock,
  [switch]$SelfTest,
  [switch]$KeepCodexEnv
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([Console]::OutputEncoding.WebName -ne "utf-8") {
  [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
}

$BridgeRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
  $ProjectRoot = Join-Path $PSScriptRoot "..\agent"
}
$ServerScript = Join-Path $BridgeRoot "server.py"
$IndexFile = Join-Path $BridgeRoot "static\index.html"

if (-not (Test-Path -Path $ServerScript)) {
  throw "Mingli web bridge server not found: $ServerScript"
}
if (-not (Test-Path -Path $IndexFile)) {
  throw "Mingli web frontend not found: $IndexFile"
}
if (-not (Test-Path -Path $ProjectRoot)) {
  throw "Destiny project root not found: $ProjectRoot"
}

# Opening WillFate again reuses its healthy backend, without starting another
# worker or touching the current service's in-flight task state.
if (-not $SelfTest -and -not $Mock) {
  try {
    $ExistingWillFate = Invoke-RestMethod -Uri "http://${HostAddress}:$Port/api/health" -TimeoutSec 2
    if ($ExistingWillFate.ok -and $ExistingWillFate.service -eq "mingli-local") {
      Write-Host "WillFate is already running at http://${HostAddress}:$Port/"
      return
    }
  } catch {
    # The Python server performs the authoritative exclusive bind check.
  }
}

function Start-DestinyNeo4jIfAvailable {
  try {
    $Docker = (Get-Command docker -ErrorAction Stop).Source
  } catch {
    Write-Warning "Docker is unavailable; the web UI will show memory-store reconnect controls."
    return
  }

  # Windows PowerShell turns native stderr into an ErrorRecord. Temporarily
  # relax ErrorActionPreference so an unavailable Docker daemon can degrade
  # gracefully instead of terminating the whole web launcher.
  $previousErrorActionPreference = $ErrorActionPreference
  try {
    $ErrorActionPreference = "Continue"
    $containerLine = & $Docker ps -a --filter "name=^/destiny-neo4j$" --format "{{.Names}}`t{{.State}}" 2>$null
    $dockerExitCode = $LASTEXITCODE
  } catch {
    $containerLine = $null
    $dockerExitCode = 1
  } finally {
    $ErrorActionPreference = $previousErrorActionPreference
  }

  if ($dockerExitCode -ne 0) {
    Write-Warning "Docker did not respond; the web UI will show memory-store reconnect controls."
    return
  }
  if (-not $containerLine) {
    Write-Host "destiny-neo4j container not found; reconnect/admin start can create it after the bridge is running."
    return
  }

  $parts = $containerLine -split "`t", 2
  $state = if ($parts.Count -gt 1) { $parts[1].Trim().ToLowerInvariant() } else { "" }
  if ($state -eq "running") {
    Write-Host "destiny-neo4j is already running."
    return
  }

  Write-Host "Starting destiny-neo4j container..."
  $previousErrorActionPreference = $ErrorActionPreference
  try {
    $ErrorActionPreference = "Continue"
    $startOutput = & $Docker start destiny-neo4j 2>$null
    $dockerExitCode = $LASTEXITCODE
  } catch {
    $startOutput = $null
    $dockerExitCode = 1
  } finally {
    $ErrorActionPreference = $previousErrorActionPreference
  }

  if ($startOutput) {
    $startOutput | Out-Host
  }
  if ($dockerExitCode -ne 0) {
    Write-Warning "Could not start destiny-neo4j; the web UI will allow a manual reconnect attempt."
  }
}

$Python = (Get-Command python -ErrorAction Stop).Source
$env:DESTINY_PROJECT_ROOT = $ProjectRoot
$env:MINGLI_LOCAL_LOAD_PROTECTION_ENABLED = "false"
$env:DESTINY_CODEX_MODEL = if ($env:DESTINY_CODEX_MODEL) { $env:DESTINY_CODEX_MODEL } else { "gpt-5.6-terra" }
$env:DESTINY_CODEX_FALLBACK_MODEL = if ($env:DESTINY_CODEX_FALLBACK_MODEL) { $env:DESTINY_CODEX_FALLBACK_MODEL } else { "gpt-5.6-terra" }
$env:DESTINY_CODEX_REASONING_EFFORT = if ($env:DESTINY_CODEX_REASONING_EFFORT) { $env:DESTINY_CODEX_REASONING_EFFORT } else { "high" }
$env:DESTINY_CODEX_CHAT_REASONING_EFFORT = if ($env:DESTINY_CODEX_CHAT_REASONING_EFFORT) { $env:DESTINY_CODEX_CHAT_REASONING_EFFORT } else { "high" }
$env:DESTINY_CODEX_READING_REASONING_EFFORT = if ($env:DESTINY_CODEX_READING_REASONING_EFFORT) { $env:DESTINY_CODEX_READING_REASONING_EFFORT } else { "high" }
$env:DESTINY_LLM_TIMEOUT = if ($env:DESTINY_LLM_TIMEOUT) { $env:DESTINY_LLM_TIMEOUT } else { "300" }
$env:DESTINY_CHAT_LLM_TIMEOUT = if ($env:DESTINY_CHAT_LLM_TIMEOUT) { $env:DESTINY_CHAT_LLM_TIMEOUT } else { "420" }
$env:DESTINY_READING_LLM_TIMEOUT = if ($env:DESTINY_READING_LLM_TIMEOUT) { $env:DESTINY_READING_LLM_TIMEOUT } else { "600" }
$WillfateHome = Join-Path $HOME ".willfate"
$DeepseekAgentHome = Join-Path $WillfateHome "deepseek-agent"
$deepseekAgentEnvPath = Join-Path $DeepseekAgentHome ".env"
$deepseekAgentConfigPath = Join-Path $DeepseekAgentHome "home\.deepseek\config.toml"
if (-not $env:DEEPSEEK_API_KEY -and (Test-Path -LiteralPath $deepseekAgentEnvPath)) {
  foreach ($line in Get-Content -LiteralPath $deepseekAgentEnvPath) {
    $trimmed = $line.Trim()
    if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
    $parts = $trimmed -split "=", 2
    if ($parts.Count -eq 2 -and $parts[0].Trim() -eq "DEEPSEEK_API_KEY") {
      $env:DEEPSEEK_API_KEY = $parts[1].Trim().Trim('"').Trim("'")
      break
    }
  }
}
$codewhaleDeepseekBaseUrl = ""
if (Test-Path -LiteralPath $deepseekAgentConfigPath) {
  $baseUrlLine = Get-Content -LiteralPath $deepseekAgentConfigPath | Where-Object { $_ -match '^\s*base_url\s*=' } | Select-Object -First 1
  if ($baseUrlLine) {
    $codewhaleDeepseekBaseUrl = (($baseUrlLine -split "=", 2)[1]).Trim().Trim('"').Trim("'")
  }
}
$env:MINGLI_DEEPSEEK_IMMEDIATE_MODEL = if ($env:MINGLI_DEEPSEEK_IMMEDIATE_MODEL) { $env:MINGLI_DEEPSEEK_IMMEDIATE_MODEL } else { "deepseek-v4-pro" }
$env:MINGLI_DEEPSEEK_SUPERVISION_MODEL = if ($env:MINGLI_DEEPSEEK_SUPERVISION_MODEL) { $env:MINGLI_DEEPSEEK_SUPERVISION_MODEL } else { "deepseek-v4-pro" }
$env:MINGLI_DEEPSEEK_CODEWHALE_WORKER_EXEC = if ($env:MINGLI_DEEPSEEK_CODEWHALE_WORKER_EXEC) { $env:MINGLI_DEEPSEEK_CODEWHALE_WORKER_EXEC } else { Join-Path $DeepseekAgentHome "scripts\worker-exec.ps1" }
$env:MINGLI_DEEPSEEK_CODEWHALE_WORKSPACE_ROOT = if ($env:MINGLI_DEEPSEEK_CODEWHALE_WORKSPACE_ROOT) { $env:MINGLI_DEEPSEEK_CODEWHALE_WORKSPACE_ROOT } else { Join-Path $DeepseekAgentHome "workspaces\willfate" }
$env:MINGLI_DEEPSEEK_CHAT_LLM_TIMEOUT = if ($env:MINGLI_DEEPSEEK_CHAT_LLM_TIMEOUT) { $env:MINGLI_DEEPSEEK_CHAT_LLM_TIMEOUT } else { "420" }
$env:MINGLI_DEEPSEEK_READING_LLM_TIMEOUT = if ($env:MINGLI_DEEPSEEK_READING_LLM_TIMEOUT) { $env:MINGLI_DEEPSEEK_READING_LLM_TIMEOUT } else { "600" }
$env:MINGLI_DEEPSEEK_BASE_URL = if ($env:MINGLI_DEEPSEEK_BASE_URL) { $env:MINGLI_DEEPSEEK_BASE_URL } elseif ($codewhaleDeepseekBaseUrl) { $codewhaleDeepseekBaseUrl } else { "https://api.deepseek.com/beta" }
$env:MINGLI_DEEPSEEK_API_KEY = if ($env:MINGLI_DEEPSEEK_API_KEY) { $env:MINGLI_DEEPSEEK_API_KEY } elseif ($env:DEEPSEEK_API_KEY) { $env:DEEPSEEK_API_KEY } else { "" }
$env:MINGLI_DEEPSEEK_OPENAI_MODEL = if ($env:MINGLI_DEEPSEEK_OPENAI_MODEL) { $env:MINGLI_DEEPSEEK_OPENAI_MODEL } else { "deepseek-v4-pro" }
$env:MINGLI_NON_PRIMARY_SUPERVISION_ENABLED = if ($env:MINGLI_NON_PRIMARY_SUPERVISION_ENABLED) { $env:MINGLI_NON_PRIMARY_SUPERVISION_ENABLED } else { "1" }
$env:MINGLI_NON_PRIMARY_REASONING_EFFORT = if ($env:MINGLI_NON_PRIMARY_REASONING_EFFORT) { $env:MINGLI_NON_PRIMARY_REASONING_EFFORT } else { "low" }
$env:MINGLI_NON_PRIMARY_READING_REASONING_EFFORT = if ($env:MINGLI_NON_PRIMARY_READING_REASONING_EFFORT) { $env:MINGLI_NON_PRIMARY_READING_REASONING_EFFORT } else { "medium" }
$env:MINGLI_NON_PRIMARY_CHAT_LLM_TIMEOUT = if ($env:MINGLI_NON_PRIMARY_CHAT_LLM_TIMEOUT) { $env:MINGLI_NON_PRIMARY_CHAT_LLM_TIMEOUT } else { "120" }
$env:MINGLI_NON_PRIMARY_READING_LLM_TIMEOUT = if ($env:MINGLI_NON_PRIMARY_READING_LLM_TIMEOUT) { $env:MINGLI_NON_PRIMARY_READING_LLM_TIMEOUT } else { "420" }
$env:MINGLI_GPT_CHAT_LLM_TIMEOUT = if ($env:MINGLI_GPT_CHAT_LLM_TIMEOUT) { $env:MINGLI_GPT_CHAT_LLM_TIMEOUT } else { "900" }
$env:MINGLI_GPT_READING_LLM_TIMEOUT = if ($env:MINGLI_GPT_READING_LLM_TIMEOUT) { $env:MINGLI_GPT_READING_LLM_TIMEOUT } else { "900" }
$env:MINGLI_GPT_DAILY_LOG_REVIEW_MODEL = if ($env:MINGLI_GPT_DAILY_LOG_REVIEW_MODEL) { $env:MINGLI_GPT_DAILY_LOG_REVIEW_MODEL } else { "gpt-5.6-terra" }
$env:MINGLI_GPT_DAILY_LOG_REVIEW_ENABLED = if ($env:MINGLI_GPT_DAILY_LOG_REVIEW_ENABLED) { $env:MINGLI_GPT_DAILY_LOG_REVIEW_ENABLED } else { "1" }
$env:MINGLI_GPT_DAILY_LOG_REVIEW_REASONING_EFFORT = if ($env:MINGLI_GPT_DAILY_LOG_REVIEW_REASONING_EFFORT) { $env:MINGLI_GPT_DAILY_LOG_REVIEW_REASONING_EFFORT } else { "medium" }

if (-not $KeepCodexEnv) {
  $CodexSessionVars = @(
    "CODEX_THREAD_ID",
    "CODEX_SESSION_ID",
    "CODEX_CONVERSATION_ID",
    "CODEX_RUN_ID",
    "CODEX_TASK_ID",
    "CODEX_ACTIVE",
    "CODEX_CLI_SESSION"
  )
  foreach ($Name in $CodexSessionVars) {
    Remove-Item -Path "Env:$Name" -ErrorAction SilentlyContinue
  }
}

$RunArgs = @(
  $ServerScript,
  "--project-root", $ProjectRoot,
  "--host", $HostAddress,
  "--port", "$Port"
)

if ($Mock) {
  $RunArgs += "--mock"
}
if ($SelfTest) {
  $RunArgs += "--self-test"
}
if (-not $KeepCodexEnv) {
  $RunArgs += "--detach-codex-env"
}

& $Python @RunArgs
