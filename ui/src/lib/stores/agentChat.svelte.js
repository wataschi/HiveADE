/**
 * Стан Agent-чату — окремий інстанс на кожну вкладку workspace.
 *
 * Кожна вкладка має власну сесію (контекст) чату: нова вкладка — порожній
 * діалог. Стори живуть поза компонентами (Map за tabId), тому переживають
 * перемонтаж панелей (split/перемикання вкладок/зміна layout): історія,
 * активний SSE-стрім і polling pipeline не губляться — відповідь моделі
 * добіжить навіть якщо панель перемонтували посеред запиту.
 */
import { workspace } from "./workspace.svelte.js";
import { compressImage, MAX_IMAGES_PER_MESSAGE } from "../images.js";
import { isToolError } from "../toolStatus.js";
import {
  formatResearchProgressSummary,
  researchPhaseLabel,
  researchQualityFromStatus,
  resolveResearchMaxSteps,
} from "../researchMetrics.js";

export const TASK_MODES = [
  { id: "auto", label: "Авто" },
  { id: "qa", label: "Q&A" },
  { id: "aggregate", label: "Агрегація" },
  { id: "research", label: "Дослідження" },
  { id: "action", label: "Дії" },
];

const SESSION_KEY_PREFIX = "hiveade-agent-session:";
const PIPELINE_KEY_PREFIX = "hiveade-agent-pipeline:";
const LEGACY_SESSION_KEY = "hiveade-agent-session";
const CONTEXT_LIMIT = 60;
const ARCHIVE_HISTORY_LIMIT = 200;

export const PHASES = ["researcher", "analyst", "reviewer"];

class AgentChatStore {
  messages = $state([]);
  input = $state("");
  /** Прикріплені зображення для наступного повідомлення: {id, dataUrl, name}. */
  attachments = $state([]);
  role = $state("operator");
  streaming = $state(false);
  /** Що модель робить просто зараз: "думає… · крок 2", "run_command: git status". */
  activity = $state("");
  /** Collapsed reasoning block під час SSE (interactive analytical mode). */
  streamingThinking = $state("");
  /** fast | analytical — з backend intent classifier */
  chatMode = $state("");
  error = $state("");
  pendingApproval = $state(null);
  roles = $state(["operator", "scout", "researcher", "analyst", "reviewer"]);
  sessionId = $state(null);

  pipelineId = $state(null);
  pipelineState = $state("");
  pipelinePhase = $state("");
  pipelineGoal = $state("");
  pipelineTaskId = $state("");
  pipelineMode = $state("simple");
  pipelineIteration = $state(0);
  pipelineScore = $state(0);
  /** auto | qa | aggregate | research | action */
  taskMode = $state("auto");
  /** Resolved mode from backend after routing */
  resolvedTaskMode = $state("");
  qualityMetrics = $state(null);
  /** Мікро-прогрес agent loop під час research (крок LLM+tools). */
  researchAgentStep = $state(0);
  researchAgentMaxSteps = $state(25);
  researchLastTool = $state("");
  researchRole = $state("");

  /** План AUTO-режиму: чекліст у верхній частині чату. */
  taskPlan = $state(null);
  taskPlanExpanded = $state(false);

  lastUserMessage = $state("");

  // Архів чатів (минулі сесії, які можна розгорнути й продовжити).
  archiveOpen = $state(false);
  archiveSessions = $state.raw([]);
  archiveLoading = $state(false);

  sawToolEvents = false;
  pipelineOutputs = { researcher: "", analyst: "", reviewer: "" };
  eventSource = null;
  pollTimer = null;
  #runPollTimer = null;
  /** Скільки рядків progress_log research-pipeline уже показано в чаті. */
  #progressShown = 0;
  /** Запобігає дублюванню фінального system-рядка pipeline при polling. */
  #pipelineEndNotified = false;
  /** true після перезавантаження — polling підтягує історію з сервера. */
  #resumedRun = false;
  #initialized = false;
  #tabId;
  /** SSE вже доставив фінальну відповідь (POST може обірватися через таймаут проксі). */
  #streamFinished = false;
  #streamWaiter = null;
  /** Сесія, у якій запущено pipeline (прогрес лишається прив'язаним до неї). */
  #pipelineSessionId = null;
  /** Локальні знімки повідомлень при перемиканні між сесіями в архіві. */
  #sessionSnapshots = new Map();
  /** Після render_web_app — перевірити DOM у прихованому iframe. */
  #pendingArtifactVerify = null;
  #artifactVerifyCount = 0;
  static MAX_ARTIFACT_VERIFY = 3;
  static MAX_ARTIFACT_BUILD_ITERATIONS = 12;

  constructor(tabId) {
    this.#tabId = tabId;
  }

