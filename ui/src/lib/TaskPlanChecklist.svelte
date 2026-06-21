<script>
  /** Закріплений згорнутий чекліст плану AUTO-режиму. */
  let { plan = null, expanded = false, onToggle = () => {} } = $props();

  const done = $derived(plan?.done_count ?? 0);
  const total = $derived(plan?.total ?? 0);
  const activeItem = $derived(
    plan?.items?.find((i) => i.status === "active") ?? null,
  );
  const progressPct = $derived(total ? Math.round((done / total) * 100) : 0);

  function statusIcon(status) {
    if (status === "done") return "✓";
    if (status === "active") return "◉";
    return "○";
  }
</script>

<div class="task-plan" class:expanded>
  <button type="button" class="task-plan-head" onclick={onToggle} aria-expanded={expanded}>
    <span class="task-plan-title">План виконання</span>
    <span class="task-plan-progress">{done}/{total}</span>
    <span class="task-plan-bar" aria-hidden="true">
      <span class="task-plan-fill" style:width="{progressPct}%"></span>
    </span>
    {#if !expanded && activeItem}
      <span class="task-plan-current" title={activeItem.text}>{activeItem.text}</span>
    {/if}
    <span class="chevron">{expanded ? "▾" : "▸"}</span>
  </button>

  {#if expanded}
    <div class="task-plan-body">
      {#if plan?.summary}
        <p class="task-plan-summary">{plan.summary}</p>
      {/if}
      <ul class="task-plan-list">
        {#each plan?.items ?? [] as item (item.text)}
          <li class="item {item.status}">
            <span class="icon" aria-hidden="true">{statusIcon(item.status)}</span>
            <span class="text">{item.text}</span>
          </li>
        {/each}
      </ul>
    </div>
  {/if}
</div>

<style>
  .task-plan {
    flex-shrink: 0;
    border-bottom: 1px solid var(--border);
    background: var(--bg-elevated);
  }
  .task-plan-head {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 8px 12px;
    border: none;
    background: transparent;
    color: var(--text);
    font: inherit;
    font-size: 0.82rem;
    cursor: pointer;
    text-align: left;
  }
  .task-plan-head:hover {
    background: color-mix(in srgb, var(--accent) 6%, transparent);
  }
  .task-plan-title {
    font-weight: 600;
    white-space: nowrap;
  }
  .task-plan-progress {
    font-family: var(--font-mono);
    font-size: 0.72rem;
    color: var(--accent);
    white-space: nowrap;
  }
  .task-plan-bar {
    flex: 0 0 48px;
    height: 4px;
    border-radius: 2px;
    background: var(--border);
    overflow: hidden;
  }
  .task-plan-fill {
    display: block;
    height: 100%;
    background: var(--accent);
    border-radius: 2px;
    transition: width 0.25s ease;
  }
  .task-plan-current {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--text-muted);
    font-size: 0.78rem;
  }
  .chevron {
    flex: 0 0 auto;
    color: var(--text-muted);
    font-size: 0.7rem;
  }
  .task-plan-body {
    padding: 0 12px 10px;
    border-top: 1px dashed var(--border);
  }
  .task-plan-summary {
    margin: 8px 0;
    font-size: 0.78rem;
    color: var(--text-muted);
    line-height: 1.45;
    white-space: pre-wrap;
  }
  .task-plan-list {
    margin: 0;
    padding: 0;
    list-style: none;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .item {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    font-size: 0.8rem;
    line-height: 1.4;
  }
  .item .icon {
    flex: 0 0 auto;
    width: 1rem;
    text-align: center;
    font-size: 0.72rem;
    line-height: 1.5;
  }
  .item.done .text {
    color: var(--text-muted);
    text-decoration: line-through;
    text-decoration-color: color-mix(in srgb, var(--text-muted) 50%, transparent);
  }
  .item.active .text {
    color: var(--text);
    font-weight: 500;
  }
  .item.active .icon {
    color: var(--accent);
  }
  .item.done .icon {
    color: var(--accent);
  }
  .item.pending .icon {
    color: var(--text-muted);
  }
</style>
