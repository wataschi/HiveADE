<script>
  import { ui } from "../stores/ui.svelte.js";
  import { workspace } from "../stores/workspace.svelte.js";
  import { agentChatFor, PHASES, TASK_MODES } from "../stores/agentChat.svelte.js";
  import { imageFilesFromDataTransfer } from "../images.js";
  import { splitMessage } from "../messageSegments.js";
  import Markdown from "../Markdown.svelte";
  import RunnableCode from "../RunnableCode.svelte";
  import AppPreview from "../AppPreview.svelte";
  import { serverForAssistantMessage } from "../appPreview.js";
  import { previewSession } from "../stores/previewSession.svelte.js";
  import TaskPlanChecklist from "../TaskPlanChecklist.svelte";
  import { RESEARCH_METRIC_TIPS } from "../researchMetrics.js";
  import { createMobileQuery } from "../mobileLayout.js";
  import { onMount } from "svelte";

  let { paneNode = null } = $props();

  let isMobile = $state(false);

  onMount(() => createMobileQuery((matches) => {
    isMobile = matches;
  }));

  const inputPlaceholder = $derived(
    isMobile
      ? "Повідомлення агенту…"
      : "Повідомлення агенту… (Ctrl+V — вставити скріншот)",
  );

  // Кожна вкладка workspace має власний чат-стор (окрема сесія/контекст).
  // Панель перемонтовується при зміні вкладки ({#key} в App.svelte),
  // тож activeTabId на момент створення — це вкладка цієї панелі.
  const chat = agentChatFor(workspace.activeTabId);

  let messagesEl = $state(null);
  let fileInputEl = $state(null);
  let dragOver = $state(false);

  // Автоскрол при нових повідомленнях (і одразу після монтування панелі).
  $effect(() => {
    void chat.messages;
    queueMicrotask(() => {
      if (messagesEl) messagesEl.scrollTop = messagesEl.scrollHeight;
    });
  });

  // Insert prompt text from the Prompts library.
  $effect(() => {
    if (ui.insertPromptText) {
      chat.input = chat.input ? `${chat.input}\n${ui.insertPromptText}` : ui.insertPromptText;
      ui.insertPromptText = "";
    }
  });

  // Watch a pipeline launched from a Kanban card.
  $effect(() => {
    if (ui.watchPipelineId) {
      const pid = ui.watchPipelineId;
      ui.watchPipelineId = "";
      chat.append("system", `Pipeline запущено з Kanban: ${pid}`);
      chat.watchPipeline(pid);
    }
  });

  /** Короткий підпис тулу в один рядок (як у Cursor): команда, шлях або запит. */
  function toolSummary(m) {
    const a = m.args ?? {};
    return a.cmd ?? a.path ?? a.query ?? a.glob_pattern ?? a.title ?? a.language ?? "";
  }

  /** Код/вміст з аргументів тулу (run_script.code, write_file.content) — показуємо як кодовий блок. */
  function toolCode(m) {
    const a = m.args ?? {};
    if (typeof a.code === "string" && a.code.trim()) return a.code;
    if (typeof a.content === "string" && a.content.trim()) return a.content;
    return "";
  }

  /** Решта аргументів без code/content (їх рендеримо окремо). */
  function toolRestArgs(m) {
    const { code, content, ...rest } = m.args ?? {};
    return rest;
  }

  /** Результат: sandbox {exit_code,...} або dev-сервер {url, server_id,...}. */
  function parseToolResult(raw) {
    if (!raw) return null;
    let text = String(raw);
    for (const marker of ["\n\n[learned-skill]", "\n\n[auto-web-search]", "\n\n[system:"]) {
      const idx = text.indexOf(marker);
      if (idx !== -1) text = text.slice(0, idx);
    }
    text = text.trim();
    try {
      const obj = JSON.parse(text);
      if (obj && typeof obj === "object") {
        const url = typeof obj.url === "string" ? obj.url : "";
        if (obj.app_id && /\/api\/sandbox\/artifact\//i.test(url)) {
          return { kind: "artifact", ...obj };
        }
        if ("server_id" in obj || /\/api\/sandbox\/preview\//i.test(url)) {
          return { kind: "server", ...obj };
        }
        if ("exit_code" in obj) return { kind: "sandbox", ...obj };
        if (typeof obj.error === "string" && obj.error.trim()) return { kind: "error", ...obj };
        return { kind: "json", ...obj };
      }
    } catch {
      /* not JSON — show raw */
    }
    return { kind: "raw", raw: text || raw };
  }

  /**
   * Автопідлаштування висоти textarea під вміст (до max-height з CSS).
   * Виконується як attachment і повторно — щоразу, коли змінюється chat.input
   * (зокрема при програмній вставці промпту чи очищенні після надсилання).
   */
  function autoGrow(_value) {
    return (el) => {
      const max = isMobile ? 96 : 180;
      el.style.height = "auto";
      el.style.height = `${Math.min(el.scrollHeight, max)}px`;
    };
  }

  function onKeydown(e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      chat.sendMessage();
    }
  }

  /** Ctrl+V зі скріншотом у буфері — прикріплюємо зображення. */
  function onPaste(e) {
    const files = imageFilesFromDataTransfer(e.clipboardData);
    if (files.length) {
      e.preventDefault();
      chat.addImages(files);
    }
  }

  function onDrop(e) {
    e.preventDefault();
    dragOver = false;
    const files = imageFilesFromDataTransfer(e.dataTransfer);
    if (files.length) chat.addImages(files);
  }

  function onDragOver(e) {
    if ([...(e.dataTransfer?.types ?? [])].includes("Files")) {
      e.preventDefault();
      dragOver = true;
    }
  }

  function onFilePick(e) {
    const files = [...(e.target.files ?? [])].filter((f) => f.type.startsWith("image/"));
    if (files.length) chat.addImages(files);
    e.target.value = "";
  }

  function formatDate(iso) {
    try {
      return new Date(iso).toLocaleString("uk-UA", {
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return iso ?? "";
    }
  }

  chat.init();
</script>

<div class="panel" class:mobile={isMobile}>
  <div class="panel-header slim" class:compact={isMobile}>
    <select bind:value={chat.role} disabled={chat.streaming} aria-label="Роль агента" class="role-select">
      {#each chat.roles as r (r)}
        <option value={r}>{r}</option>
      {/each}
    </select>
    {#if chat.sessionId && !isMobile}
      <span class="muted session-id" title={chat.sessionId}>сесія</span>
    {/if}
    {#if chat.streaming && !isMobile}
      <span
        class={["activity", chat.isResearchActive && "activity-research"]}
        title={chat.isResearchActive ? chat.researchProgressDisplay.detail : chat.activity}
      >
        {#if !chat.isResearchActive}
          <span class="spinner"></span>
        {/if}
        <span class={["activity-text", chat.isResearchActive && "soft-pulse"]}>
          {chat.displayActivity}
        </span>
      </span>
    {/if}
    <span class="header-spacer"></span>
    <button
      type="button"
      class="hbtn head-btn new-btn"
      title="Новий чат (поточний залишиться в архіві)"
      disabled={chat.streaming}
      onclick={() => chat.newChat()}
    ><span class="btn-icon" aria-hidden="true">＋</span><span class="btn-label">новий</span></button>
    <button
      type="button"
      class={["hbtn", "head-btn", chat.archiveOpen && "active"]}
      title="Архів чатів — розгорнути й продовжити"
      onclick={() => chat.toggleArchive()}
    ><span class="btn-icon" aria-hidden="true">🗂</span><span class="btn-label">архів</span></button>
    <button
      type="button"
      class="hbtn head-btn clear-btn"
      title="Очистити контекст чату"
      disabled={chat.streaming}
      onclick={() => chat.clearContext()}
    ><span class="btn-icon" aria-hidden="true">🗑</span><span class="btn-label">очистити</span></button>
  </div>

  <details class="pipeline-details">
    <summary class="pipeline-summary">
      <span>Pipeline</span>
      {#if chat.pipelineGoal.trim()}
        <span class="pipeline-goal-preview">{chat.pipelineGoal}</span>
      {/if}
    </summary>
    <div class="pipeline-bar">
    <input
      type="text"
      bind:value={chat.pipelineGoal}
      placeholder="Pipeline goal…"
    />
    <input
      type="number"
      bind:value={chat.pipelineTaskId}
      placeholder="#task"
      class="task-id"
    />
    <button type="button" class="primary small pipeline-run" disabled={!chat.pipelineGoal.trim()} onclick={() => chat.startPipeline()}>
      Run pipeline
    </button>
  </div>
  </details>

  {#if chat.pipelineId && chat.pipelineState && !["done", "failed", "cancelled"].includes(chat.pipelineState)}
    <div class="phase-track">
      {#if chat.pipelineMode === "research"}
        <span class="phase current soft-pulse" title={RESEARCH_METRIC_TIPS.phase}>
          {chat.researchProgressDisplay.headline}
        </span>
        <span class="muted state">
          {#if chat.pipelineScore > 0}
            <span class="metric-chip" title={RESEARCH_METRIC_TIPS.score}>
              ΔI {chat.pipelineScore.toFixed(2)}
            </span>
          {/if}
        </span>
      {:else}
        <span class="phase current">{chat.pipelineState}</span>
        <span class="phase-chain" aria-hidden="true">
          {#each PHASES as phase (phase)}
            <span class="phase {chat.phaseClass(phase)}">{phase}</span>
            {#if phase !== "reviewer"}<span class="arrow">→</span>{/if}
          {/each}
        </span>
      {/if}
      <button
        type="button"
        class="hbtn stop-btn"
        title={chat.isPipelineFinalizing
          ? "Закрити застряглий pipeline"
          : "Зупинити дослідження і сформувати фінальний звіт"}
        onclick={() =>
          chat.isPipelineFinalizing ? chat.dismissPipeline() : chat.cancelPipeline()}
      >⏹ стоп</button>
    </div>
  {/if}

  <!-- HITL тимчасово вимкнено
  {#if chat.pendingApproval}
    <div class="hitl">
      <span class="warning">Потрібне схвалення</span>
      <p class="muted">{chat.pendingApproval.summary ?? chat.pendingApproval.action_type ?? ""}</p>
      <div class="hitl-actions">
        <button type="button" class="primary" onclick={() => (chat.pipelineId ? chat.approvePipeline(true) : chat.approveAction(true))}>
          Схвалити
        </button>
        <button type="button" class="danger" onclick={() => (chat.pipelineId ? chat.approvePipeline(false) : chat.approveAction(false))}>
          Відхилити
        </button>
      </div>
    </div>
  {/if}
  -->

  {#if chat.archiveOpen}
    <div class="archive scroll-y">
      <div class="archive-head">
        <button
          type="button"
          class="hbtn head-btn back-btn"
          title="Повернутись до поточного чату"
          onclick={() => chat.closeArchive()}
        >← до чату</button>
        <span>Архів чатів</span>
        <button
          type="button"
          class="hbtn head-btn"
          title="Оновити список"
          onclick={() => chat.refreshArchive()}
        >↻</button>
      </div>
      {#if chat.isPipelineRunning}
        <div class="archive-banner">
          <span>
            Дослідження: {chat.pipelinePhase}
            {#if chat.pipelineIteration > 0} · ітерація {chat.pipelineIteration}{/if}
          </span>
          {#if chat.pipelineSessionId && chat.sessionId !== chat.pipelineSessionId}
            <button
              type="button"
              class="hbtn primary small"
              onclick={() => chat.resumePipelineSession()}
            >Повернутись</button>
          {:else}
            <button
              type="button"
              class="hbtn primary small"
              onclick={() => chat.closeArchive()}
            >← до чату</button>
          {/if}
        </div>
      {/if}
      {#if chat.archiveLoading}
        <p class="muted pad">завантаження…</p>
      {:else if !chat.archiveSessions.length}
        <p class="muted pad">Архів порожній — почніть діалог, і він з'явиться тут.</p>
      {:else}
        {#each chat.archiveSessions as s (s.session_id)}
          <div class={["arch-item", s.session_id === chat.sessionId && "current"]}>
            <button
              type="button"
              class="arch-main"
              title="Розгорнути й продовжити цей чат у поточній вкладці"
              disabled={chat.streaming}
              onclick={() => chat.resumeSession(s.session_id)}
            >
              <span class="arch-title">{s.title || "(без назви)"}</span>
              <span class="arch-meta">
                {s.role} · {s.message_count} повід. · {formatDate(s.updated_at)}
                {#if s.session_id === chat.sessionId} · поточний{/if}
                {#if chat.isPipelineOnSession(s.session_id)} · дослідження{/if}
              </span>
            </button>
            <button
              type="button"
              class="hbtn arch-del"
              title="Видалити чат з архіву"
              onclick={() => chat.deleteSession(s.session_id)}
            >✕</button>
          </div>
        {/each}
      {/if}
    </div>
  {:else}
  {#if chat.taskPlan?.items?.length}
    <TaskPlanChecklist
      plan={chat.taskPlan}
      expanded={chat.taskPlanExpanded}
      onToggle={() => chat.toggleTaskPlanExpanded()}
    />
  {/if}
  {#if chat.isResearchActive && chat.researchGoalText}
    <div class="research-context">
      <span class="rc-label">Запит дослідження</span>
      <p class="rc-goal">{chat.researchGoalText}</p>
    </div>
  {/if}
  <div class="messages scroll-y" bind:this={messagesEl}>
    {#each chat.messages as m, idx (m.id)}
      {#if m.role === "tool"}
        <div class="msg tool-msg" data-role="tool">
          <div class="tool-head-row">
            <button type="button" class="tool-head" onclick={() => chat.toggleTool(m.id)}>
              <span class="tool-status" class:done={m.done && !m.failed} class:failed={m.failed}>
                {m.done ? (m.failed ? "✗" : "✓") : "⏳"}
              </span>
              <span class="tool-name">{m.tool}</span>
              <span class="tool-summary">{toolSummary(m)}</span>
              <span class="chevron">{m.expanded ? "▾" : "▸"}</span>
            </button>
          </div>
          {#if m.expanded}
            {@const r = parseToolResult(m.result)}
            <div class="tool-body">
              {#if toolCode(m)}
                <div class="tool-section">
                  <span class="tool-label">код</span>
                  <pre class="tool-code">{toolCode(m)}</pre>
                </div>
              {/if}
              {#if Object.keys(toolRestArgs(m)).length}
                <div class="tool-section">
                  <span class="tool-label">аргументи</span>
                  <pre>{JSON.stringify(toolRestArgs(m), null, 2)}</pre>
                </div>
              {/if}
              {#if r === null}
                <p class="muted tool-pending">виконується…</p>
              {:else if r.kind === "server"}
                <div class="tool-section">
                  <span class="tool-label">сервер</span>
                  {#if r.url}
                    <p class="server-url">
                      <a href={r.url} target="_blank" rel="noopener noreferrer">{r.url}</a>
                      {#if r.running !== false}
                        <span class="server-live"> · працює</span>
                      {:else}
                        <span class="tool-stderr"> · зупинено</span>
                      {/if}
                    </p>
                  {/if}
                  <pre>{JSON.stringify(
                    {
                      server_id: r.server_id,
                      port: r.port,
                      cwd: r.cwd,
                      command: r.command,
                      pid: r.pid,
                      uptime_s: r.uptime_s,
                    },
                    null,
                    2,
                  )}</pre>
                </div>
              {:else if r.kind === "artifact"}
                <div class="tool-section">
                  <span class="tool-label">HTML-додаток</span>
                  {#if previewSession.isArtifactRetired(r.app_id)}
                    <p class="muted tool-pending">зупинено</p>
                  {:else if r.url}
                    <p class="server-url">
                      <a href={r.url} target="_blank" rel="noopener noreferrer">{r.url}</a>
                      {#if r.replaced}<span class="server-live"> · оновлено</span>{/if}
                    </p>
                  {/if}
                  <pre>{JSON.stringify({ app_id: r.app_id, title: r.title }, null, 2)}</pre>
                </div>
              {:else if r.kind === "error"}
                <div class="tool-section">
                  <span class="tool-label tool-stderr">помилка</span>
                  <pre class="tool-stderr">{r.error}{#if r.logs}

{r.logs}{/if}</pre>
                </div>
              {:else if r.kind === "sandbox"}
                <div class="tool-section">
                  <span class="tool-label">
                    exit {r.exit_code}
                    {#if Array.isArray(r.command)} · {r.command.join(" ")}{/if}
                  </span>
                  {#if r.stdout}<pre>{r.stdout}</pre>{/if}
                  {#if r.stderr}<pre class="tool-stderr">{r.stderr}</pre>{/if}
                  {#if !r.stdout && !r.stderr}<p class="muted tool-pending">(без виводу)</p>{/if}
                </div>
              {:else}
                <div class="tool-section">
                  <span class="tool-label">результат</span>
                  <pre>{r.raw ?? JSON.stringify(r, null, 2)}</pre>
                </div>
              {/if}
            </div>
          {/if}
        </div>
      {:else}
        {@const serverCtl = m.role === "assistant" ? serverForAssistantMessage(chat.messages, idx) : null}
        <div
          class="msg"
          class:generating={chat.isAssistantGenerating(m, idx)}
          data-role={m.role}
        >
          <div class="msg-head">
            <span class="role">
              {m.role}
              {#if chat.isAssistantGenerating(m, idx)}
                <span class="gen-dots" aria-label="генерує відповідь"><span></span><span></span><span></span></span>
              {/if}
            </span>
            {#if serverCtl}
              <AppPreview
                url={serverCtl.url}
                serverId={serverCtl.serverId}
                title={serverCtl.title}
                startArgs={serverCtl.startArgs}
                stopped={serverCtl.stopped}
              />
            {/if}
          </div>
          {#if m.thinking}
            <details class="thinking-block">
              <summary>міркування…</summary>
              <pre>{m.thinking}</pre>
            </details>
          {/if}
          {#if m.images?.length}
            <div class="msg-images">
              {#each m.images as src, i (src + i)}
                <a href={src} target="_blank" rel="noopener noreferrer">
                  <img class="msg-image" {src} alt="вкладене зображення {i + 1}" />
                </a>
              {/each}
            </div>
          {/if}
          {#if m.role === "assistant"}
            <!-- Runnable-кодові блоки (python/js/bash) рендеримо окремо:
                 кнопка ▶ виконує скрипт у sandbox, вивід — одразу під блоком. -->
            {#each splitMessage(m.text) as seg, i (m.id + "-" + i)}
              {#if seg.type === "code"}
                <RunnableCode lang={seg.lang} code={seg.code} />
              {:else if seg.text.trim()}
                <Markdown text={seg.text} />
              {/if}
            {/each}
          {:else if m.text}
            <pre>{m.text}</pre>
          {/if}
        </div>
      {/if}
    {/each}
    {#if chat.showGeneratingPlaceholder}
      {#if chat.isResearchActive}
        {@const p = chat.researchProgressDisplay}
        <div class="msg research-status" data-role="assistant">
          <span class="role">
            дослідження
            <span class="gen-dots soft" aria-label="виконується"><span></span><span></span><span></span></span>
          </span>
          <p class="gen-hint research-headline soft-pulse" title={RESEARCH_METRIC_TIPS.activity}>
            {p.headline}
          </p>
          <p class="muted gen-hint research-metrics" title={RESEARCH_METRIC_TIPS.agentStep}>
            {p.detail}
          </p>
          {#if p.showDagProgress && chat.qualityMetrics?.facts_collected > 0 && chat.qualityMetrics?.entropy != null}
            <p class="muted gen-hint research-metrics">
              <span class="metric-chip" title={RESEARCH_METRIC_TIPS.entropy}>
                H={chat.qualityMetrics.entropy.toFixed(2)}
              </span>
              {#if chat.qualityMetrics.facts_verified > 0}
                <span class="metric-chip" title={RESEARCH_METRIC_TIPS.factsVerified}>
                  · {chat.qualityMetrics.facts_verified} вериф. фактів
                </span>
              {/if}
              {#if chat.qualityMetrics.claims_rejected > 0}
                <span class="metric-chip">· відхилено {chat.qualityMetrics.claims_rejected}</span>
              {/if}
            </p>
          {/if}
        </div>
      {:else}
      <div class="msg generating" data-role="assistant">
        <span class="role">
          assistant
          <span class="gen-dots" aria-label="генерує відповідь"><span></span><span></span><span></span></span>
        </span>
        <p class="gen-hint muted">{chat.activity || "думає…"}</p>
        {#if chat.resolvedTaskMode}
          <p class="muted gen-hint">режим: {chat.resolvedTaskMode}</p>
        {/if}
        {#if chat.qualityMetrics?.confidence != null}
          <p class="muted gen-hint">
            впевненість: {Math.round((chat.qualityMetrics.confidence ?? 0) * 100)}%
          </p>
        {/if}
        {#if chat.streamingThinking}
          <details class="thinking-block open">
            <summary>міркування…</summary>
            <pre>{chat.streamingThinking}</pre>
          </details>
        {/if}
      </div>
      {/if}
    {/if}
    {#if !chat.messages.length && !chat.showGeneratingPlaceholder}
      <p class="muted pad">Scout · Researcher → Analyst → Reviewer · Pipeline · Sessions</p>
    {/if}
  </div>
  {/if}

  {#if chat.attachments.length}
    <div class="attachments">
      {#each chat.attachments as a (a.id)}
        <div class="attachment">
          <img src={a.dataUrl} alt={a.name} title={a.name} />
          <button
            type="button"
            class="attachment-del"
            title="Прибрати зображення"
            onclick={() => chat.removeAttachment(a.id)}
          >✕</button>
        </div>
      {/each}
    </div>
  {/if}

  <div
    class={["composer", dragOver && "drag-over"]}
    role="group"
    aria-label="Поле вводу повідомлення"
    ondrop={onDrop}
    ondragover={onDragOver}
    ondragleave={() => (dragOver = false)}
  >
    <textarea
      bind:value={chat.input}
      placeholder={inputPlaceholder}
      rows="1"
      disabled={chat.streaming}
      onkeydown={onKeydown}
      onpaste={onPaste}
      {@attach autoGrow(chat.input)}
    ></textarea>
    <div class="composer-toolbar">
      <input
        bind:this={fileInputEl}
        type="file"
        accept="image/*"
        multiple
        class="file-input"
        onchange={onFilePick}
      />
      <button
        type="button"
        class="hbtn attach-btn"
        title="Прикріпити зображення"
        disabled={chat.streaming}
        onclick={() => fileInputEl?.click()}
      >📎</button>
      <select
        class="task-mode-select"
        bind:value={chat.taskMode}
        disabled={chat.streaming}
        title="Режим агента"
        aria-label="Режим агента"
      >
        {#each TASK_MODES as mode (mode.id)}
          <option value={mode.id}>{mode.label}</option>
        {/each}
      </select>
      <span class="composer-spacer"></span>
      {#if !chat.streaming && chat.lastUserMessage}
        <button
          type="button"
          class="hbtn retry-btn"
          title="Перезапустити останній запит"
          onclick={() => chat.retryLast()}
        >↻</button>
      {/if}
      {#if chat.streaming}
        <button
          type="button"
          class="danger send-btn"
          title="Зупинити генерацію моделлю"
          onclick={() => chat.cancelChat()}
        >
          ⏹ Стоп
        </button>
      {:else}
        <button
          type="button"
          class="primary send-btn"
          disabled={!chat.input.trim() && !chat.attachments.length}
          onclick={() => chat.sendMessage()}
        >
          Надіслати
        </button>
      {/if}
    </div>
  </div>

  {#if chat.error}
    <p class="error-text pad">{chat.error}</p>
  {/if}
</div>

<style>
  .panel {
    height: 100%;
    display: flex;
    flex-direction: column;
  }
  .panel-header.slim {
    padding: 4px 8px;
    gap: 6px;
    justify-content: flex-start;
    flex-wrap: nowrap;
    align-items: center;
    min-height: 0;
  }
  .header-spacer {
    flex: 1;
    min-width: 0;
  }
  .role-select,
  select {
    font-size: 0.7rem;
    padding: 4px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
  }
  .session-id {
    font-size: 0.65rem;
  }
  .head-btn {
    font-size: 0.68rem;
    padding: 2px 8px;
    border-radius: 4px;
    color: var(--text-muted);
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .btn-icon {
    line-height: 1;
  }
  .head-btn:hover:not(:disabled) {
    color: var(--accent);
  }
  .head-btn.active {
    color: var(--accent);
    background: var(--bg-deep);
  }
  .new-btn {
    margin-left: 0;
  }
  .clear-btn:hover:not(:disabled) {
    color: var(--danger);
  }
  .archive {
    flex: 1;
    min-height: 0;
    padding: 8px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .archive-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: 0.7rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--text-muted);
    padding: 2px 2px 4px;
  }
  .back-btn {
    text-transform: none;
    letter-spacing: 0;
    font-weight: 600;
    font-size: 0.75rem;
    color: var(--accent);
  }
  .archive-banner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 8px 10px;
    border-radius: 8px;
    border: 1px solid var(--accent-dim);
    background: color-mix(in srgb, var(--accent) 8%, transparent);
    font-size: 0.78rem;
  }
  .arch-item {
    flex: 0 0 auto;
    display: flex;
    align-items: stretch;
    gap: 4px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--bg-deep);
    overflow: hidden;
  }
  .arch-item.current {
    border-color: var(--accent-dim);
  }
  .arch-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 8px 10px;
    border: none;
    background: transparent;
    color: var(--text);
    text-align: left;
    cursor: pointer;
  }
  .arch-main:hover:not(:disabled) {
    background: var(--bg-elevated);
  }
  .arch-title {
    font-size: 0.82rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .arch-meta {
    font-size: 0.65rem;
    color: var(--text-muted);
  }
  .arch-del {
    flex: 0 0 auto;
    align-self: center;
    margin-right: 6px;
    padding: 4px 6px;
    border-radius: 4px;
    color: var(--text-muted);
  }
  .arch-del:hover {
    color: var(--danger);
  }
  .activity {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    max-width: 50%;
    font-size: 0.7rem;
    font-family: var(--font-mono);
    color: var(--accent);
  }
  .activity-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .spinner {
    flex: 0 0 auto;
    width: 10px;
    height: 10px;
    border-radius: 50%;
    border: 2px solid var(--accent-dim);
    border-top-color: var(--accent);
    animation: spin 0.8s linear infinite;
  }
  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
  .stop-btn {
    margin-left: 8px;
    font-size: 0.66rem;
    padding: 1px 8px;
    border-radius: 4px;
    color: var(--danger, #f87171);
  }
  .retry-btn {
    font-size: 1rem;
    border-radius: 6px;
    color: var(--text-muted);
  }
  .retry-btn:hover {
    color: var(--accent);
  }
  .pipeline-details {
    border-bottom: 1px solid var(--border);
    background: var(--bg-elevated);
  }
  .pipeline-details > summary.pipeline-summary {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 4px 8px;
    font-size: 0.68rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--text-muted);
    cursor: pointer;
    user-select: none;
    list-style: none;
  }
  .pipeline-details > summary.pipeline-summary::-webkit-details-marker {
    display: none;
  }
  .pipeline-details > summary.pipeline-summary::before {
    content: "▸";
    color: var(--accent);
    transition: transform 0.15s;
  }
  .pipeline-details[open] > summary.pipeline-summary::before {
    transform: rotate(90deg);
  }
  .pipeline-goal-preview {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 400;
    text-transform: none;
    letter-spacing: 0;
    color: var(--text);
  }
  .pipeline-bar {
    display: flex;
    gap: 6px;
    padding: 6px 8px;
    align-items: center;
  }
  .pipeline-bar input {
    flex: 1;
    min-width: 0;
    font-size: 0.75rem;
    padding: 4px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
  }
  .pipeline-bar .task-id {
    flex: 0 0 56px;
  }
  .small {
    font-size: 0.7rem;
    padding: 4px 8px;
  }
  .phase-track {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 5px 10px;
    font-size: 0.68rem;
    border-bottom: 1px solid var(--border);
    background: var(--bg-deep);
  }
  .phase {
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--text-muted);
    padding: 1px 7px;
    border-radius: 999px;
    border: 1px solid var(--border);
  }
  .phase.current {
    color: var(--accent);
    border-color: var(--accent-dim);
  }
  .phase.current.soft-pulse {
    animation: soft-pulse 3.2s ease-in-out infinite;
  }
  .phase.passed {
    color: var(--accent-dim);
  }
  @keyframes soft-pulse {
    50% {
      opacity: 0.72;
    }
  }
  @keyframes pulse {
    50% {
      opacity: 0.5;
    }
  }
  .arrow {
    color: var(--text-muted);
  }
  .phase-chain {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .state {
    margin-left: auto;
    font-size: 0.62rem;
    flex-shrink: 0;
  }
  .hitl {
    padding: 8px 12px;
    background: color-mix(in srgb, var(--warning) 12%, var(--bg-panel));
    border-bottom: 1px solid var(--warning);
  }
  .warning {
    color: var(--warning);
    font-size: 0.75rem;
    font-weight: 700;
    text-transform: uppercase;
  }
  .hitl-actions {
    display: flex;
    gap: 8px;
    margin-top: 8px;
  }
  .research-context {
    flex-shrink: 0;
    margin: 0 8px;
    padding: 8px 10px;
    border-radius: 8px;
    border: 1px solid var(--accent-dim);
    background: color-mix(in srgb, var(--accent) 6%, var(--bg-deep));
  }
  .rc-label {
    display: block;
    font-size: 0.62rem;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
    margin-bottom: 4px;
  }
  .rc-goal {
    margin: 0;
    font-size: 0.82rem;
    line-height: 1.45;
    white-space: pre-wrap;
    word-break: break-word;
    max-height: 4.5em;
    overflow: hidden;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    -webkit-box-orient: vertical;
  }
  .metric-chip {
    cursor: help;
    border-bottom: 1px dotted color-mix(in srgb, var(--text-muted) 45%, transparent);
  }
  .messages {
    flex: 1;
    min-height: 0;
    padding: 8px 8px 16px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .msg {
    flex: 0 0 auto; /* не стискати повідомлення, коли контенту багато */
    border-radius: 8px;
    padding: 8px 10px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
  }
  .msg[data-role="assistant"] {
    border-color: var(--accent-dim);
    background: var(--bg-elevated);
  }
  .msg.generating {
    border-color: var(--accent);
    box-shadow: 0 0 0 1px color-mix(in srgb, var(--accent) 25%, transparent);
  }
  .msg.generating[data-role="assistant"] {
    animation: gen-border 2.8s ease-in-out infinite;
  }
  .msg.research-status {
    border-color: var(--accent-dim);
    background: color-mix(in srgb, var(--accent) 5%, var(--bg-elevated));
    transition: border-color 0.4s ease;
  }
  .activity-research {
    max-width: 40%;
  }
  .activity-research .activity-text.soft-pulse {
    animation: soft-pulse 3.2s ease-in-out infinite;
  }
  .research-headline {
    font-weight: 500;
    color: var(--text);
    margin: 4px 0 2px;
  }
  .research-headline.soft-pulse {
    animation: soft-pulse 3.2s ease-in-out infinite;
  }
  @keyframes gen-border {
    50% {
      border-color: color-mix(in srgb, var(--accent) 40%, var(--accent-dim));
      box-shadow: 0 0 8px color-mix(in srgb, var(--accent) 10%, transparent);
    }
  }
  .gen-dots {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    margin-left: 8px;
    vertical-align: middle;
  }
  .gen-dots span {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: var(--accent);
    animation: gen-bounce 1.8s ease-in-out infinite;
  }
  .gen-dots.soft span {
    animation: gen-bounce-soft 2.4s ease-in-out infinite;
  }
  .gen-dots span:nth-child(2) {
    animation-delay: 0.15s;
  }
  .gen-dots span:nth-child(3) {
    animation-delay: 0.3s;
  }
  @keyframes gen-bounce {
    0%,
    80%,
    100% {
      opacity: 0.45;
      transform: translateY(0);
    }
    40% {
      opacity: 0.95;
      transform: translateY(-2px);
    }
  }
  @keyframes gen-bounce-soft {
    0%,
    85%,
    100% {
      opacity: 0.5;
      transform: translateY(0);
    }
    42% {
      opacity: 0.85;
      transform: translateY(-1px);
    }
  }
  .gen-hint {
    margin: 6px 0 0;
    font-size: 0.75rem;
    font-family: var(--font-mono);
  }
  .msg[data-role="system"] {
    opacity: 0.85;
    font-size: 0.85rem;
  }
  .role {
    display: block;
    font-size: 0.65rem;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
  }
  .msg-head {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 4px;
    min-width: 0;
  }
  .msg-head .role {
    margin-bottom: 0;
  }
  .thinking-block {
    margin: 6px 0 10px;
    font-size: 0.72rem;
    color: var(--text-muted);
  }
  .thinking-block summary {
    cursor: pointer;
    user-select: none;
    color: var(--accent-dim);
  }
  .thinking-block pre {
    margin: 6px 0 0;
    padding: 8px 10px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    white-space: pre-wrap;
    max-height: 180px;
    overflow: auto;
  }
  .thinking-block.open {
    margin-top: 8px;
  }
  pre {
    margin: 0;
    white-space: pre-wrap;
    font-family: var(--font-mono);
    font-size: 0.85rem;
  }
  .tool-msg {
    padding: 0;
    overflow: hidden;
  }
  .tool-head-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding-right: 8px;
  }
  .tool-head-row .tool-head {
    flex: 1;
    min-width: 0;
  }
  .orphan-preview {
    border: 1px dashed var(--border);
    background: var(--bg-elevated);
  }
  .orphan-hint {
    margin: 0 10px 10px;
    font-size: 0.82rem;
  }
  .bundle-hint {
    border-style: dashed;
  }
  .bundle-hint-text {
    margin: 0;
    font-size: 0.82rem;
    line-height: 1.45;
  }
  .linkish {
    border: none;
    background: none;
    padding: 0;
    color: var(--accent);
    font: inherit;
    cursor: pointer;
    text-decoration: underline;
  }
  .primary-bundle {
    font-weight: 600;
    text-decoration: none;
    padding: 2px 8px;
    border-radius: 4px;
    border: 1px solid var(--accent-dim);
    background: color-mix(in srgb, var(--accent) 10%, transparent);
  }
  .primary-bundle:hover:not(:disabled) {
    background: color-mix(in srgb, var(--accent) 18%, transparent);
  }
  .primary-bundle:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .tool-head {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 8px 10px;
    border: none;
    background: transparent;
    color: var(--text-muted);
    font-family: var(--font-mono);
    font-size: 0.76rem;
    line-height: 1.45;
    cursor: pointer;
    text-align: left;
  }
  .tool-head:hover {
    background: var(--bg-elevated);
  }
  .tool-status.done {
    color: var(--accent);
  }
  .tool-status.failed {
    color: var(--danger);
  }
  .tool-name {
    color: var(--text);
    font-weight: 600;
    white-space: nowrap;
  }
  .tool-summary {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--text-muted);
  }
  .chevron {
    flex: 0 0 auto;
  }
  .tool-body {
    border-top: 1px solid var(--border);
    padding: 6px 10px 8px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .tool-section pre {
    font-size: 0.72rem;
    max-height: 280px;
    overflow: auto;
    background: var(--bg-elevated);
    border-radius: 4px;
    padding: 6px 8px;
    margin-top: 4px;
  }
  .tool-label {
    font-size: 0.62rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--text-muted);
  }
  .tool-stderr {
    color: var(--danger, #f87171);
  }
  .server-url {
    margin: 4px 0 6px;
    font-size: 0.82rem;
  }
  .server-url a {
    color: var(--accent, #4ade80);
  }
  .server-live {
    color: var(--accent, #4ade80);
  }
  .tool-code {
    white-space: pre;
    border: 1px solid var(--border);
  }
  .tool-pending {
    margin: 0;
    font-size: 0.72rem;
  }
  .msg-images {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 6px;
  }
  .msg-image {
    max-width: 220px;
    max-height: 160px;
    border-radius: 6px;
    border: 1px solid var(--border);
    display: block;
  }
  .attachments {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    padding: 8px 8px 0;
    background: var(--bg-elevated);
    border-top: 1px solid var(--border);
  }
  .attachment {
    position: relative;
  }
  .attachment img {
    width: 56px;
    height: 56px;
    object-fit: cover;
    border-radius: 6px;
    border: 1px solid var(--border);
    display: block;
  }
  .attachment-del {
    position: absolute;
    top: -6px;
    right: -6px;
    width: 18px;
    height: 18px;
    border-radius: 50%;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text-muted);
    font-size: 0.6rem;
    line-height: 1;
    cursor: pointer;
    padding: 0;
  }
  .attachment-del:hover {
    color: var(--danger, #f87171);
  }
  .file-input {
    display: none;
  }
  .attach-btn {
    font-size: 0.9rem;
    border-radius: 6px;
    color: var(--text-muted);
  }
  .attach-btn:hover:not(:disabled) {
    color: var(--accent);
  }
  .task-mode-select {
    flex: 0 0 auto;
    height: 38px;
    padding: 0 8px;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: 0.78rem;
    background: var(--bg-deep);
    color: var(--text);
    max-width: 8rem;
  }
  .composer {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 8px;
    padding-bottom: max(8px, env(safe-area-inset-bottom, 0px));
    border-top: 1px solid var(--border);
    background: var(--bg-elevated);
    flex-shrink: 0;
  }
  .composer-toolbar {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .composer-spacer {
    flex: 1;
    min-width: 0;
  }
  .composer button {
    flex: 0 0 auto;
    height: 40px;
    min-height: 40px;
    padding: 0 12px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .send-btn {
    min-width: 96px;
    font-weight: 600;
  }
  .composer.drag-over {
    outline: 2px dashed var(--accent);
    outline-offset: -4px;
  }
  .attachments + .composer {
    border-top: none;
  }
  .composer textarea {
    width: 100%;
    min-width: 0;
    resize: none;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--bg-deep);
    color: var(--text);
    padding: 10px 12px;
    font-family: inherit;
    line-height: 1.45;
    min-height: 44px;
    max-height: 180px;
    overflow-y: auto;
    box-sizing: border-box;
  }
  .pad {
    padding: 8px;
    margin: 0;
  }

  /* ── Mobile: один рядок — role + spacer + іконки ── */
  .panel-header.slim.compact {
    padding: 3px 6px;
    gap: 2px;
    min-height: 32px;
  }
  .panel-header.slim.compact .role-select {
    flex: 0 1 auto;
    max-width: 38%;
    min-width: 0;
    height: 28px;
    min-height: 28px;
    padding: 0 6px;
    font-size: 0.7rem;
  }
  .panel-header.slim.compact .head-btn {
    flex: none;
    width: 28px;
    height: 28px;
    min-height: 28px;
    padding: 0;
    justify-content: center;
    border-radius: 6px;
  }
  .panel-header.slim.compact .btn-label {
    display: none;
  }
  .panel-header.slim.compact .btn-icon {
    font-size: 0.82rem;
  }

  @media (max-width: 768px) {
    .pipeline-details > summary.pipeline-summary {
      padding: 6px 10px;
      font-size: 0.68rem;
    }
    .pipeline-bar {
      flex-direction: column;
      align-items: stretch;
      gap: 8px;
      padding: 0 10px 10px;
    }
    .pipeline-bar input {
      min-height: 44px;
      font-size: 16px;
      border-radius: 10px;
      padding: 10px 12px;
    }
    .pipeline-bar .task-id {
      flex: none;
      width: 100%;
    }
    .pipeline-run {
      width: 100%;
      min-height: 44px;
      border-radius: 10px;
    }

    .phase-track {
      flex-wrap: wrap;
      gap: 8px;
      padding: 8px 10px;
    }
    .phase-chain {
      display: none;
    }
    .stop-btn {
      margin-left: 0;
      min-height: 36px;
      padding: 6px 12px;
      border-radius: 999px;
    }

    .messages {
      padding: 8px 10px 12px;
      gap: 10px;
    }
    .msg {
      padding: 10px 12px;
      border-radius: 12px;
    }
    .msg-image {
      max-width: 100%;
      max-height: 220px;
    }
    .tool-head {
      min-height: 44px;
      padding: 10px 12px;
    }

    .panel.mobile .composer {
      padding: 6px 8px;
      padding-bottom: max(6px, env(safe-area-inset-bottom, 0px));
      gap: 6px;
      border-top: 1px solid var(--border);
      box-shadow: 0 -2px 12px rgba(0, 0, 0, 0.18);
    }
    .panel.mobile .composer textarea {
      font-size: 16px;
      border-radius: 8px;
      padding: 6px 10px;
      line-height: 1.35;
      min-height: 34px;
      max-height: 96px;
    }
    .panel.mobile .composer-toolbar {
      gap: 6px;
    }
    .panel.mobile .composer button {
      height: 34px;
      min-height: 34px;
    }
    .panel.mobile .task-mode-select {
      flex: 1;
      min-width: 0;
      max-width: none;
      height: 34px;
      min-height: 34px;
      border-radius: 8px;
      font-size: 0.72rem;
      padding: 0 6px;
    }
    .panel.mobile .attach-btn {
      width: 34px;
      padding: 0;
      font-size: 0.95rem;
      border-radius: 8px;
    }
    .panel.mobile .send-btn {
      min-width: 88px;
      padding: 0 10px;
      font-size: 0.78rem;
      border-radius: 8px;
    }
  }
</style>
