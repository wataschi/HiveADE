"""Orchestrator settings from environment."""
from __future__ import annotations

import os

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    llm_base_url: str = "http://host.docker.internal:11434/v1"
    llm_api_key: str = "local"
    llm_model: str = "qwen2.5:32b"
    llm_model_fast: str | None = None
    # SOCKS5/HTTP proxy для LLM (Railway + Tailscale userspace: socks5://127.0.0.1:1055)
    llm_http_proxy: str | None = None
    # Повторні спроби при тимчасових мережевих збоях (Connection error, timeout)
    llm_retry_max_attempts: int = 4
    llm_retry_base_delay_seconds: float = 2.0
    llm_retry_max_delay_seconds: float = 30.0

    hiveade_workspace: str = "/workspace"
    hiveade_db: str = "/data/hiveade/hiveade.db"
    worktrees_dir: str = "/data/worktrees"
    memory_dir: str = "/data/memory"
    kanban_db: str = "/data/kanban/kanban.db"
    bookmarks_db: str = "/data/bookmarks/bookmarks.db"
    qa_db: str = "/data/qa/qa.db"
    qa_evidence_dir: str = "/data/qa/evidence"

    orchestrator_port: int = 8000
    max_agent_iterations: int = 100
    # AUTO: загальний бюджет LLM-кроків (tool rounds) і інтервал checkpoint/replan
    auto_max_steps: int = Field(default=500, validation_alias="AUTO_MAX_STEPS")
    auto_checkpoint_interval: int = Field(default=15, validation_alias="AUTO_CHECKPOINT_INTERVAL")
    max_tokens_per_turn: int = 8192
    # Ліміт на один LLM-виклик, коли tools увімкнені (менше runaway reasoning)
    max_tokens_tool_turn: int = Field(default=4096, validation_alias="MAX_TOKENS_TOOL_TURN")
    # off | on | tools_off (default) | research_on — вимкнення thinking у LM Studio API
    llm_thinking_mode: str = Field(default="tools_off", validation_alias="LLM_THINKING_MODE")
    # 0 = без ліміту (локальні LLM); >0 — жорсткий бюджет на сесію (LLM04)
    max_tokens_per_session: int = 0
    rate_limit_requests_per_min: int = 30

    # Зображення в чаті (vision-модель у LM Studio)
    uploads_dir: str = "/data/hiveade/uploads"
    max_images_per_message: int = 4
    max_image_bytes: int = 10_485_760
    # Скільки останніх повідомлень історії зберігають image parts у контексті;
    # старіші отримують текстовий placeholder (захист контекстного вікна)
    image_history_messages: int = 2

    # Якість контексту: скільки повідомлень історії та memory-нотаток подавати агенту
    agent_history_messages: int = 40
    # Interactive chat: trim verbose tool output in LLM context (full log stays in UI)
    interactive_tool_result_max_chars: int = 4000
    memory_context_notes: int = 5
    memory_context_note_chars: int = 4000

    # Vector memory (BridgeMemory semantic index)
    vector_memory_enabled: bool = True
    # Імʼя моделі на LM Studio / GPUStack (OpenAI /v1/embeddings), напр. text-embedding-bge-m3
    embedding_model: str = Field(
        default="text-embedding-bge-m3", validation_alias="EMBEDDING_MODEL"
    )
    embedding_model_fastembed: str | None = Field(
        default="BAAI/bge-m3", validation_alias="EMBEDDING_MODEL_FASTEMBED"
    )
    # BGE-M3 = 1024; bge-small = 384. Auto-detect з API якщо 0.
    embedding_dims: int = Field(default=1024, validation_alias="EMBEDDING_DIMS")
    embedding_timeout_seconds: int = Field(default=120, validation_alias="EMBEDDING_TIMEOUT_SECONDS")
    # true = лише hash-fallback (e2e/CI без мережі); не викликає API і fastembed
    embedding_offline: bool = Field(default=False, validation_alias="EMBEDDING_OFFLINE")
    vector_search_top_k: int = Field(default=8, validation_alias="VECTOR_SEARCH_TOP_K")
    vector_chunk_size: int = Field(default=600, validation_alias="VECTOR_CHUNK_SIZE")
    vector_chunk_overlap: int = Field(default=80, validation_alias="VECTOR_CHUNK_OVERLAP")
    vector_reindex_on_start: bool = Field(default=False, validation_alias="VECTOR_REINDEX_ON_START")
    # Agent retrieval (Memory RAG)
    memory_query_expansion_enabled: bool = Field(default=True, validation_alias="MEMORY_QUERY_EXPANSION")
    memory_query_expansion_max: int = Field(default=3, validation_alias="MEMORY_QUERY_EXPANSION_MAX")
    memory_freshness_enabled: bool = Field(default=True, validation_alias="MEMORY_FRESHNESS_ENABLED")
    memory_freshness_half_life_days: int = Field(default=90, validation_alias="MEMORY_FRESHNESS_HALF_LIFE_DAYS")
    memory_semantic_min_score: float = Field(default=0.08, validation_alias="MEMORY_SEMANTIC_MIN_SCORE")
    # Мінімальний score для agent-facing search_notes / memory-context (нижче → no relevant matches)
    memory_agent_min_score: float = Field(default=0.45, validation_alias="MEMORY_AGENT_MIN_SCORE")

    # Chat orchestrator task routing
    aggregate_chunk_threshold: int = Field(default=8000, validation_alias="AGGREGATE_CHUNK_THRESHOLD")
    aggregate_max_chunks: int = Field(default=50, validation_alias="AGGREGATE_MAX_CHUNKS")
    qa_max_tool_rounds: int = Field(default=2, validation_alias="QA_MAX_TOOL_ROUNDS")
    qa_explore_max_iterations: int = Field(default=30, validation_alias="QA_EXPLORE_MAX_ITERATIONS")
    qa_explore_timeout_seconds: int = Field(default=600, validation_alias="QA_EXPLORE_TIMEOUT_SECONDS")
    qa_browser_timeout_ms: int = Field(default=30000, validation_alias="QA_BROWSER_TIMEOUT_MS")
    qa_browser_launch_timeout_ms: int = Field(default=60000, validation_alias="QA_BROWSER_LAUNCH_TIMEOUT_MS")

    # Deprecated — web-app dev pipeline removed
    dev_pipeline_enabled: bool = Field(default=False, validation_alias="DEV_PIPELINE_ENABLED")

    # HITL тимчасово вимкнено (dив. security/hitl.py needs_hitl)
    hitl_enabled: bool = False

    # Самонавчання на помилках (learned skills): пари error→fix перетворюються
    # на короткі уроки, які інʼєктуються в контекст при повторі схожої помилки
    skills_enabled: bool = True
    skills_max_hints_per_run: int = 3
    skills_max_learn_per_run: int = 3
    skills_match_threshold: float = 0.35
    # Проактивний preflight: вищий поріг, щоб не блокувати виконання без потреби
    skills_preflight_threshold: float = 0.38
    skills_instruction_max_chars: int = 700
    skills_generation_timeout: int = 60
    # Якщо одна й та сама помилка повторилася N разів за запуск без
    # виправлення — агенту автоматично подається веб-пошук рішення
    skills_web_search_after: int = 5

    # Фонова перевірка Memory: дедуплікація та еталонна структура нотаток
    memory_guardian_enabled: bool = True
    memory_guardian_interval_seconds: int = 21_600  # 6 годин
    memory_guardian_lookback_hours: int = 48
    memory_guardian_duplicate_threshold: float = 0.72
    memory_guardian_max_notes_per_pass: int = Field(default=80, validation_alias="MEMORY_GUARDIAN_MAX_NOTES_PER_PASS")
    memory_guardian_backlog_rotation_ratio: float = Field(
        default=0.3, validation_alias="MEMORY_GUARDIAN_BACKLOG_ROTATION_RATIO"
    )
    memory_guardian_suggest_links_limit: int = 3
    # Після зміни агентом (create/update/link) — cooldown без повного Guardian-проходу
    memory_guardian_cooldown_hours: int = Field(default=24, validation_alias="MEMORY_GUARDIAN_COOLDOWN_HOURS")
    memory_guardian_cooldown_skill_hours: int = Field(
        default=24, validation_alias="MEMORY_GUARDIAN_COOLDOWN_SKILL_HOURS"
    )
    memory_guardian_cooldown_research_hours: int = Field(
        default=72, validation_alias="MEMORY_GUARDIAN_COOLDOWN_RESEARCH_HOURS"
    )
    memory_guardian_cooldown_error_log_hours: int = Field(
        default=0, validation_alias="MEMORY_GUARDIAN_COOLDOWN_ERROR_LOG_HOURS"
    )
    memory_guardian_dry_run_default: bool = Field(
        default=False, validation_alias="MEMORY_GUARDIAN_DRY_RUN_DEFAULT"
    )
    memory_guardian_merge_min_confidence: float = Field(
        default=0.75, validation_alias="MEMORY_GUARDIAN_MERGE_MIN_CONFIDENCE"
    )
    memory_guardian_hitl_research_merge: bool = Field(
        default=True, validation_alias="MEMORY_GUARDIAN_HITL_RESEARCH_MERGE"
    )
    memory_guardian_hitl_merge_min_cluster_size: int = Field(
        default=3, validation_alias="MEMORY_GUARDIAN_HITL_MERGE_MIN_CLUSTER_SIZE"
    )
    memory_guardian_llm_batch_clusters: int = Field(
        default=8, validation_alias="MEMORY_GUARDIAN_LLM_BATCH_CLUSTERS"
    )
    memory_dedup_cache_ttl_hours: int = Field(default=168, validation_alias="MEMORY_DEDUP_CACHE_TTL_HOURS")
    memory_guardian_respect_cooldown_on_full: bool = Field(
        default=True, validation_alias="MEMORY_GUARDIAN_RESPECT_COOLDOWN_ON_FULL"
    )
    memory_guardian_append_only_in_cooldown: bool = Field(
        default=True, validation_alias="MEMORY_GUARDIAN_APPEND_ONLY_IN_COOLDOWN"
    )
    # AI-семантичне злиття (Guardian + create_note dedup)
    memory_guardian_semantic_enabled: bool = Field(default=True, validation_alias="MEMORY_GUARDIAN_SEMANTIC_ENABLED")
    memory_guardian_semantic_on_full_only: bool = Field(
        default=True, validation_alias="MEMORY_GUARDIAN_SEMANTIC_ON_FULL_ONLY"
    )
    memory_guardian_semantic_threshold: float = Field(default=0.74, validation_alias="MEMORY_GUARDIAN_SEMANTIC_THRESHOLD")
    memory_guardian_semantic_max_clusters: int = Field(default=24, validation_alias="MEMORY_GUARDIAN_SEMANTIC_MAX_CLUSTERS")
    memory_guardian_semantic_max_notes_per_cluster: int = Field(default=8, validation_alias="MEMORY_GUARDIAN_SEMANTIC_MAX_NOTES_PER_CLUSTER")
    memory_guardian_semantic_search_limit: int = Field(default=6, validation_alias="MEMORY_GUARDIAN_SEMANTIC_SEARCH_LIMIT")
    memory_guardian_ai_model: str | None = Field(default=None, validation_alias="MEMORY_GUARDIAN_AI_MODEL")
    memory_guardian_ai_max_tokens: int = Field(default=4096, validation_alias="MEMORY_GUARDIAN_AI_MAX_TOKENS")
    # full=true: reindex лише змінені нотатки (False = reindex_all, дорого)
    memory_guardian_full_reindex_all: bool = Field(
        default=False, validation_alias="MEMORY_GUARDIAN_FULL_REINDEX_ALL"
    )
    # Dedup при create_note (агент / API)
    memory_create_dedup_enabled: bool = Field(default=True, validation_alias="MEMORY_CREATE_DEDUP_ENABLED")
    memory_create_dedup_ai_enabled: bool = Field(default=True, validation_alias="MEMORY_CREATE_DEDUP_AI_ENABLED")
    memory_create_dedup_threshold: float = Field(default=0.68, validation_alias="MEMORY_CREATE_DEDUP_THRESHOLD")
    memory_create_dedup_block_threshold: float = Field(default=0.82, validation_alias="MEMORY_CREATE_DEDUP_BLOCK_THRESHOLD")
    memory_create_dedup_search_limit: int = Field(default=6, validation_alias="MEMORY_CREATE_DEDUP_SEARCH_LIMIT")
    # Auto-linking: мінімальний Jaccard токенів + composite score (див. app/memory/linking.py)
    memory_link_min_jaccard: float = Field(default=0.10, validation_alias="MEMORY_LINK_MIN_JACCARD")
    memory_link_min_score: float = Field(default=0.18, validation_alias="MEMORY_LINK_MIN_SCORE")
    memory_link_max_auto_links: int = Field(default=12, validation_alias="MEMORY_LINK_MAX_AUTO_LINKS")
    memory_link_prune_min_score: float = Field(default=0.22, validation_alias="MEMORY_LINK_PRUNE_MIN_SCORE")
    # None = auto: повний backfill при старті на Railway (RAILWAY_ENVIRONMENT)
    memory_guardian_backfill_on_start: bool | None = None
    memory_guardian_full_cron: str = Field(default="0 3 * * 0", validation_alias="MEMORY_GUARDIAN_FULL_CRON")
    memory_guardian_event_worker_enabled: bool = Field(
        default=True, validation_alias="MEMORY_GUARDIAN_EVENT_WORKER_ENABLED"
    )
    memory_guardian_dedup_skip_hours: int = Field(
        default=6, validation_alias="MEMORY_GUARDIAN_DEDUP_SKIP_HOURS"
    )
    memory_guardian_conflict_detection: bool = Field(
        default=True, validation_alias="MEMORY_GUARDIAN_CONFLICT_DETECTION"
    )
    memory_guardian_hierarchical_paths: bool = Field(
        default=False, validation_alias="MEMORY_GUARDIAN_HIERARCHICAL_PATHS"
    )
    memory_guardian_archive_error_log_days: int = Field(
        default=90, validation_alias="MEMORY_GUARDIAN_ARCHIVE_ERROR_LOG_DAYS"
    )
    memory_guardian_worker_enabled: bool = Field(
        default=True, validation_alias="MEMORY_GUARDIAN_WORKER_ENABLED"
    )

    def should_backfill_memory_on_start(self) -> bool:
        if self.memory_guardian_backfill_on_start is not None:
            return self.memory_guardian_backfill_on_start
        # На Railway — лише якщо явно увімкнено (backfill може змінювати файли при старті)
        return False

    # Research pipeline (evidence-first, ітеративний): поріг конвергенції —
    # основна умова зупинки (кодовий скоринг verified claims / gaps /
    # hypotheses); ліміт ітерацій — лише запобіжник від нескінченного циклу
    research_max_iterations: int = 3
    research_convergence_threshold: float = 0.7
    # DAG deep research: entropy stopping
    research_entropy_epsilon: float = 0.02
    research_entropy_window: int = 3
    research_max_cycles: int = 0
    research_safety_max_cycles: int = 5
    research_empty_plan_max_retries: int = Field(
        default=3, validation_alias="RESEARCH_EMPTY_PLAN_MAX_RETRIES"
    )
    deep_research_max_tool_rounds: int = Field(
        default=25, validation_alias="DEEP_RESEARCH_MAX_TOOL_ROUNDS"
    )
    deep_research_planning_max_tool_rounds: int = Field(
        default=10, validation_alias="DEEP_RESEARCH_PLANNING_MAX_TOOL_ROUNDS"
    )
    deep_research_guide_max_tool_rounds: int = Field(
        default=12, validation_alias="DEEP_RESEARCH_GUIDE_MAX_TOOL_ROUNDS"
    )
    deep_research_parallel_nodes: int = Field(
        default=3, validation_alias="DEEP_RESEARCH_PARALLEL_NODES"
    )
    # Фінальний звіт DAG deep research
    research_final_report_min_chars: int = 8000
    research_partial_report_min_chars: int = 4000
    research_final_report_max_tokens: int = 16384
    # SearXNG throttle (bridge-search)
    searx_min_interval_ms: int = 800
    searx_backoff_max_ms: int = 15000

    sandbox_mode: str = "process"
    sandbox_image: str = "hiveade-sandbox:latest"

    # Фонові dev-сервери агента: діапазон портів, опублікованих у docker-compose
    server_port_min: int = 7500
    server_port_max: int = 7509
    max_managed_servers: int = 5
    # HTML web-app build pipeline
    max_artifact_build_iterations: int = 12
    max_artifact_refine_iterations: int = 5
    artifact_auto_verify: bool = True
    # None = auto (Playwright лише якщо Chromium встановлено); False = static audit (Railway)
    artifact_use_playwright: bool | None = Field(
        default=None, validation_alias="ARTIFACT_USE_PLAYWRIGHT"
    )
    artifact_verify_timeout_seconds: int = Field(
        default=10, validation_alias="ARTIFACT_VERIFY_TIMEOUT_SECONDS"
    )
    # Публічна база URL (Railway / reverse proxy). Якщо порожньо — авто з RAILWAY_PUBLIC_DOMAIN
    # або http://localhost для локального docker-compose.
    public_base_url: str | None = Field(default=None, validation_alias="PUBLIC_BASE_URL")

    cors_origins: str = "*"

    # Якщо задано — потрібен пароль для доступу до /api (без логіна)
    admin_password: str | None = None

    # Railway all-in-one: шлях до зібраного UI (vite dist)
    ui_dist_dir: str | None = Field(default=None, validation_alias="UI_DIST")

    bridge_memory_command: str = "python"
    bridge_memory_args: str = "/app/mcp-servers/bridge-memory/server.py"
    bridge_kanban_command: str = "python"
    bridge_kanban_args: str = "/app/mcp-servers/bridge-kanban/server.py"
    bridge_workspace_command: str = "python"
    bridge_workspace_args: str = "/app/mcp-servers/bridge-workspace/server.py"
    bridge_exec_command: str = "python"
    bridge_exec_args: str = "/app/mcp-servers/bridge-exec/server.py"
    bridge_search_command: str = "python"
    bridge_search_args: str = "/app/mcp-servers/bridge-search/server.py"
    bridge_bookmarks_command: str = "python"
    bridge_bookmarks_args: str = "/app/mcp-servers/bridge-bookmarks/server.py"
    bridge_qa_command: str = "python"
    bridge_qa_args: str = "/app/mcp-servers/bridge-qa/server.py"

    searxng_url: str = "http://searxng:8080"

    agents_config_dir: str = "/app/configs/agents"


settings = Settings()


def resolve_public_base_url() -> str | None:
    """Базовий URL для посилань користувачу (Railway domain або PUBLIC_BASE_URL)."""
    explicit = (settings.public_base_url or os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    domain = (os.getenv("RAILWAY_PUBLIC_DOMAIN") or "").strip()
    if domain:
        return f"https://{domain}"
    return None


def server_preview_url(server_id: str, entry_path: str = "") -> str | None:
    """Публічне посилання на dev-сервер через проксі orchestrator."""
    base = resolve_public_base_url()
    if not base:
        return None
    entry = entry_path.strip("/")
    if entry:
        return f"{base}/api/sandbox/preview/{server_id}/{entry}"
    return f"{base}/api/sandbox/preview/{server_id}/"