  get #storageKey() {
    return SESSION_KEY_PREFIX + this.#tabId;
  }

  get #pipelineStorageKey() {
    return PIPELINE_KEY_PREFIX + this.#tabId;
  }

  /** Викликається з панелі; повторні виклики (нові панелі) — no-op. */
  init() {
    if (this.#initialized) return;
    this.#initialized = true;
    this.#initSession();
    this.#loadRoles();
  }

  /** Закрити стрім/таймери та прибрати прив'язку сесії до вкладки. */
  dispose() {
    this.eventSource?.close();
    this.eventSource = null;
    this.#stopPolling();
    this.#stopRunPoll();
    try {
      localStorage.removeItem(this.#storageKey);
    } catch {
      /* storage unavailable */
    }
  }

  #setSessionId(sid) {
    this.sessionId = sid;
    try {
      localStorage.setItem(this.#storageKey, sid);
    } catch {
      /* storage unavailable */
    }
  }

  append(roleName, text, images = [], extra = {}) {
    const row = { id: crypto.randomUUID(), role: roleName, text, images, ...extra };
    if (
      this.#pipelineSessionId &&
      this.sessionId &&
      this.sessionId !== this.#pipelineSessionId
    ) {
      let snap = this.#sessionSnapshots.get(this.#pipelineSessionId);
      if (!snap) {
        snap = { messages: [], lastUserMessage: "" };
        this.#sessionSnapshots.set(this.#pipelineSessionId, snap);
      }
      snap.messages = [...snap.messages, row];
      return;
    }
    this.messages = [...this.messages, row];
  }

  /** Стиснути та прикріпити зображення (paste/drop/file picker). */
  async addImages(files) {
    for (const file of files) {
      if (this.attachments.length >= MAX_IMAGES_PER_MESSAGE) {
        this.error = `Максимум ${MAX_IMAGES_PER_MESSAGE} зображення на повідомлення`;
        return;
      }
      try {
        const { dataUrl, name } = await compressImage(file);
        this.attachments = [
          ...this.attachments,
          { id: crypto.randomUUID(), dataUrl, name },
        ];
      } catch {
        this.error = `Не вдалося обробити зображення ${file.name || ""}`;
      }
    }
  }

  removeAttachment(id) {
    this.attachments = this.attachments.filter((a) => a.id !== id);
  }

  #messageKey(m) {
    const text = String(m.text ?? "").slice(0, 240);
    return `${m.role}:${text}:${m.tool ?? ""}`;
  }

  /** Злити серверну історію з локальною — не втрачати повідомлення під час SSE/pipeline. */
  #mergeMessages(local, server) {
    if (!server.length) return local;
    if (!local.length) return server;
    const seen = new Set(local.map((m) => this.#messageKey(m)));
    const merged = [...local];
    for (const m of server) {
      const key = this.#messageKey(m);
      if (!seen.has(key)) {
        merged.push(m);
        seen.add(key);
      }
    }
    return merged;
  }

  async #loadHistory(sid, limit = CONTEXT_LIMIT, { merge = false } = {}) {
    try {
      const res = await fetch(
        `/api/agents/sessions/${encodeURIComponent(sid)}/messages?limit=${limit}`,
      );
      if (!res.ok) return;
      const data = await res.json();
      const serverMsgs = this.#mapServerMessages(data.messages ?? []);
      const shouldMerge = merge || this.streaming || this.isPipelineRunning;
      this.messages = shouldMerge
        ? this.#mergeMessages(this.messages, serverMsgs)
        : serverMsgs;
    } catch {
      /* history is best-effort */
    }
  }

  #mapServerMessages(rows) {
    return rows.map((m) => {
      if (m.role === "tool") {
        try {
          const t = JSON.parse(m.content);
          return {
            id: crypto.randomUUID(),
            role: "tool",
            tool: t.tool ?? "tool",
            args: t.args ?? {},
            result: t.result ?? "",
            done: true,
            failed: isToolError(t.result),
            expanded: false,
          };
        } catch {
          /* старий/невалідний формат — показуємо як текст */
        }
      }
      return {
        id: crypto.randomUUID(),
        role: m.role,
        text: m.content,
        images: m.attachments ?? [],
      };
    });
  }

  async #createSession() {
    try {
      const res = await fetch("/api/agents/sessions", { method: "POST" });
      if (res.ok) {
        const data = await res.json();
        this.#setSessionId(data.session_id);
      }
    } catch {
      /* optional */
    }
  }

  async #initSession() {
    let stored = null;
    try {
      stored = localStorage.getItem(this.#storageKey);
      if (!stored) {
        // Міграція зі старого глобального ключа: діалог успадковує перша вкладка.
        const legacy = localStorage.getItem(LEGACY_SESSION_KEY);
        if (legacy) {
          localStorage.removeItem(LEGACY_SESSION_KEY);
          localStorage.setItem(this.#storageKey, legacy);
          stored = legacy;
        }
      }
    } catch {
      /* storage unavailable */
    }
    if (stored) {
      this.sessionId = stored;
      await this.#loadHistory(stored);
      await this.#resumeIfRunning();
    } else {
      await this.#createSession();
    }
    await this.#resumePipelineAfterReload();
  }

  #persistPipeline() {
    if (!this.pipelineId) return;
    try {
      localStorage.setItem(
        this.#pipelineStorageKey,
        JSON.stringify({
          pipelineId: this.pipelineId,
          uiSessionId: this.#pipelineSessionId,
        }),
      );
    } catch {
      /* storage unavailable */
    }
  }

  #clearPipelineStorage() {
    try {
      localStorage.removeItem(this.#pipelineStorageKey);
    } catch {
      /* storage unavailable */
    }
  }

  /** Прибрати прив'язку pipeline з UI (бекенд може ще завершуватися у фоні). */
  #detachPipeline() {
    this.#stopPolling();
    this.#clearPipelineStorage();
    this.#pipelineSessionId = null;
    this.#pipelineEndNotified = false;
    this.#progressShown = 0;
    this.pipelineId = null;
    this.pipelineState = "";
    this.pipelinePhase = "";
    this.pipelineIteration = 0;
    this.pipelineScore = 0;
    this.pipelineOutputs = { researcher: "", analyst: "", reviewer: "" };
    this.researchAgentStep = 0;
    this.researchAgentMaxSteps = 25;
    this.researchLastTool = "";
    this.researchRole = "";
    if (!this.streaming) this.activity = "";
  }

  #readPipelineStorage() {
    try {
      const raw = localStorage.getItem(this.#pipelineStorageKey);
      if (!raw) return null;
      const data = JSON.parse(raw);
      if (!data?.pipelineId) return null;
      return data;
    } catch {
      return null;
    }
  }

  async #resumePipelineAfterReload() {
    const stored = this.#readPipelineStorage();
    if (stored) {
      await this.#attachPipeline(stored.pipelineId, stored.uiSessionId);
      return;
    }
    await this.#discoverRunningPipeline();
  }

  async #discoverRunningPipeline() {
    try {
      const res = await fetch("/api/pipeline/running");
      if (!res.ok) return;
      const data = await res.json();
      const pipelines = data.pipelines ?? [];
      if (!pipelines.length) return;
      const pick = pipelines[0];
      let uiSid = this.sessionId;
      const goalPrefix = (pick.goal ?? "").slice(0, 48);
      if (goalPrefix) {
        const sessRes = await fetch("/api/agents/sessions");
        if (sessRes.ok) {
          const sessData = await sessRes.json();
          const match = (sessData.sessions ?? []).find((s) =>
            (s.title ?? "").includes(goalPrefix.slice(0, 40)),
          );
          if (match?.session_id) uiSid = match.session_id;
        }
      }
      await this.#attachPipeline(pick.pipeline_id, uiSid);
    } catch {
      /* best-effort */
    }
  }

  async #attachPipeline(pid, uiSessionId) {
    try {
      const res = await fetch(`/api/pipeline/${encodeURIComponent(pid)}/status`);
      if (!res.ok) {
        this.#clearPipelineStorage();
        if (res.status === 404) this.#detachPipeline();
        return;
      }
      const status = await res.json();
      if (["done", "failed", "cancelled"].includes(status.state)) {
        this.#clearPipelineStorage();
        this.#detachPipeline();
        return;
      }

      const chatSid = uiSessionId || this.sessionId;
      this.#pipelineSessionId = chatSid;
      if (chatSid && chatSid !== this.sessionId) {
        this.#setSessionId(chatSid);
        await this.#loadHistory(chatSid, ARCHIVE_HISTORY_LIMIT);
      }

      this.pipelineId = pid;
      this.pipelineState = status.state;
      this.pipelinePhase = status.phase;
      this.pipelineMode = status.mode ?? "simple";
      this.pipelineIteration = status.iteration ?? 0;
      this.pipelineScore = status.convergence_score ?? 0;
      if (status.goal) this.pipelineGoal = status.goal;
      if (status.mode === "research") this.taskMode = "research";
      this.#progressShown = 0;
      this.pipelineOutputs = { researcher: "", analyst: "", reviewer: "" };
      this.#replayPipelineProgress(status);
      this.#persistPipeline();
      this.#stopPolling();
      this.pollTimer = setInterval(() => this.#pollPipeline(), 2000);
      await this.#pollPipeline();
    } catch {
      this.#clearPipelineStorage();
    }
  }

  #replayPipelineProgress(status) {
    const log = status.progress_log ?? [];
    const hasResumeNote = this.messages.some(
      (m) => m.text?.includes("продовжую відстеження pipeline"),
    );
    if (!hasResumeNote) {
      const hasUserGoal =
        status.goal &&
        this.messages.some(
          (m) => m.role === "user" && m.text?.includes(status.goal.slice(0, 40)),
        );
      if (!hasUserGoal && status.goal) {
        this.append("user", status.goal);
      }
      this.append("system", "Глибокий аналіз: продовжую відстеження pipeline…");
    }
    for (; this.#progressShown < log.length; this.#progressShown++) {
      const line = log[this.#progressShown];
      if (!this.messages.some((m) => m.role === "system" && m.text === line)) {
        this.append("system", line);
      }
    }
    for (const phase of PHASES) {
      const out = status[`${phase}_output`];
      if (out) {
        this.pipelineOutputs[phase] = out;
        const label =
          status.mode === "research" && phase === "reviewer"
            ? "Research Report"
            : phase[0].toUpperCase() + phase.slice(1);
        const text = `[${label}] ${out}`;
        if (!this.messages.some((m) => m.text === text)) {
          this.append("assistant", text);
        }
      }
    }
    if (status.reviewer_output && status.mode === "research") {
      const text = `[Research Report] ${status.reviewer_output}`;
      if (!this.messages.some((m) => m.text === text)) {
        this.pipelineOutputs.reviewer = status.reviewer_output;
        this.append("assistant", text);
      }
    }
  }

  /** Після перезавантаження: якщо agent loop ще працює — SSE + polling історії. */
  async #resumeIfRunning() {
    if (!this.sessionId) return;
    try {
      const res = await fetch(
        `/api/agents/sessions/${encodeURIComponent(this.sessionId)}/status`,
      );
      if (!res.ok) return;
      const data = await res.json();
      if (!data.running) return;

      this.streaming = true;
      this.activity = data.activity || "думає…";
      this.sawToolEvents = false;
      this.#streamFinished = false;
      this.error = "";
      this.#resumedRun = true;

      const streamDone = this.#waitForStreamDone();
      await this.#openStream(this.sessionId);
      this.#startRunPoll();

      streamDone
        .catch((e) => {
          if (!this.#streamFinished) {
            this.error = this.#normalizeError(e.message || e);
          }
        })
        .finally(() => this.#finishStreaming());
    } catch {
      /* best-effort */
    }
  }

  #startRunPoll() {
    this.#stopRunPoll();
    this.#runPollTimer = setInterval(() => this.#pollRunState(), 2000);
  }

  #stopRunPoll() {
    if (this.#runPollTimer) {
      clearInterval(this.#runPollTimer);
      this.#runPollTimer = null;
    }
  }

  async #pollRunState() {
    if (!this.sessionId || !this.streaming) return this.#stopRunPoll();
    try {
      const statusRes = await fetch(
        `/api/agents/sessions/${encodeURIComponent(this.sessionId)}/status`,
      );
      if (statusRes.ok) {
        const status = await statusRes.json();
        if (status.activity && !this.isResearchActive) this.activity = status.activity;
        if (status.quality) this.qualityMetrics = status.quality;
        if (!status.running && !this.#streamFinished) {
          await this.#loadHistory(this.sessionId, CONTEXT_LIMIT, { merge: true });
          this.#streamFinished = true;
          this.#finishStreamWait({ recovered: true });
          this.error = "";
          this.#finishStreaming();
          return;
        }
      }
    } catch {
      /* keep polling */
    }
  }

  #finishStreaming() {
    this.streaming = false;
    this.activity = "";
    this.streamingThinking = "";
    this.chatMode = "";
    this.researchAgentStep = 0;
    this.researchLastTool = "";
    this.researchRole = "";
    this.#resumedRun = false;
    this.#stopRunPoll();
    this.eventSource?.close();
    this.eventSource = null;
  }

  queueArtifactVerify(meta) {
    if (meta?.url) this.#pendingArtifactVerify = meta;
  }

  resetArtifactVerifyCount() {
    this.#artifactVerifyCount = 0;
  }

  async requestArtifactAutoFix({ appId, url, title, issues, screenshot }) {
    if (this.streaming || this.#artifactVerifyCount >= AgentChatStore.MAX_ARTIFACT_VERIFY) {
      return;
    }
    this.#artifactVerifyCount += 1;
    const list = (issues ?? []).map((i) => `- ${i}`).join("\n");
    const aid = appId || "app";
    const msg = `Автоперевірка HTML-додатку «${title || "Додаток"}» (app_id: ${aid}) виявила проблеми:

${list}

На скріншоті — поточний стан превʼю. Обовʼязково виправ через patch_file у apps/{slug}/src/, потім bundle_web_app(app_id="${aid}").
Не переписуй весь HTML через render_web_app.
Для шахів: CSS grid 8×8, Unicode ♔♕♖♗♘♙, клік-фігура → клік-клітинка, кнопки з addEventListener.
У фінальній відповіді — лише короткий текст після verified=true, без HTML.`;

    await this.sendMessage(msg, {
      auto: true,
      images: screenshot ? [screenshot] : [],
    });
  }

  /** Чи показувати placeholder «генерує…» після останнього user-повідомлення. */
  get showGeneratingPlaceholder() {
    if (!this.streaming) return false;
    const lastUserIdx = this.messages.findLastIndex((m) => m.role === "user");
    const tail = lastUserIdx < 0 ? this.messages : this.messages.slice(lastUserIdx + 1);
    return !tail.some((m) => m.role === "assistant");
  }

  /** Research через чат або активний research-pipeline. */
  get isResearchActive() {
    return (
      this.isPipelineRunning ||
      (this.streaming &&
        (this.resolvedTaskMode === "research" ||
          this.taskMode === "research" ||
          this.pipelineMode === "research"))
    );
  }

  /** Текст запиту користувача для банера дослідження. */
  get researchGoalText() {
    return (this.lastUserMessage || this.pipelineGoal || "").trim();
  }

  /** Чи виконується research/simple pipeline прямо зараз. */
  get isPipelineRunning() {
    return (
      !!this.pipelineId &&
      !!this.pipelineState &&
      !["done", "failed", "cancelled"].includes(this.pipelineState)
    );
  }

  /** Pipeline у фазі формування звіту після зупинки. */
  get isPipelineFinalizing() {
    return this.pipelineState === "cancelling";
  }

  /** Стабільний рядок у шапці: research: planning · цикл 1 */
  get displayActivity() {
    if (this.isResearchActive) {
      return this.researchProgressDisplay.headline;
    }
    return this.activity || "думає…";
  }

  /** Tooltip з актуальним прогресом research для шапки / блоку статусу. */
  get researchActivityTooltip() {
    const p = this.researchProgressDisplay;
    return p.detail || p.headline;
  }

  /** Sync research step budget from backend status / SSE. */
  #syncResearchMaxSteps({ maxSteps = 0, pipelinePhase = "", researchRole = "" } = {}) {
    this.researchAgentMaxSteps = resolveResearchMaxSteps(
      maxSteps,
      pipelinePhase || this.pipelinePhase,
      researchRole || this.researchRole,
    );
  }

  /** Не оновлювати activity під час research — прогрес у phase-track і detail. */
  #setActivity(text, { force = false } = {}) {
    if (!force && this.isResearchActive) return;
    this.activity = text;
  }

  /** Phase-aware рядки прогресу для блоку «дослідження» в чаті. */
  get researchProgressDisplay() {
    return formatResearchProgressSummary({
      pipelinePhase: this.pipelinePhase,
      metrics: this.qualityMetrics,
      agentStep: this.researchAgentStep,
      agentMaxSteps: this.researchAgentMaxSteps,
      isFinalizing: this.isPipelineFinalizing,
      researchRole: this.researchRole,
      lastTool: this.researchLastTool,
    });
  }

  /** Людиночитна фаза для смуги pipeline зверху. */
  get researchPhaseBarLabel() {
    if (this.isPipelineFinalizing) return "формую звіт…";
    return researchPhaseLabel(this.pipelinePhase);
  }

  /** Сесія з активним pipeline (може відрізнятись від поточної при перегляді архіву). */
  get pipelineSessionId() {
    return this.#pipelineSessionId;
  }

  /** Закрити архів і повернутись до поточного чату без зміни сесії. */
  closeArchive() {
    this.archiveOpen = false;
  }

  /** Чи є активне дослідження в іншій сесії, ніж та, що зараз відкрита. */
  isPipelineOnSession(sid) {
    return this.isPipelineRunning && sid === this.#pipelineSessionId;
  }

  #stashSession(sid = this.sessionId) {
    if (!sid) return;
    this.#sessionSnapshots.set(sid, {
      messages: this.messages,
      lastUserMessage: this.lastUserMessage,
    });
  }

  #restoreSnapshot(sid) {
    const snap = this.#sessionSnapshots.get(sid);
    if (!snap) return false;
    this.messages = snap.messages;
    this.lastUserMessage = snap.lastUserMessage;
    this.#sessionSnapshots.delete(sid);
    return true;
  }

  prefillArtifactFix(errorMessage, meta = {}) {
    const title = meta.title ? ` «${meta.title}»` : "";
    const url = meta.url ? `\nURL: ${meta.url}` : "";
    this.input = `Виправ помилку в HTML-додатку${title}:${url}\n\nПомилка:\n${errorMessage}`;
  }

  /** Анімація на останньому assistant-повідомленні поточного ходу. */
  isAssistantGenerating(m, idx) {
    if (!this.streaming || m.role !== "assistant") return false;
    const lastUserIdx = this.messages.findLastIndex((x) => x.role === "user");
    if (idx <= lastUserIdx) return false;
    const lastAsstIdx = this.messages.findLastIndex((x) => x.role === "assistant");
    return idx === lastAsstIdx;
  }

  /** Новий чат: поточна сесія лишається в архіві, починаємо з чистого контексту. */
  async newChat() {
    if (this.streaming) return;
    this.#detachPipeline();
    this.error = "";
    this.pendingApproval = null;
    this.messages = [];
    this.lastUserMessage = "";
    this.taskPlan = null;
    this.taskPlanExpanded = false;
    this.archiveOpen = false;
    this.sessionId = null;
    await this.#createSession();
  }

  // ── Архів чатів ────────────────────────────────────────────
  async toggleArchive() {
    this.archiveOpen = !this.archiveOpen;
    if (this.archiveOpen) await this.refreshArchive();
  }

  async refreshArchive() {
    this.archiveLoading = true;
    try {
      const res = await fetch("/api/agents/sessions");
      if (res.ok) {
        const data = await res.json();
        this.archiveSessions = data.sessions ?? [];
      }
    } catch {
      /* best-effort */
    } finally {
      this.archiveLoading = false;
    }
  }

  /** Розгорнути сесію з архіву й продовжити її в цій вкладці. */
  async resumeSession(sid) {
    if (this.streaming) return;
    // Вже на цій сесії — просто закрити архів, не перезавантажувати історію.
    if (sid === this.sessionId) {
      this.archiveOpen = false;
      return;
    }
    if (this.isPipelineRunning && this.#pipelineSessionId && sid !== this.#pipelineSessionId) {
      this.error =
        "Дослідження ще виконується — поверніться до чату з дослідженням або зупиніть pipeline (⏹ стоп).";
      return;
    }
    this.error = "";
    this.pendingApproval = null;
    this.#stashSession();
    this.#setSessionId(sid);
    this.lastUserMessage = "";
    if (!this.#restoreSnapshot(sid)) {
      this.messages = [];
      await this.#loadHistory(sid, ARCHIVE_HISTORY_LIMIT);
    }
    await this.#resumeIfRunning();
    this.archiveOpen = false;
  }

  /** Повернутись до сесії з активним pipeline (після перегляду іншого чату в архіві). */
  async resumePipelineSession() {
    if (!this.#pipelineSessionId || this.streaming) return;
    await this.resumeSession(this.#pipelineSessionId);
  }

  async deleteSession(sid) {
    try {
      const res = await fetch(`/api/agents/sessions/${encodeURIComponent(sid)}`, {
        method: "DELETE",
      });
      if (!res.ok && res.status !== 404) throw new Error(await res.text());
      this.archiveSessions = this.archiveSessions.filter((s) => s.session_id !== sid);
      if (sid === this.sessionId) {
        // Видалили активну сесію — починаємо нову з порожнім контекстом.
        this.messages = [];
        this.sessionId = null;
        await this.#createSession();
      }
    } catch (e) {
      this.error = String(e.message || e);
    }
  }

  async clearContext() {
    if (this.streaming) return;
    this.error = "";
    this.pendingApproval = null;
    this.messages = [];
    if (!this.sessionId) return;
    try {
      await fetch(`/api/agents/sessions/${encodeURIComponent(this.sessionId)}/messages`, {
        method: "DELETE",
      });
    } catch {
      /* best-effort */
    }
  }

  async #loadRoles() {
    try {
      const res = await fetch("/api/agents/roles");
      if (res.ok) {
        const data = await res.json();
        if (data.roles?.length) this.roles = data.roles;
      }
    } catch {
      /* keep defaults */
    }
  }

  // ── SSE chat ───────────────────────────────────────────────
  #normalizeError(raw) {
    const text = String(raw || "");
    if (/upstream error/i.test(text)) {
      return "З'єднання перервано проксі (Railway/Tailscale). Результат могло бути збережено в чаті.";
    }
    if (/SSE connection lost/i.test(text)) {
      return "З'єднання SSE перервано (проксі/таймаут). Оновіть чат — інструменти могли виконатись на сервері.";
    }
    if (text.startsWith("<") && text.includes("502")) {
      return "Bad Gateway — сервер тимчасово недоступний.";
    }
    return text.slice(0, 400) || "Unknown error";
  }

  #finishStreamWait(data) {
    if (this.#streamWaiter) {
      this.#streamWaiter.resolve(data);
      this.#streamWaiter = null;
    }
  }

  #failStreamWait(err) {
    if (this.#streamWaiter) {
      this.#streamWaiter.reject(err);
      this.#streamWaiter = null;
    }
  }

  #waitForStreamDone(timeoutMs = 1_800_000) {
    return new Promise((resolve, reject) => {
      this.#streamWaiter = { resolve, reject };
      setTimeout(() => {
        if (this.#streamWaiter) {
          this.#streamWaiter = null;
          reject(new Error("Timeout waiting for agent response"));
        }
      }, timeoutMs);
    });
  }

  async #sessionRunning(sid = this.sessionId) {
    if (!sid) return false;
    try {
      const res = await fetch(
        `/api/agents/sessions/${encodeURIComponent(sid)}/status`,
      );
      if (!res.ok) return false;
      const status = await res.json();
      return !!status.running;
    } catch {
      return false;
    }
  }

  async #recoverFromSseDrop(sid) {
    if (this.#streamFinished || !sid) return true;
    try {
      const res = await fetch(
        `/api/agents/sessions/${encodeURIComponent(sid)}/status`,
      );
      if (!res.ok) return false;
      const status = await res.json();
      if (status.running) return false;
      await this.#loadHistory(sid, CONTEXT_LIMIT, { merge: true });
      this.#streamFinished = true;
      this.#finishStreamWait({ recovered: true });
      return true;
    } catch {
      return false;
    }
  }

  #openStream(sid) {
    return new Promise((resolve) => {
      this.eventSource?.close();
      this.eventSource = new EventSource(
        `/api/agents/sessions/${encodeURIComponent(sid)}/stream`,
      );
      this.eventSource.onopen = () => resolve();
      this.eventSource.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data);
          this.#handleStreamEvent(data);
        } catch {
          /* skip malformed */
        }
      };
      this.eventSource.onerror = () => {
        const es = this.eventSource;
        if (this.#streamFinished) {
          es?.close();
          this.eventSource = null;
          return;
        }
        void this.#recoverFromSseDrop(sid).then(async (ok) => {
          if (ok || this.#streamFinished) {
            es?.close();
            if (this.eventSource === es) this.eventSource = null;
            return;
          }
          // Агент ще працює — polling дочекається завершення без помилки.
          if (await this.#sessionRunning(sid)) {
            es?.close();
            if (this.eventSource === es) this.eventSource = null;
            return;
          }
          if (!this.#streamFinished) {
            this.#failStreamWait(new Error("SSE connection lost"));
          }
          es?.close();
          if (this.eventSource === es) this.eventSource = null;
        });
      };
      // Fallback: don't hang forever if open never fires.
      setTimeout(resolve, 1500);
    });
  }

  #handleStreamEvent(data) {
    if (data.type === "mode_selected") {
      this.resolvedTaskMode = data.mode ?? "";
      this.#setActivity(`режим: ${data.mode ?? "auto"}`);
    } else if (data.type === "quality_metrics") {
      this.qualityMetrics = data.metrics ?? null;
      if (data.metrics?.pipeline_phase) this.pipelinePhase = data.metrics.pipeline_phase;
      if (this.isResearchActive || this.pipelineMode === "research") {
        this.#syncResearchMaxSteps({
          maxSteps: data.metrics?.agent_max_steps,
          pipelinePhase: data.metrics?.pipeline_phase,
        });
      }
    } else if (data.type === "pipeline_progress") {
      const line = String(data.line ?? "pipeline…").trim();
      this.#setActivity(line.slice(0, 120));
      if (line && !this.messages.some((m) => m.role === "system" && m.text === line)) {
        this.append("system", line);
      }
    } else if (data.type === "pipeline_started") {
      if (data.pipeline_id && data.mode === "research") {
        this.pipelineMode = "research";
        this.watchPipeline(data.pipeline_id);
        this.append("system", "Глибоке дослідження: DAG pipeline запущено…");
      }
    } else if (data.type === "status") {
      if (data.chat_mode && !this.isResearchActive) this.chatMode = data.chat_mode;
      if (this.isResearchActive || this.pipelineMode === "research") {
        if (data.pipeline_phase) this.pipelinePhase = data.pipeline_phase;
        if (data.research_role) this.researchRole = data.research_role;
        if (data.iteration) this.researchAgentStep = data.iteration;
        this.#syncResearchMaxSteps({
          maxSteps: data.max_steps,
          pipelinePhase: data.pipeline_phase || this.pipelinePhase,
          researchRole: data.research_role || this.researchRole,
        });
      } else {
        const mode = this.chatMode ? `${this.chatMode} · ` : "";
        if (data.state === "llm_retry") {
          const delay = data.delay_seconds ? ` · ${data.delay_seconds}s` : "";
          this.#setActivity(`${mode}повтор LLM · спроба ${data.attempt}/${data.max_attempts}${delay}`);
        } else if (data.state === "planning") {
          this.#setActivity(`${mode}планування… · крок ${data.iteration ?? 1}${data.max_steps ? `/${data.max_steps}` : ""}`);
        } else if (data.state === "checkpoint") {
          this.#setActivity(`${mode}checkpoint · фаза ${data.phase ?? "?"} · крок ${data.iteration ?? 1}${data.max_steps ? `/${data.max_steps}` : ""}`);
        } else if (data.state === "summarizing") {
          this.#setActivity(`${mode}підсумок… · крок ${data.iteration ?? 1}`);
        } else {
          this.#setActivity(`${mode}думає… · крок ${data.iteration ?? 1}`);
        }
      }
    } else if (data.type === "test_result") {
      this.#setActivity(
        data.result?.includes('"ok": true') || data.result?.includes('"ok":true')
          ? "тести пройдено ✓"
          : "тести не пройдено — виправлення…",
      );
    } else if (data.type === "thinking") {
      this.streamingThinking = String(data.content ?? "");
    } else if (data.type === "tool_start") {
      this.sawToolEvents = true;
      const a = data.args ?? {};
      const summary = a.cmd ?? a.path ?? a.query ?? "";
      if (this.isResearchActive || this.pipelineMode === "research") {
        this.researchLastTool = data.tool + (summary ? `: ${String(summary).slice(0, 72)}` : "");
      } else {
        const mode = this.resolvedTaskMode || this.chatMode;
        const modeLabel = mode ? `${mode} · ` : "";
        this.#setActivity(summary ? `${modeLabel}${data.tool}: ${summary}` : `${modeLabel}${data.tool}`);
      }
      this.messages = [
        ...this.messages,
        {
          id: crypto.randomUUID(),
          role: "tool",
          tool: data.tool,
          args: data.args ?? {},
          result: "",
          done: false,
          expanded: false,
        },
      ];
    } else if (data.type === "tool_done") {
      const idx = this.messages.findLastIndex(
        (m) => m.role === "tool" && m.tool === data.tool && !m.done,
      );
      const failed = isToolError(data.result);
      // Агент запустив pipeline через tool — одразу стежимо за прогресом у чаті.
      if (!failed && ["start_pipeline", "run_kanban_task"].includes(data.tool)) {
        try {
          const r = JSON.parse(data.result ?? "");
          if (r?.pipeline_id && r.pipeline_id !== this.pipelineId) {
            this.append(
              "system",
              `Pipeline запущено (${r.mode === "research" ? "research" : "simple"}): ${r.pipeline_id}`,
            );
            this.watchPipeline(r.pipeline_id);
          }
        } catch {
          /* result не JSON — ігноруємо */
        }
      }
      if (idx >= 0) {
        this.messages = this.messages.map((m, i) =>
          i === idx
            ? { ...m, done: true, failed, result: data.result ?? "", args: data.args ?? m.args }
            : m,
        );
      } else {
        this.sawToolEvents = true;
        this.messages = [
          ...this.messages,
          {
            id: crypto.randomUUID(),
            role: "tool",
            tool: data.tool,
            args: data.args ?? {},
            result: data.result ?? "",
            done: true,
            failed,
            expanded: false,
          },
        ];
      }
      if (!failed && ["start_server", "stop_server"].includes(data.tool)) {
        import("./previewSession.svelte.js")
          .then((m) => m.previewSession.onToolDone(data.tool, data.result ?? "", failed))
          .catch(() => {});
      }
      this.#setActivity("думає…");
    } else if (data.type === "skill_learned" || data.type === "skill_updated") {
      const verb = data.type === "skill_learned" ? "вивчено" : "оновлено";
      const title = data.title || "без назви";
      const note = data.note_id ? ` · ${data.note_id}` : "";
      const tool = data.tool ? ` (${data.tool})` : "";
      let line = `Скіл ${verb}: «${title}»${tool}${note} — збережено в Memory`;
      if (data.instruction) {
        const hint = String(data.instruction).replace(/\s+/g, " ").trim();
        if (hint) {
          line += `\n${hint.length > 220 ? `${hint.slice(0, 220)}…` : hint}`;
        }
      }
      this.append("system", line);
      this.#setActivity(data.type === "skill_learned" ? "скіл вивчено" : "скіл оновлено");
    } else if (data.type === "plan_update") {
      const plan = data.plan ?? {};
      if (plan.items?.length) {
        this.taskPlan = plan;
      }
    } else if (data.type === "plan_cleared") {
      this.taskPlan = null;
      this.taskPlanExpanded = false;
    } else if (data.type === "done") {
      this.#streamFinished = true;
      if (data.session_id && data.session_id !== this.sessionId) {
        this.#setSessionId(data.session_id);
      }
      if (data.task_mode) {
        this.resolvedTaskMode = data.task_mode;
      }
      if (data.pipeline_id && data.task_mode === "research") {
        this.watchPipeline(data.pipeline_id);
      }
      if (data.quality) {
        this.qualityMetrics = data.quality;
      }
      if (data.reply) {
        const thinking = this.streamingThinking;
        this.streamingThinking = "";
        this.chatMode = "";
        this.append("assistant", data.reply, [], thinking ? { thinking } : {});
      } else {
        this.streamingThinking = "";
        this.chatMode = "";
      }
      if (data.pending_hitl) {
        this.pendingApproval = data.pending_hitl;
      }
      if (!this.sawToolEvents && data.tools_used?.length) {
        this.append("system", `Tools: ${data.tools_used.join(", ")}`);
      }
      this.#finishStreamWait(data);
      this.eventSource?.close();
      this.eventSource = null;
    } else if (data.type === "error") {
      this.#streamFinished = true;
      this.error = this.#normalizeError(data.message || "Agent error");
      this.#failStreamWait(new Error(data.message || "Agent error"));
      this.eventSource?.close();
      this.eventSource = null;
    }
  }

  toggleTool(id) {
    this.messages = this.messages.map((m) =>
      m.id === id ? { ...m, expanded: !m.expanded } : m,
    );
  }

  toggleTaskPlanExpanded() {
    this.taskPlanExpanded = !this.taskPlanExpanded;
  }

  /** Term id першої термінальної панелі активної вкладки (exec-команди агента йдуть туди). */
  #activeTerminalId(node = workspace.activeTab?.root) {
    if (!node) return null;
    if (node.type === "leaf") {
      return node.pane === "terminal" ? (node.term ?? null) : null;
    }
    for (const child of node.children) {
      const term = this.#activeTerminalId(child);
      if (term) return term;
    }
    return null;
  }

  async #sendChatRequest(message, hitlActionId = null, images = []) {
    const sid = this.sessionId;
    const body = {
      message,
      role: this.role,
      session_id: sid,
      hitl_action_id: hitlActionId,
      terminal_id: this.#activeTerminalId(),
      images,
      task_mode: this.taskMode,
    };
    if (sid) {
      this.#streamFinished = false;
      const streamDone = this.#waitForStreamDone();
      await this.#openStream(sid);
      this.#startRunPoll();
      let postError = null;
      try {
        const res = await fetch(`/api/agents/sessions/${encodeURIComponent(sid)}/chat/stream`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        if (!res.ok) {
          postError = new Error(await res.text());
        }
      } catch (e) {
        postError = e;
      }
      const data = await streamDone.catch((e) => {
        if (postError && !this.#streamFinished) throw postError;
        throw e;
      });
      if (postError && !this.#streamFinished) throw postError;
      return data;
    }
    const res = await fetch("/api/agents/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    if (data.session_id && data.session_id !== this.sessionId) {
      this.#setSessionId(data.session_id);
    }
    return data;
  }

  async runDirectBundle(appId, meta = {}) {
    const id = String(appId ?? "").trim();
    if (!id || this.streaming) return false;
    const toolMsgId = crypto.randomUUID();
    this.messages = [
      ...this.messages,
      {
        id: toolMsgId,
        role: "tool",
        tool: "bundle_web_app",
        args: { app_id: id },
        result: "",
        done: false,
        failed: false,
        expanded: true,
      },
    ];
    this.activity = `збірка HTML + verify · ${id}`;
    try {
      const res = await fetch(`/api/sandbox/artifact/${encodeURIComponent(id)}/bundle`, {
        method: "POST",
        credentials: "include",
      });
      const body = await res.json().catch(() => ({}));
      const failed = !res.ok || Boolean(body?.error);
      const resultText = failed
        ? JSON.stringify({
            error: body?.error || body?.detail || `HTTP ${res.status}`,
            app_id: id,
          })
        : JSON.stringify(body);
      this.messages = this.messages.map((m) =>
        m.id === toolMsgId
          ? { ...m, done: true, failed, result: resultText, expanded: !failed }
          : m,
      );
      if (!failed) {
        import("./previewSession.svelte.js")
          .then((m) => m.previewSession.onToolDone("bundle_web_app", resultText, false))
          .catch(() => {});
        const title = meta.title || body?.title || id;
        this.append("system", `Превʼю зібрано для «${title}» — натисніть ▶ у чаті.`);
        return true;
      }
      this.append(
        "system",
        `Помилка збірки превʼю (${id}): ${body?.error || body?.detail || res.status}`,
      );
      return false;
    } catch (e) {
      const err = String(e?.message || e);
      this.messages = this.messages.map((m) =>
        m.id === toolMsgId
          ? {
              ...m,
              done: true,
              failed: true,
              result: JSON.stringify({ error: err, app_id: id }),
            }
          : m,
      );
      this.append("system", `Помилка збірки превʼю: ${err}`);
      return false;
    } finally {
      this.activity = "";
    }
  }

  async sendMessage(textOverride = null, options = {}) {
    const text = (textOverride ?? this.input).trim();
    const images =
      options.images?.length
        ? options.images
        : textOverride
          ? []
          : this.attachments.map((a) => a.dataUrl);
    if ((!text && !images.length) || this.streaming) return;

    if (!textOverride) {
      this.input = "";
      this.attachments = [];
    }
    this.lastUserMessage = text;
    this.resolvedTaskMode = "";
    this.qualityMetrics = null;
    this.taskPlan = null;
    this.taskPlanExpanded = false;
    this.append("user", text, images);
    this.streaming = true;
    this.activity = "думає…";
    this.sawToolEvents = false;
    this.error = "";

    try {
      const data = await this.#sendChatRequest(text, null, images);
      if (data?.reply && !this.#streamFinished) {
        this.append("assistant", data.reply ?? "");
      }
      if (data?.task_mode) this.resolvedTaskMode = data.task_mode;
      if (data?.quality) this.qualityMetrics = data.quality;
      if (data?.pending_hitl) this.pendingApproval = data.pending_hitl;
      if (!this.sawToolEvents && data?.tools_used?.length) {
        this.append("system", `Tools: ${data.tools_used.join(", ")}`);
      }
    } catch (e) {
      const errText = this.#normalizeError(e.message || e);
      if (!this.#streamFinished) {
        const stillRunning = await this.#sessionRunning();
        if (stillRunning) {
          try {
            await this.#waitForStreamDone();
          } catch {
            this.error = errText;
          }
        } else {
          this.error = errText;
        }
      } else if (!this.error) {
        this.error = errText;
      }
    } finally {
      if (this.#streamFinished || !(await this.#sessionRunning())) {
        this.#finishStreaming();
      }
    }
  }

  /** Зупинити активний запит: бекенд перерве loop на наступному чекпоінті. */
  async cancelChat() {
    if (!this.streaming || !this.sessionId) return;
    // Research pipeline: повна зупинка зі звітом (не лише stop-generation).
    if (this.isPipelineRunning && this.pipelineId) {
      await this.cancelPipeline();
      return;
    }
    this.activity = "зупиняю…";
    try {
      await fetch(`/api/agents/sessions/${encodeURIComponent(this.sessionId)}/cancel`, {
        method: "POST",
      });
    } catch {
      /* best-effort */
    }
  }

  /** Перезапустити останній запит користувача. */
  async retryLast() {
    if (this.streaming || !this.lastUserMessage) return;
    await this.sendMessage(this.lastUserMessage);
  }

  async approveAction(approved) {
    if (!this.pendingApproval) return;
    this.error = "";
    const actionId =
      this.pendingApproval.action_id ??
      this.pendingApproval.id ??
      this.pendingApproval.approval_id;
    try {
      const res = await fetch(
        `/api/agents/hitl/${encodeURIComponent(actionId)}/approve?approved=${approved}`,
        { method: "POST" },
      );
      if (!res.ok) throw new Error(await res.text());
      if (!approved) {
        this.append("system", "Дію відхилено.");
        this.pendingApproval = null;
        return;
      }
      this.append("system", "Дію схвалено — продовжую…");
      this.streaming = true;
      this.activity = "думає…";
      this.sawToolEvents = false;
      const data = await this.#sendChatRequest(this.lastUserMessage, actionId);
      if (data?.reply && !this.#streamFinished) {
        this.append("assistant", data.reply ?? "");
      }
      this.pendingApproval = data?.pending_hitl ?? null;
      if (!this.sawToolEvents && data?.tools_used?.length) {
        this.append("system", `Tools: ${data.tools_used.join(", ")}`);
      }
    } catch (e) {
      if (!this.#streamFinished) {
        this.error = this.#normalizeError(e.message || e);
      }
    } finally {
      this.#finishStreaming();
    }
  }

  /** Запустити research pipeline із тексту повідомлення (режим «Глибокий аналіз»). */
  async #startResearch(goal) {
    if (
      this.pipelineId &&
      this.pipelineState &&
      !["done", "failed", "cancelled"].includes(this.pipelineState)
    ) {
      this.error = "Дослідження вже виконується — дочекайтесь завершення або зупиніть (⏹ стоп).";
      return;
    }
    this.error = "";
    this.append("system", "Глибоке дослідження: запускаю DAG pipeline…");
    try {
      const res = await fetch("/api/pipeline/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          goal,
          mode: "research",
          terminal_id: this.#activeTerminalId(),
          // Сесія чату: бекенд персистить goal і фінальний звіт у її історію,
          // щоб уточнювальні питання після дослідження мали контекст.
          session_id: this.sessionId,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      this.watchPipeline(data.pipeline_id);
    } catch (e) {
      this.error = String(e.message || e);
    }
  }

  // ── Pipeline (background + live polling) ───────────────────
  #stopPolling() {
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  watchPipeline(pid) {
    this.#pipelineSessionId = this.sessionId;
    this.pipelineId = pid;
    this.pipelineState = "running";
    this.pipelinePhase = "intake";
    this.pipelineOutputs = { researcher: "", analyst: "", reviewer: "" };
    this.pipelineMode = "research";
    this.pipelineIteration = 0;
    this.pipelineScore = 0;
    this.#progressShown = 0;
    this.#pipelineEndNotified = false;
    this.researchAgentStep = 0;
    this.researchAgentMaxSteps = 25;
    this.researchLastTool = "";
    this.researchRole = "";
    this.#persistPipeline();
    this.#stopPolling();
    this.pollTimer = setInterval(() => this.#pollPipeline(), 2000);
  }

  async #pollPipeline() {
    if (!this.pipelineId) return this.#stopPolling();
    try {
      const res = await fetch(`/api/pipeline/${this.pipelineId}/status`);
      if (!res.ok) {
        if (res.status === 404) this.#detachPipeline();
        return;
      }
      const data = await res.json();
      // Fallback: cancelling без активного finalize на сервері — вважаємо завершеним.
      if (data.state === "cancelling") {
        const finalized =
          data.reviewer_output ||
          (data.progress_log ?? []).some(
            (l) =>
              /готовий \(\d+ символів\)/.test(l) ||
              l.startsWith("Збій FinalReport:") ||
              l.startsWith("Збій звіту за зупинкою:") ||
              l.includes("fallback,"),
          );
        if (finalized) data.state = "cancelled";
      }
      this.pipelinePhase = data.phase;
      this.pipelineState = data.state;
      this.pipelineMode = data.mode ?? "simple";
      this.pipelineIteration = data.iteration ?? 0;
      this.pipelineScore = data.convergence_score ?? 0;
      if (data.goal) this.pipelineGoal = data.goal;
      if (data.mode === "research") {
        this.qualityMetrics = researchQualityFromStatus(data);
        if (data.phase) this.pipelinePhase = data.phase;
        this.#syncResearchMaxSteps({
          maxSteps: data.agent_max_steps,
          pipelinePhase: data.phase,
        });
      }

      // Research-режим: проміжні підсумки стадій виводимо в чат у міру появи.
      const log = data.progress_log ?? [];
      for (; this.#progressShown < log.length; this.#progressShown++) {
        const line = log[this.#progressShown];
        if (!this.messages.some((m) => m.role === "system" && m.text === line)) {
          this.append("system", line);
        }
      }

      for (const phase of PHASES) {
        const out = data[`${phase}_output`];
        if (out && !this.pipelineOutputs[phase]) {
          this.pipelineOutputs[phase] = out;
          const label =
            data.mode === "research" && phase === "reviewer"
              ? data.state === "cancelled"
                ? "Research Report — частковий"
                : "Research Report"
              : phase[0].toUpperCase() + phase.slice(1);
          this.append("assistant", `[${label}] ${out}`);
        }
      }
      if (data.pending_hitl) {
        this.pendingApproval = data.pending_hitl;
      }
      if (["done", "failed", "cancelled"].includes(data.state)) {
        if (!this.#pipelineEndNotified) {
          this.#pipelineEndNotified = true;
          const pid = this.pipelineId;
          if (data.state === "done") {
            this.append("system", `Pipeline ${pid}: завершено`);
          } else if (data.state === "cancelled") {
            const hasReport = Boolean(data.reviewer_output || this.pipelineOutputs.reviewer);
            this.append(
              "system",
              hasReport
                ? `Pipeline ${pid}: зупинено — частковий звіт готовий`
                : `Pipeline ${pid}: зупинено без звіту — спробуйте ще раз або уточніть запит`,
            );
          }
        }
        if (!this.streaming) this.activity = "";
        this.#detachPipeline();
      }
    } catch {
      /* keep polling */
    }
  }

  /** Примусово прибрати застряглий pipeline з UI (і закрити на бекенді). */
  async dismissPipeline() {
    const pid = this.pipelineId;
    this.#detachPipeline();
    if (!pid) return;
    try {
      await fetch(`/api/pipeline/${encodeURIComponent(pid)}/status`);
    } catch {
      /* best-effort — status викликає heal на бекенді */
    }
  }

  async startPipeline() {
    const goal = this.pipelineGoal.trim();
    if (!goal || this.streaming) return;
    this.error = "";
    this.append("system", `Pipeline: ${goal}`);
    try {
      const body = {
        goal,
        task_id: this.pipelineTaskId ? Number(this.pipelineTaskId) : null,
        terminal_id: this.#activeTerminalId(),
        session_id: this.sessionId,
      };
      const res = await fetch("/api/pipeline/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      this.watchPipeline(data.pipeline_id);
    } catch (e) {
      this.error = String(e.message || e);
    }
  }

  async cancelPipeline() {
    if (!this.pipelineId) return;
    this.#setActivity("зупиняю… формую звіт", { force: true });
    this.error = "";
    try {
      if (this.streaming && this.sessionId) {
        await fetch(`/api/agents/sessions/${encodeURIComponent(this.sessionId)}/cancel`, {
          method: "POST",
        });
      }
      const res = await fetch(`/api/pipeline/${this.pipelineId}/cancel`, { method: "POST" });
      if (!res.ok) throw new Error(await res.text());
      this.pipelineState = "cancelling";
      this.append(
        "system",
        "Дослідження зупиняється — збираю наявні дані та формую детальний звіт…",
      );
      if (!this.pollTimer) {
        this.pollTimer = setInterval(() => this.#pollPipeline(), 2000);
      }
    } catch (e) {
      this.error = String(e.message || e);
    }
  }

  /** Перезапустити pipeline з тими самими goal/task. */
  async restartPipeline() {
    if (!this.pipelineGoal.trim()) return;
    await this.startPipeline();
  }

  async approvePipeline(approved) {
    if (!this.pipelineId || !this.pendingApproval) return;
    this.error = "";
    try {
      const res = await fetch(`/api/pipeline/${this.pipelineId}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved }),
      });
      if (!res.ok) throw new Error(await res.text());
      this.pendingApproval = null;
      if (!approved) {
        this.append("system", "Pipeline: дію відхилено.");
        this.#stopPolling();
        return;
      }
      this.append("system", "Pipeline: дію схвалено — продовжую…");
      if (!this.pollTimer) this.pollTimer = setInterval(() => this.#pollPipeline(), 2000);
    } catch (e) {
      this.error = String(e.message || e);
    }
  }

  phaseClass(phase) {
    const order = ["intake", "researcher", "analyst", "reviewer", "done"];
    const current = order.indexOf(this.pipelinePhase);
    const idx = order.indexOf(phase);
    if (this.pipelinePhase === phase) return "current";
    if (current > idx && idx >= 0) return "passed";
    return "";
  }
}

/** Стори чату за tabId — стан вкладки переживає перемонтаж панелей. */
const stores = new Map();

/** Чат-стор для вкладки workspace (створюється ліниво). */
export function agentChatFor(tabId) {
  const key = tabId ?? "default";
  let store = stores.get(key);
  if (!store) {
    store = new AgentChatStore(key);
    stores.set(key, store);
  }
  return store;
}

/** Викликається при закритті вкладки: закрити стрім і забути сесію вкладки. */
export function disposeAgentChat(tabId) {
  const store = stores.get(tabId);
  if (store) {
    store.dispose();
    stores.delete(tabId);
  } else {
    try {
      localStorage.removeItem(SESSION_KEY_PREFIX + tabId);
    } catch {
      /* storage unavailable */
    }
  }
}
