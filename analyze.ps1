$benchmark_path = 'D:\ai_ready_school\aireadyschool\CBSE-Bench\data\benchmark\v3_full2000\benchmark.jsonl'
$answers_run1_path = 'D:\ai_ready_school\aireadyschool\CBSE-Bench\data\runs\meta-muse-ember-1.1-free\full2000\answers.jsonl'
$answers_run2_path = 'D:\ai_ready_school\aireadyschool\CBSE-Bench\data\runs\meta-muse-ember-1.1-free\full2000_meta_upstream\answers.jsonl'

# Load benchmark question IDs
$benchmark_lines = Get-Content $benchmark_path
$benchmark_ids = @()
foreach ($line in $benchmark_lines) {
    $json = $line | ConvertFrom-Json
    $benchmark_ids += $json.id
}
$benchmark_count = $benchmark_ids.Count

# Load successful answers from run 1
$run1_lines = Get-Content $answers_run1_path
$run1_success_ids = @()
foreach ($line in $run1_lines) {
    $json = $line | ConvertFrom-Json
    if ($json.status -eq "success") {
        $run1_success_ids += $json.question_id
    }
}
$run1_success_count = $run1_success_ids.Count

# Load successful answers from run 2
$run2_lines = Get-Content $answers_run2_path
$run2_success_ids = @()
foreach ($line in $run2_lines) {
    $json = $line | ConvertFrom-Json
    if ($json.status -eq "success") {
        $run2_success_ids += $json.question_id
    }
}
$run2_success_count = $run2_success_ids.Count

# Get unique successful IDs
$all_success = @($run1_success_ids + $run2_success_ids | Sort-Object | Get-Unique)
$all_success_count = $all_success.Count

# Get reserved 2026 questions (by checking year field in benchmark)
$reserved2026 = @()
foreach ($id in $benchmark_ids) {
    $line_obj = $benchmark_lines | Where-Object { $_ -eq "$id" } | ConvertFrom-Json
    if ($line_obj.year -eq "2026") {
        $reserved2026 += $id
    }
}
$reserved_count = $reserved2026.Count

# Eligible questions (excluding 2026)
$eligible = @()
foreach ($id in $benchmark_ids) {
    $line_obj = $benchmark_lines | Where-Object { $_ -eq "$id" } | ConvertFrom-Json
    if ($line_obj.year -ne "2026") {
        $eligible += $id
    }
}
$eligible_count = $eligible.Count

# Missing questions (eligible but not successful)
$missing = @()
foreach ($id in $eligible) {
    if ($all_success -notcontains $id) {
        $missing += $id
    }
}
$missing_count = $missing.Count

# Overlap between run1 and run2
$overlap = @($run1_success_ids | Where-Object { $run2_success_ids -contains $_ })
$overlap_count = $overlap.Count

# Run1 only
$run1_only = @($run1_success_ids | Where-Object { $run2_success_ids -notcontains $_ })

# Run2 only
$run2_only = @($run2_success_ids | Where-Object { $run1_success_ids -notcontains $_ })

Write-Output "=== META MUSE EMBER ANALYSIS ==="
Write-Output "Benchmark total: $benchmark_count"
Write-Output "Reserved 2026 questions: $reserved_count"
Write-Output "Eligible questions (excluding 2026): $eligible_count"
Write-Output ""
Write-Output "=== SUCCESSFUL ANSWERS ==="
Write-Output "Run1 successful: $run1_success_count"
Write-Output "Run2 successful: $run2_success_count"
Write-Output "Unique successful (union): $all_success_count"
Write-Output ""
Write-Output "=== MISSING QUESTIONS ==="
Write-Output "Missing eligible questions: $missing_count"
Write-Output "Remaining after successful: $($eligible_count - $all_success_count)"
Write-Output ""
Write-Output "=== OVERLAP ==="
Write-Output "Overlap between run1 and run2: $overlap_count"
Write-Output "Run1 only: $($run1_only.Count)"
Write-Output "Run2 only: $($run2_only.Count)"