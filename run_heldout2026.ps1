param(
    [ValidateSet("all","gemini-3.5-flash-lite","gpt-oss-120b","gpt-oss-20b","mistral-small-3.1","llama-4-scout","meta-muse-ember","gemma-4-26b","glm-4.7-flash","nemotron-lightning","minimax-m3.1-flash")]
    [string]$Workload = "all",
    [switch]$DryRun,
    [switch]$RetryFailed,
    [switch]$Resume
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Benchmark = "data/benchmark/v3_heldout2026/benchmark.jsonl"
$Marking = "data/benchmark/v3_heldout2026/marking_schemes.jsonl"

if (-not (Test-Path $Benchmark)) { throw "Missing held-out benchmark: $Benchmark" }
$heldCount = (Get-Content $Benchmark | Where-Object { $_.Trim() -ne "" }).Count
if ($heldCount -ne 330) { throw "Expected 330 held-out questions, found $heldCount" }
if (-not (Test-Path $Marking)) { throw "Missing held-out marking schemes: $Marking" }

$Workloads = @{
    "gemini-3.5-flash-lite" = @{
        Provider="gemini"; Model="gemini-3.5-flash-lite"; OutDir="data/runs/gemini-3.5-flash-lite/heldout2026";
        Args=@("--zero-budget","--confirm-free-tier","--track-usage-only","--max-output-tokens","1024","--temperature","0.0","--thinking-level","") }
    "gpt-oss-120b" = @{
        Provider="groq"; Model="openai/gpt-oss-120b"; OutDir="data/runs/groq-openai-gpt-oss-120b/heldout2026";
        Args=@("--zero-budget","--confirm-free-tier","--track-usage-only","--max-output-tokens","4096","--temperature","0.0","--reasoning-effort","low") }
    "gpt-oss-20b" = @{
        Provider="groq"; Model="openai/gpt-oss-20b"; OutDir="data/runs/groq-openai-gpt-oss-20b/heldout2026";
        Args=@("--zero-budget","--confirm-free-tier","--track-usage-only","--max-output-tokens","4096","--temperature","0.0","--reasoning-effort","low") }
    "mistral-small-3.1" = @{
        Provider="cloudflare"; Model="@cf/mistralai/mistral-small-3.1-24b-instruct"; OutDir="data/runs/cloudflare/mistral-small-3.1/heldout2026";
        Args=@("--zero-budget","--confirm-workers-free","--max-output-tokens","4096","--temperature","0.0") }
    "llama-4-scout" = @{
        Provider="cloudflare"; Model="@cf/meta/llama-4-scout-17b-16e-instruct"; OutDir="data/runs/cloudflare/llama-4-scout/heldout2026";
        Args=@("--zero-budget","--confirm-workers-free","--track-usage-only","--max-output-tokens","4096","--temperature","0.0") }
    "meta-muse-ember" = @{
        Provider="openrouter"; Model="meta/muse-ember-1.1:free"; OutDir="data/runs/meta-muse-ember-1.1-free/heldout2026";
        Args=@("--zero-budget","--confirm-free-tier","--max-output-tokens","8192","--temperature","0.0","--openrouter-upstream-provider","meta") }
    "gemma-4-26b" = @{
        Provider="gemini"; Model="gemma-4-26b-a4b-it"; OutDir="data/runs/gemini-gemma-4-26b-a4b-it/heldout2026";
        Args=@("--zero-budget","--confirm-free-tier","--track-usage-only","--max-output-tokens","8192","--temperature","0.0","--thinking-level","minimal") }
    "glm-4.7-flash" = @{
        Provider="cloudflare"; Model="@cf/zai-org/glm-4.7-flash"; OutDir="data/runs/cloudflare/glm-4.7-flash/heldout2026";
        Args=@("--zero-budget","--confirm-workers-free","--max-output-tokens","4096","--temperature","0.0","--reasoning-effort","none") }
    "nemotron-lightning" = @{
        Provider="nvidia"; Model="nvidia/nemotron-3.5-lightning-30b-a3b"; OutDir="data/runs/nvidia/nemotron-3.5-lightning/heldout2026";
        Args=@("--zero-budget","--confirm-free-tier","--track-usage-only","--max-output-tokens","8192","--temperature","0.0") }
    "minimax-m3.1-flash" = @{
        Provider="nvidia"; Model="minimaxai/minimax-m3.1-flash"; OutDir="data/runs/nvidia/minimax-m3.1-flash/heldout2026";
        Args=@("--zero-budget","--confirm-free-tier","--max-output-tokens","8192","--temperature","0.0") }
}

if ($Workload -eq "all") { $Selected = $Workloads.Keys } else { $Selected = @($Workload) }

foreach ($name in $Selected) {
    $w = $Workloads[$name]
    $outDir = $w.OutDir
    $lock = Join-Path $outDir "run.lock"
    if (Test-Path $lock) {
        try {
            $lockData = Get-Content $lock -Raw | ConvertFrom-Json
            $pid = $lockData.pid
            $alive = Get-Process -Id $pid -ErrorAction SilentlyContinue
            if ($alive) {
                Write-Host "SKIP $name : active process $pid holds $lock"
                continue
            }
        } catch {}
    }

    $cmd = @("run_model.py","--provider",$w.Provider,"--model",$w.Model,"--benchmark",$Benchmark,"--out-dir",$outDir,"--include-heldout","--resume")
    if ($RetryFailed) { $cmd += @("--retry-failed") }
    if ($Resume) { $cmd += @("--resume") }
    $cmd += $w.Args
    if ($DryRun) { $cmd += @("--dry-run") }

    Write-Host "RUN $name : python $($cmd -join ' ')"
    & python @cmd
    if ($LASTEXITCODE -ne 0) { throw "Workload $name failed with exit code $LASTEXITCODE" }
}
PY
echo created