param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet("ask", "ask-with-image", "search", "remember", "stats", "ocr-health", "llm-health", "personalization-health", "governance-health", "external-corpus-governance", "graph-health", "graph-init", "graph-smoke", "graph-cleanup-test-run", "subject-policy", "book-vector-health", "book-vector-search", "context-pack", "external-capabilities", "mcp-health", "renhuai-health", "renhuai-profile-chart", "divination-snapshot", "eval-set", "snapshot", "audit-target-library", "ingest-target-library", "profile-get", "profile-import", "case-review")]
  [string]$Command,

  [string]$Question,
  [string]$Image,
  [int]$TopK = 8,
  [string]$Text,
  [string]$Tags = "",
  [string]$Source = "codex-mingli",
  [string]$Out,
  [string]$ProfileId = "primary",
  [string]$CaseKey = "default",
  [string]$Query = "",
  [string]$FileExt = "",
  [string]$Mode = "",
  [ValidateSet("on", "off", "keep")]
  [string]$TestSubjects = "keep",
  [string]$TestRunId = "test-2026-05-04-zhangsan",
  [switch]$DryRun,
  [switch]$WriteGraph
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$mainScript = Join-Path $projectRoot "studio_agent.py"
if (-not (Test-Path $mainScript)) {
  throw "Destiny Studio entry script not found: $mainScript"
}

$mingliName = [string]([char]0x6D4B) + [string]([char]0x547D)
$booksName = $mingliName + [string]([char]0x4E66) + [string]([char]0x7C4D)
$baseRoot = if ($env:WILLFATE_HOME) { $env:WILLFATE_HOME } else { Join-Path $HOME ".willfate" }
$memoryRoot = Join-Path $baseRoot "memory_store"
$booksRoot = Join-Path $baseRoot $booksName
$dbPath = Join-Path $memoryRoot "memory.db"
$memoryDbPath = Join-Path $memoryRoot "personal_memory.db"
$bookDbPath = Join-Path $memoryRoot "books.db"

$env:DESTINY_BASE_DIR = if ($env:DESTINY_BASE_DIR) { $env:DESTINY_BASE_DIR } else { $baseRoot }
$env:DESTINY_BOOKS_DIR = if ($env:DESTINY_BOOKS_DIR) { $env:DESTINY_BOOKS_DIR } else { $booksRoot }
$env:DESTINY_MEMORY_DIR = if ($env:DESTINY_MEMORY_DIR) { $env:DESTINY_MEMORY_DIR } else { $memoryRoot }
$env:DESTINY_DB_PATH = if ($env:DESTINY_DB_PATH) { $env:DESTINY_DB_PATH } else { $dbPath }
$env:DESTINY_MEMORY_DB_PATH = if ($env:DESTINY_MEMORY_DB_PATH) { $env:DESTINY_MEMORY_DB_PATH } else { $memoryDbPath }
$env:DESTINY_BOOK_DB_PATH = if ($env:DESTINY_BOOK_DB_PATH) { $env:DESTINY_BOOK_DB_PATH } else { $bookDbPath }
$defaultCodexHome = (Join-Path $HOME ".willfate\codex-home")
$env:CODEX_HOME = if ($env:MINGLI_CODEX_HOME) { $env:MINGLI_CODEX_HOME } else { $defaultCodexHome }
if (-not (Test-Path -LiteralPath $env:CODEX_HOME)) {
  throw "Mingli Codex profile not found: $env:CODEX_HOME"
}
$env:DESTINY_CODEX_HOME = $env:CODEX_HOME
$env:DESTINY_LLM_PROVIDER = if ($env:DESTINY_LLM_PROVIDER) { $env:DESTINY_LLM_PROVIDER } else { "codex-local" }
$env:DESTINY_CODEX_BIN = if ($env:DESTINY_CODEX_BIN) { $env:DESTINY_CODEX_BIN } else { "$HOME\AppData\Roaming\npm\codex.cmd" }
$env:DESTINY_CODEX_MODEL = if ($env:DESTINY_CODEX_MODEL) { $env:DESTINY_CODEX_MODEL } else { "gpt-5.6-terra" }
$env:DESTINY_CODEX_FALLBACK_MODEL = if ($env:DESTINY_CODEX_FALLBACK_MODEL) { $env:DESTINY_CODEX_FALLBACK_MODEL } else { "gpt-5.6-terra" }
$env:DESTINY_CODEX_REASONING_EFFORT = if ($env:DESTINY_CODEX_REASONING_EFFORT) { $env:DESTINY_CODEX_REASONING_EFFORT } else { "high" }
$env:DESTINY_CODEX_WORKDIR = if ($env:DESTINY_CODEX_WORKDIR) { $env:DESTINY_CODEX_WORKDIR } else { $memoryRoot }
$env:DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN = if ($env:DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN) { $env:DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN } else { "true" }
$env:DESTINY_RG_GUARD_ENABLED = if ($env:DESTINY_RG_GUARD_ENABLED) { $env:DESTINY_RG_GUARD_ENABLED } else { "true" }
$env:DESTINY_RG_MAX_LINES = if ($env:DESTINY_RG_MAX_LINES) { $env:DESTINY_RG_MAX_LINES } else { "20000" }
$env:DESTINY_CODEX_ADD_DIRS = if ($env:DESTINY_CODEX_ADD_DIRS) {
  $env:DESTINY_CODEX_ADD_DIRS
} else {
  [string]::Join([IO.Path]::PathSeparator, @($projectRoot, $memoryRoot, $booksRoot))
}

