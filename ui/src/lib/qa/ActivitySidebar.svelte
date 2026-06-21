<script>
  import { onMount } from "svelte";
  import { qaActivity, loadActivity, loadRunHistory } from "../stores/qaActivity.svelte.js";
  import {
    formatQaEventSummary,
    isExpandableQaEvent,
    qaEventDetailPayload,
  } from "./eventFormat.js";

  let {
    projectId = null,
    onSelectRunItem = () => {},
    historyFilter = "all",
  } = $props();

  let statusFilter = $state("all");
  let expandedKeys = $state(new Set());

  function statusClass(status) {
    if (status === "passed") return "ok";
    if (status === "failed") return "fail";
    if (status === "running") return "run";
    if (status === "blocked") return "blocked";
    return "skip";
  }

  function relTime(iso) {
    if (!iso) return "";
    const diff = Date.now() - new Date(iso).getTime();
    const m = Math.floor(diff / 60000);
    if (m < 1) return "щойно";
    if (m < 60) return `${m} хв тому`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h} год тому`;
    return new Date(iso).toLocaleDateString("uk-UA");
  }

  function formatDuration(ms) {
    if (!ms) return "";
    if (ms < 1000) return `${ms}ms`;
    return `${(ms / 1000).toFixed(1)}s`;
  }

  function eventLabel(ev) {
    return ev.summary || formatQaEventSummary(ev);
  }

  function formatTime(iso) {
    if (!iso) return "";
    return new Date(iso).toLocaleTimeString("uk-UA", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function eventKey(ev) {
    return `${ev.timestamp}-${ev.type}-${ev.tool || ev.action || ""}-${ev.summary || ""}`;
  }

  function toggleExpanded(key) {
    const next = new Set(expandedKeys);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    expandedKeys = next;
  }

  function detailJson(ev) {
    const payload = qaEventDetailPayload(ev);
    return payload ? JSON.stringify(payload, null, 2) : "";
  }

  $effect(() => {
    loadActivity(projectId);
    loadRunHistory(projectId, statusFilter === "all" ? null : statusFilter);
  });

  onMount(() => {
    const q = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
    const es = new EventSource(`/api/qa/events/stream${q}`);
    es.onopen = () => qaActivity.setSseConnected(true);
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.type === "init") {
          qaActivity.setEvents(data.events ?? []);
          return;
        }
        qaActivity.prependEvent({
          type: data.type,
          timestamp: data.timestamp || new Date().toISOString(),
          summary: formatQaEventSummary(data),
          ref_type: data.run_item_id ? "run_item" : data.ref_type,
          ref_id: data.run_item_id || data.ref_id,
          ...data,
        });
        if (data.type === "case_result") {
          qaActivity.upsertHistoryItem({
            run_item_id: data.run_item_id,
            run_id: data.run_id,
            case_id: data.case_id,
            case_title: data.case_title,
            status: data.status,
            environment: data.environment,
            duration_ms: data.duration_ms,
            llm_verdict: data.llm_verdict,
            llm_confidence: data.llm_confidence,
            finished_at: new Date().toISOString(),
          });
        }
        if (data.type === "run_finished") {
          loadRunHistory(projectId, statusFilter === "all" ? null : statusFilter);
        }
      } catch {
        /* ignore */
      }
    };
    es.onerror = () => qaActivity.setSseConnected(false);
    return () => es.close();
  });
</script>

<aside class="sidebar">
  <section class="block">
    <header class="block-head">
      <h3>Остання активність</h3>
      <span class="dot" class:live={qaActivity.sseConnected} title="SSE"></span>
    </header>
    <ul class="feed">
      {#each qaActivity.events as ev (eventKey(ev))}
        {@const key = eventKey(ev)}
        {@const expandable = isExpandableQaEvent(ev)}
        {@const open = expandedKeys.has(key)}
        <li
          class="feed-item"
          class:live-action={["exploration_action", "element_found", "exploration_tool", "page_loaded"].includes(ev.type)}
          class:expandable
        >
          <span class="time">{formatTime(ev.timestamp)}</span>
          <div class="feed-body">
            {#if expandable}
              <button
                type="button"
                class="feed-toggle"
                class:open
                aria-expanded={open}
                onclick={() => toggleExpanded(key)}
              >
                <span class="chev" aria-hidden="true">{open ? "▾" : "▸"}</span>
                <span class="txt">{eventLabel(ev)}</span>
              </button>
              {#if open}
                <pre class="feed-json">{detailJson(ev)}</pre>
              {/if}
            {:else}
              <span class="txt">{eventLabel(ev)}</span>
            {/if}
          </div>
        </li>
      {:else}
        <li class="empty">Ще немає активності</li>
      {/each}
    </ul>
  </section>

  <section class="block grow">
    <header class="block-head">
      <h3>Проходження тестів</h3>
      <select bind:value={statusFilter} onchange={() => loadRunHistory(projectId, statusFilter === "all" ? null : statusFilter)}>
        <option value="all">All</option>
        <option value="passed">Passed</option>
        <option value="failed">Failed</option>
        <option value="running">Running</option>
      </select>
    </header>
    <ul class="history">
      {#each qaActivity.history as item (item.run_item_id)}
        <li>
          <button
            type="button"
            class="hist-row"
            class:sel={qaActivity.selectedRunItemId === item.run_item_id}
            onclick={() => {
              qaActivity.selectRunItem(item.run_item_id);
              onSelectRunItem(item);
            }}
          >
            <div class="hist-title">
              <span class="prio">{item.priority || "P1"}</span>
              {item.case_title}
            </div>
            <div class="hist-meta">
              {item.environment || "test"} · {relTime(item.finished_at)}
              {#if item.duration_ms}
                · {formatDuration(item.duration_ms)}
              {/if}
            </div>
            <span class="badge {statusClass(item.status)}">{item.status}</span>
          </button>
        </li>
      {:else}
        <li class="empty">Ще немає прогонів (Run). Explore тут не показується.</li>
      {/each}
    </ul>
  </section>
</aside>

<style>
  .sidebar {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-width: 0;
    background: var(--surface-2, #1a1a1e);
    border-left: 1px solid var(--border, #333);
    font-size: 12px;
  }

  .block {
    padding: 8px 10px;
    border-bottom: 1px solid var(--border, #333);
  }

  .block.grow {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .block-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 6px;
  }

  .block-head h3 {
    margin: 0;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    opacity: 0.75;
  }

  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #666;
  }

  .dot.live {
    background: #4ade80;
  }

  .feed,
  .history {
    list-style: none;
    margin: 0;
    padding: 0;
    overflow-y: auto;
  }

  .history {
    flex: 1;
  }

  .feed-item {
    display: flex;
    gap: 6px;
    padding: 4px 0;
    opacity: 0.9;
    align-items: flex-start;
  }

  .feed-item.live-action {
    opacity: 1;
  }

  .feed-item.expandable .feed-toggle:hover .txt {
    color: var(--accent, #60a5fa);
  }

  .feed-body {
    min-width: 0;
    flex: 1;
  }

  .feed-toggle {
    display: flex;
    align-items: baseline;
    gap: 4px;
    width: 100%;
    padding: 0;
    margin: 0;
    border: none;
    background: transparent;
    color: inherit;
    text-align: left;
    cursor: pointer;
    font: inherit;
  }

  .chev {
    flex-shrink: 0;
    font-size: 9px;
    opacity: 0.55;
    width: 10px;
  }

  .feed-json {
    margin: 4px 0 0 14px;
    padding: 6px 8px;
    border-radius: 4px;
    background: var(--surface-1, #111);
    border: 1px solid var(--border, #333);
    font-size: 10px;
    line-height: 1.4;
    overflow-x: auto;
    max-height: 180px;
    white-space: pre-wrap;
    word-break: break-word;
    color: #cbd5e1;
  }

  .feed-item .time {
    flex-shrink: 0;
    font-size: 10px;
    opacity: 0.45;
    font-variant-numeric: tabular-nums;
    min-width: 52px;
  }

  .feed-item .txt {
    min-width: 0;
    line-height: 1.35;
  }

  .hist-row {
    width: 100%;
    text-align: left;
    background: transparent;
    border: none;
    border-bottom: 1px solid var(--border, #2a2a2e);
    color: inherit;
    padding: 8px 4px;
    cursor: pointer;
  }

  .hist-row:hover,
  .hist-row.sel {
    background: var(--surface-3, #252529);
  }

  .hist-title {
    font-weight: 600;
    margin-bottom: 2px;
  }

  .prio {
    font-size: 10px;
    opacity: 0.6;
    margin-right: 4px;
  }

  .hist-meta {
    opacity: 0.65;
    font-size: 11px;
  }

  .badge {
    display: inline-block;
    margin-top: 4px;
    padding: 2px 6px;
    border-radius: 4px;
    font-size: 10px;
    text-transform: uppercase;
  }

  .badge.ok {
    background: #14532d;
    color: #86efac;
  }

  .badge.fail {
    background: #450a0a;
    color: #fca5a5;
  }

  .badge.run {
    background: #1e3a5f;
    color: #93c5fd;
  }

  .badge.blocked {
    background: #422006;
    color: #fcd34d;
  }

  .badge.skip {
    background: #374151;
    color: #d1d5db;
  }

  .empty {
    opacity: 0.5;
    padding: 8px 4px;
  }

  select {
    font-size: 10px;
    background: var(--surface-1, #111);
    color: inherit;
    border: 1px solid var(--border, #444);
    border-radius: 4px;
  }
</style>
