param(
  [Parameter(Position = 0)]
  [ValidateSet("help", "paths", "doctor", "backup", "pre-upgrade", "exam-check", "logs", "web-status", "processes", "learnings")]
  [string]$Command = "help",

  [int]$Tail = 80,
  [string]$OutDir = "",
  [switch]$IncludeBooksDb,
  [switch]$Json,
  [switch]$Latest,
  [switch]$Weekly,
  [switch]$Stats,
  [int]$Recent = 0,
  [switch]$Candidates,
  [switch]$PromotePlan,
  [switch]$DryRun,
  [string]$Confirm = "",
  [string]$Reject = "",
  [string]$Demote = "",
  [string]$Forget = "",
  [switch]$ApplyConfirmed
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([Console]::OutputEncoding.WebName -ne "utf-8") {
  [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
}

function Join-Text {
  param([int[]]$Codes)
  $chars = foreach ($code in $Codes) { [string]([char]$code) }
  return [string]::Join("", $chars)
}

function Get-MingliPaths {
  $mingliName = Join-Text @(0x6D4B, 0x547D)
  $booksName = $mingliName + (Join-Text @(0x4E66, 0x7C4D))
  $questionBankName = Join-Text @(0x547D, 0x7406, 0x9898, 0x5E93)
  $projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
  $baseRoot = if ($env:WILLFATE_HOME) { $env:WILLFATE_HOME } else { Join-Path $HOME ".willfate" }
  $memoryRoot = Join-Path $baseRoot "memory_store"
  $questionBankRoot = if ($env:WILLFATE_QUESTION_BANK_ROOT) { $env:WILLFATE_QUESTION_BANK_ROOT } else { Join-Path $HOME ".willfate\question-bank" }
  [ordered]@{
    project_root = $projectRoot
    base_root = $baseRoot
    books_dir = Join-Path $baseRoot $booksName
    memory_root = $memoryRoot
    memory_db = Join-Path $memoryRoot "memory.db"
    personal_memory_db = Join-Path $memoryRoot "personal_memory.db"
    books_db = Join-Path $memoryRoot "books.db"
    logs_dir = Join-Path $memoryRoot "logs"
    profiles_dir = Join-Path $memoryRoot "profiles"
    self_improving_dir = Join-Path $memoryRoot "self-improving"
    bridge_root = "bridge"
    bridge_server = "bridge\server.py"
    bridge_start = "bridge\start-mingli-web.ps1"
    question_bank_root = $questionBankRoot
    abtest_root = Join-Path $questionBankRoot "agent_abtest"
    backup_root = Join-Path $baseRoot "maintenance_backups"
    global_bin = Join-Path $env:USERPROFILE ".local\bin"
  }
}

function ConvertTo-ReportJson {
  param($Object)
  $Object | ConvertTo-Json -Depth 8
}

function Write-Result {
  param($Object)
  if ($Json) {
    ConvertTo-ReportJson $Object
  } else {
    $Object
  }
}

function Get-PathStatus {
  param([hashtable]$Paths)
  $rows = @()
  foreach ($key in $Paths.Keys) {
    $path = [string]$Paths[$key]
    $exists = Test-Path -LiteralPath $path
    $item = if ($exists) { Get-Item -LiteralPath $path -Force } else { $null }
    $rows += [pscustomobject]@{
      name = $key
      path = $path
      exists = $exists
      mode = if ($item) { $item.Mode } else { "" }
      length = if ($item -and -not $item.PSIsContainer) { $item.Length } else { $null }
      last_write_time = if ($item) { $item.LastWriteTime } else { $null }
    }
  }
  $rows
}

function Get-DbStatus {
  param([hashtable]$Paths)
  $dbs = @("memory_db", "personal_memory_db", "books_db")
  $rows = @()
  foreach ($name in $dbs) {
    $path = [string]$Paths[$name]
    $exists = Test-Path -LiteralPath $path
    $rows += [pscustomobject]@{
      name = $name
      path = $path
      exists = $exists
      size_mb = if ($exists) { [math]::Round((Get-Item -LiteralPath $path).Length / 1MB, 2) } else { $null }
      last_write_time = if ($exists) { (Get-Item -LiteralPath $path).LastWriteTime } else { $null }
    }
  }
  $rows
}

function Get-DiskStatus {
  $drive = Get-PSDrive -Name F -ErrorAction SilentlyContinue
  if (-not $drive) {
    return [pscustomobject]@{ drive = "F"; exists = $false }
  }
  [pscustomobject]@{
    drive = "F"
    exists = $true
    free_gb = [math]::Round($drive.Free / 1GB, 2)
    used_gb = [math]::Round($drive.Used / 1GB, 2)
  }
}

function Get-ProcessStatus {
  Get-CimInstance Win32_Process |
    Where-Object {
      $_.Name -match "python|powershell|node|codex" -and
      ($_.CommandLine -match "mingli|destiny|测命|Brideg|studio_agent|codex")
    } |
    Select-Object ProcessId, Name, CommandLine
}

function Invoke-Doctor {
  $paths = Get-MingliPaths
  $selected = [ordered]@{
    project_root = $paths.project_root
    books_dir = $paths.books_dir
    memory_root = $paths.memory_root
    memory_db = $paths.memory_db
    personal_memory_db = $paths.personal_memory_db
    books_db = $paths.books_db
    logs_dir = $paths.logs_dir
    profiles_dir = $paths.profiles_dir
    bridge_root = $paths.bridge_root
    bridge_server = $paths.bridge_server
    bridge_start = $paths.bridge_start
    abtest_root = $paths.abtest_root
    global_mingli_ps1 = Join-Path $paths.global_bin "mingli.ps1"
    global_mingli_cmd = Join-Path $paths.global_bin "mingli.cmd"
    global_maint_ps1 = Join-Path $paths.global_bin "mingli-maint.ps1"
    global_maint_cmd = Join-Path $paths.global_bin "mingli-maint.cmd"
  }
  $pathRows = Get-PathStatus $selected
  $missing = @($pathRows | Where-Object { -not $_.exists } | Select-Object -ExpandProperty name)
  [pscustomobject]@{
    ok = ($missing.Count -eq 0)
    generated_at = (Get-Date).ToString("s")
    inside_codex = (-not [string]::IsNullOrWhiteSpace($env:CODEX_THREAD_ID))
    note = "doctor does not start mingli ask/chat and does not invoke codex exec"
    disk = Get-DiskStatus
    db = Get-DbStatus $paths
    paths = $pathRows
    missing = $missing
  }
}

function Invoke-Backup {
  $paths = Get-MingliPaths
  $timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
  $backupRoot = if ($OutDir) { $OutDir } else { Join-Path $paths.backup_root $timestamp }
  New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null

  $copied = @()
  $files = @(
    $paths.memory_db,
    $paths.personal_memory_db,
    (Join-Path $paths.project_root "README.md"),
    (Join-Path $paths.project_root "MAINTENANCE.md"),
    (Join-Path $paths.project_root "studio_agent.py"),
    (Join-Path $paths.project_root "adapters\codex\destiny-codex.ps1"),
    (Join-Path $paths.project_root "adapters\codex\mingli-maint.ps1")
  )
  if ($IncludeBooksDb) {
    $files += $paths.books_db
  }
  foreach ($file in $files) {
    if (Test-Path -LiteralPath $file) {
      $dest = Join-Path $backupRoot (Split-Path -Leaf $file)
      Copy-Item -LiteralPath $file -Destination $dest -Force
      $copied += $dest
    }
  }

  $dirs = @($paths.profiles_dir, $paths.self_improving_dir)
  foreach ($dir in $dirs) {
    if (Test-Path -LiteralPath $dir) {
      $dest = Join-Path $backupRoot (Split-Path -Leaf $dir)
      Copy-Item -LiteralPath $dir -Destination $dest -Recurse -Force
      $copied += $dest
    }
  }

  $manifest = [pscustomobject]@{
    created_at = (Get-Date).ToString("s")
    backup_root = $backupRoot
    copied = $copied
    include_books_db = [bool]$IncludeBooksDb
    source_paths = $paths
    note = "No files were deleted or modified in source directories."
  }
  $manifestPath = Join-Path $backupRoot "backup_manifest.json"
  ConvertTo-ReportJson $manifest | Set-Content -LiteralPath $manifestPath -Encoding UTF8
  $manifest
}

function Invoke-PreUpgrade {
  $doctor = Invoke-Doctor
  $backup = Invoke-Backup
  $report = [pscustomobject]@{
    generated_at = (Get-Date).ToString("s")
    action = "pre-upgrade"
    doctor_ok = $doctor.ok
    backup_root = $backup.backup_root
    project_has_git = (Test-Path -LiteralPath (Join-Path (Get-MingliPaths).project_root ".git"))
    next_step = "Review backup_manifest.json before changing code or rebuilding indexes."
    doctor = $doctor
  }
  $reportPath = Join-Path $backup.backup_root "pre_upgrade_report.json"
  ConvertTo-ReportJson $report | Set-Content -LiteralPath $reportPath -Encoding UTF8
  $report
}

function Invoke-ExamCheck {
  $paths = Get-MingliPaths
  $root = $paths.abtest_root
  $roundsRoot = Join-Path $root "rounds"
  $scriptsRoot = Join-Path $root "scripts"
  $roundRows = @()
  if (Test-Path -LiteralPath $roundsRoot) {
    Get-ChildItem -LiteralPath $roundsRoot -Directory | Sort-Object Name | ForEach-Object {
      $questions = Join-Path $_.FullName "questions.jsonl"
      $keys = Join-Path $_.FullName "answer_key.private.jsonl"
      $roundRows += [pscustomobject]@{
        round = $_.Name
        questions = if (Test-Path -LiteralPath $questions) { (Get-Content -LiteralPath $questions).Count } else { 0 }
        answer_keys = if (Test-Path -LiteralPath $keys) { (Get-Content -LiteralPath $keys).Count } else { 0 }
      }
    }
  }
  $scriptNames = @(
    "prepare_rounds.py",
    "run_agent_cli.py",
    "score_and_reflect.py",
    "compare_ab.py",
    "invoke_mingli_exam.ps1"
  )
  $scriptRows = foreach ($name in $scriptNames) {
    $path = Join-Path $scriptsRoot $name
    [pscustomobject]@{ name = $name; exists = (Test-Path -LiteralPath $path); path = $path }
  }
  [pscustomobject]@{
    ok = (@($roundRows | Where-Object { $_.questions -ne 40 -or $_.answer_keys -ne 40 }).Count -eq 0) -and (@($scriptRows | Where-Object { -not $_.exists }).Count -eq 0)
    abtest_root = $root
    rounds = $roundRows
    scripts = $scriptRows
    run_smoke_script = Join-Path $root "run_smoke_1_question_outside_codex.ps1"
    run_round_script = Join-Path $root "run_round_outside_codex.ps1"
  }
}

function Invoke-Logs {
  $paths = Get-MingliPaths
  $logCandidates = @()
  if (Test-Path -LiteralPath $paths.logs_dir) {
    $logCandidates += Get-ChildItem -LiteralPath $paths.logs_dir -File | Sort-Object LastWriteTime -Descending | Select-Object -First 3
  }
  if (Test-Path -LiteralPath $paths.bridge_root) {
    $logCandidates += Get-ChildItem -LiteralPath $paths.bridge_root -Filter "*.log" -File | Sort-Object LastWriteTime -Descending | Select-Object -First 3
  }
  $latest = $logCandidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1
  if (-not $latest) {
    return [pscustomobject]@{ ok = $false; error = "No log files found." }
  }
  [pscustomobject]@{
    ok = $true
    file = $latest.FullName
    tail = Get-Content -LiteralPath $latest.FullName -Tail $Tail -Encoding UTF8
  }
}

function Invoke-WebStatus {
  $ports = @(8765, 8766, 8770, 8772, 8775, 8776, 8782)
  $rows = foreach ($port in $ports) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
      $async = $client.BeginConnect("127.0.0.1", $port, $null, $null)
      $connected = $async.AsyncWaitHandle.WaitOne(300, $false)
      if (-not $connected) {
        [pscustomobject]@{ port = $port; ok = $false; status = ""; body = "not listening" }
        continue
      }
      $client.EndConnect($async)
      $resp = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$port/api/health" -TimeoutSec 2
      [pscustomobject]@{ port = $port; ok = $true; status = $resp.StatusCode; body = $resp.Content }
    } catch {
      [pscustomobject]@{ port = $port; ok = $false; status = ""; body = $_.Exception.Message }
    } finally {
      $client.Close()
    }
  }
  [pscustomobject]@{ ports = $rows }
}