$python = (Get-Command python -ErrorAction Stop).Source
$env:DESTINY_RG_GUARD_PYTHON = if ($env:DESTINY_RG_GUARD_PYTHON) { $env:DESTINY_RG_GUARD_PYTHON } else { $python }
$rgCommand = Get-Command rg -ErrorAction SilentlyContinue
if ($rgCommand -and -not $env:DESTINY_REAL_RG_BIN) {
  $env:DESTINY_REAL_RG_BIN = $rgCommand.Source
}

$args = @($mainScript, $Command)
switch ($Command) {
  "ask" {
    if ([string]::IsNullOrWhiteSpace($Question)) {
      throw "ask requires -Question"
    }
    $args += @("--question", $Question, "--top-k", "$TopK")
  }
  "ask-with-image" {
    if ([string]::IsNullOrWhiteSpace($Question)) {
      throw "ask-with-image requires -Question"
    }
    if ([string]::IsNullOrWhiteSpace($Image)) {
      throw "ask-with-image requires -Image"
    }
    $args += @("--question", $Question, "--image", $Image, "--top-k", "$TopK")
  }
  "search" {
    if ([string]::IsNullOrWhiteSpace($Question)) {
      throw "search requires -Question"
    }
    $args += @("--query", $Question, "--top-k", "$TopK")
  }
  "divination-snapshot" {
    if ([string]::IsNullOrWhiteSpace($Question)) {
      throw "divination-snapshot requires -Question"
    }
    $args += @("--question", $Question)
  }
  "remember" {
    if ([string]::IsNullOrWhiteSpace($Text)) {
      throw "remember requires -Text"
    }
    $args += @("--text", $Text, "--tags", $Tags, "--source", $Source)
  }
  "snapshot" {
    if ($Out) {
      $args += @("--out", $Out)
    }
  }
  "profile-get" {
    $args += @("--profile-id", $ProfileId)
  }
  "profile-import" {
    $args += @("--profile-id", $ProfileId)
  }
  "renhuai-profile-chart" {
    $args += @("--profile-id", $ProfileId)
  }
  "context-pack" {
    $args += @("--profile-id", $ProfileId, "--query", $Query)
  }
  "case-review" {
    if ([string]::IsNullOrWhiteSpace($Question)) {
      throw "case-review requires -Question"
    }
    $args += @("--question", $Question, "--case-key", $CaseKey, "--profile-id", $ProfileId, "--top-k", "$TopK")
  }
  "graph-smoke" {
    $args += @("--test-run-id", $TestRunId)
    if ($WriteGraph) {
      $args += "--write-graph"
    }
  }
  "graph-cleanup-test-run" {
    $args += @("--test-run-id", $TestRunId)
    if ($DryRun) {
      $args += "--dry-run"
    }
  }
  "subject-policy" {
    if ([string]::IsNullOrWhiteSpace($Mode)) {
      $args += "show"
    } else {
      if ($Mode -notin @("primary_default", "third_party_guarded")) {
        throw "subject-policy -Mode must be primary_default or third_party_guarded"
      }
      $args += @("set", $Mode, "--test-subjects", $TestSubjects)
    }
  }
  "book-vector-search" {
    if ([string]::IsNullOrWhiteSpace($Query)) {
      throw "book-vector-search requires -Query"
    }
    $args += @("--query", $Query, "--top-k", "$TopK")
    if (-not [string]::IsNullOrWhiteSpace($FileExt)) {
      $args += @("--file-ext", $FileExt)
    }
  }
}

& $python @args
