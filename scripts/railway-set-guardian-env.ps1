# Синхронізація Memory Guardian env у Railway (після railway login + railway link).
# Запуск: .\scripts\railway-set-guardian-env.ps1
# Опційно: -Service orchestrator -SkipDeploys

param(
    [string]$Service = "orchestrator",
    [switch]$SkipDeploys
)

$vars = @{
    MEMORY_GUARDIAN_ENABLED = "true"
    MEMORY_GUARDIAN_INTERVAL_SECONDS = "21600"
    MEMORY_GUARDIAN_LOOKBACK_HOURS = "48"
    MEMORY_GUARDIAN_DUPLICATE_THRESHOLD = "0.72"
    MEMORY_GUARDIAN_MAX_NOTES_PER_PASS = "80"
    MEMORY_GUARDIAN_BACKLOG_ROTATION_RATIO = "0.3"
    MEMORY_GUARDIAN_COOLDOWN_HOURS = "24"
    MEMORY_GUARDIAN_COOLDOWN_SKILL_HOURS = "24"
    MEMORY_GUARDIAN_COOLDOWN_RESEARCH_HOURS = "72"
    MEMORY_GUARDIAN_COOLDOWN_ERROR_LOG_HOURS = "0"
    MEMORY_GUARDIAN_DRY_RUN_DEFAULT = "false"
    MEMORY_GUARDIAN_MERGE_MIN_CONFIDENCE = "0.75"
    MEMORY_GUARDIAN_HITL_RESEARCH_MERGE = "true"
    MEMORY_GUARDIAN_HITL_MERGE_MIN_CLUSTER_SIZE = "3"
    MEMORY_GUARDIAN_LLM_BATCH_CLUSTERS = "8"
    MEMORY_GUARDIAN_RESPECT_COOLDOWN_ON_FULL = "true"
    MEMORY_GUARDIAN_APPEND_ONLY_IN_COOLDOWN = "true"
    MEMORY_GUARDIAN_SEMANTIC_ENABLED = "true"
    MEMORY_GUARDIAN_SEMANTIC_ON_FULL_ONLY = "true"
    MEMORY_GUARDIAN_SEMANTIC_THRESHOLD = "0.74"
    MEMORY_GUARDIAN_SEMANTIC_MAX_CLUSTERS = "24"
    MEMORY_GUARDIAN_SEMANTIC_MAX_NOTES_PER_CLUSTER = "8"
    MEMORY_GUARDIAN_SEMANTIC_SEARCH_LIMIT = "6"
    MEMORY_GUARDIAN_AI_MAX_TOKENS = "4096"
    MEMORY_GUARDIAN_FULL_REINDEX_ALL = "false"
    MEMORY_GUARDIAN_FULL_CRON = "0 3 * * 0"
    MEMORY_GUARDIAN_EVENT_WORKER_ENABLED = "true"
    MEMORY_GUARDIAN_DEDUP_SKIP_HOURS = "6"
    MEMORY_GUARDIAN_CONFLICT_DETECTION = "true"
    MEMORY_GUARDIAN_HIERARCHICAL_PATHS = "false"
    MEMORY_GUARDIAN_ARCHIVE_ERROR_LOG_DAYS = "90"
    MEMORY_GUARDIAN_WORKER_ENABLED = "true"
    MEMORY_GUARDIAN_BACKFILL_ON_START = "false"
    MEMORY_CREATE_DEDUP_ENABLED = "true"
    MEMORY_CREATE_DEDUP_AI_ENABLED = "true"
    MEMORY_DEDUP_CACHE_TTL_HOURS = "168"
}

$skipFlag = @()
if ($SkipDeploys) { $skipFlag = @("--skip-deploys") }

foreach ($key in $vars.Keys) {
    $val = $vars[$key]
    Write-Host "Setting $key=$val"
    railway variable set "${key}=${val}" --service $Service @skipFlag
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to set $key (run: railway login)"
        exit 1
    }
}

Write-Host "Done. Redeploy orchestrator if --SkipDeploys was used."