function Invoke-Learnings {
  $paths = Get-MingliPaths
  $baseArgs = @("-m", "fortune_agents.learning_engine")
  $tailArgs = @()
  if ($DryRun) { $tailArgs += "--dry-run" }
  if ($Json) { $tailArgs += "--json" }

  $actionArgs = @()
  if ($Latest) { $actionArgs = @("latest") }
  if ($Weekly) { $actionArgs = @("weekly") }
  if ($Stats) { $actionArgs = @("stats") }
  if ($Recent -gt 0) {
    $actionArgs = @("recent", "--limit", [string]$Recent)
  }
  if ($Candidates) { $actionArgs = @("candidates") }
  if ($PromotePlan) { $actionArgs = @("promote-plan") }
  if (-not [string]::IsNullOrWhiteSpace($Confirm)) {
    $actionArgs = @("confirm", $Confirm)
  }
  if (-not [string]::IsNullOrWhiteSpace($Reject)) {
    $actionArgs = @("reject", $Reject)
  }
  if (-not [string]::IsNullOrWhiteSpace($Demote)) {
    $actionArgs = @("demote", $Demote)
  }
  if (-not [string]::IsNullOrWhiteSpace($Forget)) {
    $actionArgs = @("forget", $Forget)
  }
  if ($ApplyConfirmed) { $actionArgs = @("apply-confirmed") }
  if ($DryRun -and $actionArgs.Count -eq 0) { $actionArgs = @("dry-run") }
  if ($actionArgs.Count -eq 0) { $actionArgs = @("latest") }
  $args = $baseArgs + $tailArgs + $actionArgs

  Push-Location -LiteralPath $paths.project_root
  try {
    & python @args
    if ($LASTEXITCODE -ne 0) {
      throw "python exited with code $LASTEXITCODE"
    }
  } finally {
    Pop-Location
  }
}

function Show-Help {
  @"
mingli-maint - maintenance interface for the local destiny agent

Usage:
  mingli-maint help
  mingli-maint paths
  mingli-maint doctor [-Json]
  mingli-maint backup [-OutDir path] [-IncludeBooksDb] [-Json]
  mingli-maint pre-upgrade [-IncludeBooksDb] [-Json]
  mingli-maint exam-check [-Json]
  mingli-maint logs [-Tail 80]
  mingli-maint web-status [-Json]
  mingli-maint processes
  mingli-maint learnings [-Latest] [-Weekly] [-Stats] [-Recent 20] [-Candidates] [-PromotePlan] [-DryRun]
  mingli-maint learnings [-Confirm ID] [-Reject ID] [-Demote ID] [-Forget ID] [-ApplyConfirmed] [-DryRun] [-Json]

Safe by default:
  - Does not run mingli ask/chat.
  - Does not invoke codex exec.
  - backup/pre-upgrade only copy selected files into maintenance_backups.
  - books.db is large and is skipped unless -IncludeBooksDb is set.
  - learnings only forwards options to python -m fortune_agents.learning_engine.
"@
}

switch ($Command) {
  "help" { Show-Help }
  "paths" { Write-Result ([pscustomobject](Get-MingliPaths)) }
  "doctor" { Write-Result (Invoke-Doctor) }
  "backup" { Write-Result (Invoke-Backup) }
  "pre-upgrade" { Write-Result (Invoke-PreUpgrade) }
  "exam-check" { Write-Result (Invoke-ExamCheck) }
  "logs" {
    $logResult = Invoke-Logs
    if ($Json) {
      Write-Result $logResult
    } elseif (-not $logResult.ok) {
      $logResult
    } else {
      "Log: $($logResult.file)"
      $logResult.tail
    }
  }
  "web-status" { Write-Result (Invoke-WebStatus) }
  "processes" { Write-Result (Get-ProcessStatus) }
  "learnings" { Invoke-Learnings }
}
