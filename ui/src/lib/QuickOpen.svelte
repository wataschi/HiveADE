<script>
  import { ui } from "./stores/ui.svelte.js";

  let files = $state([]);
  let query = $state("");
  let selectedIdx = $state(0);
  let inputEl = $state(null);
  let loading = $state(false);

  // Load file index whenever the palette opens.
  $effect(() => {
    if (ui.quickOpenVisible) {
      query = "";
      selectedIdx = 0;
      loadFiles();
      queueMicrotask(() => inputEl?.focus());
    }
  });

  async function loadFiles() {
    loading = true;
    try {
      const res = await fetch("/api/files/list");
      if (res.ok) {
        const data = await res.json();
        files = (data.files ?? []).map((f) => f.path);
      }
    } catch {
      files = [];
    } finally {
      loading = false;
    }
  }

  /** Simple fuzzy matcher: all query chars must appear in order. */
  function fuzzyScore(path, q) {
    const lower = path.toLowerCase();
    if (!q) return 1;
    if (lower.includes(q)) return 1000 - lower.indexOf(q) - path.length * 0.01;
    let qi = 0;
    let score = 0;
    for (let i = 0; i < lower.length && qi < q.length; i += 1) {
      if (lower[i] === q[qi]) {
        qi += 1;
        score += 10 - Math.min(9, i * 0.05);
      }
    }
    return qi === q.length ? score - path.length * 0.01 : -1;
  }

  let results = $derived.by(() => {
    const q = query.trim().toLowerCase();
    return files
      .map((path) => ({ path, score: fuzzyScore(path, q) }))
      .filter((r) => r.score >= 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 50)
      .map((r) => r.path);
  });

  function pick(path) {
    ui.requestOpenFile(path);
  }

  function onKeydown(e) {
    if (e.key === "Escape") {
      ui.quickOpenVisible = false;
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      selectedIdx = Math.min(results.length - 1, selectedIdx + 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      selectedIdx = Math.max(0, selectedIdx - 1);
    } else if (e.key === "Enter" && results[selectedIdx]) {
      pick(results[selectedIdx]);
    }
  }
</script>

{#if ui.quickOpenVisible}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="backdrop" onclick={() => (ui.quickOpenVisible = false)}>
    <div class="palette" role="dialog" tabindex="-1" aria-label="Quick Open" onclick={(e) => e.stopPropagation()}>
      <input
        bind:this={inputEl}
        bind:value={query}
        oninput={() => (selectedIdx = 0)}
        onkeydown={onKeydown}
        placeholder="Пошук файлів (Ctrl+P)…"
      />
      <ul class="scroll-y">
        {#if loading}
          <li class="muted info">Завантаження…</li>
        {:else if !results.length}
          <li class="muted info">Нічого не знайдено</li>
        {/if}
        {#each results as path, i (path)}
          <li>
            <button
              type="button"
              class:selected={i === selectedIdx}
              onclick={() => pick(path)}
              onpointerenter={() => (selectedIdx = i)}
            >
              <span class="fname">{path.split("/").pop()}</span>
              <span class="fpath">{path}</span>
            </button>
          </li>
        {/each}
      </ul>
    </div>
  </div>
{/if}

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 120;
    background: rgba(0, 0, 0, 0.45);
    display: flex;
    justify-content: center;
    padding-top: 10vh;
  }

  .palette {
    width: min(560px, 90vw);
    max-height: 60vh;
    display: flex;
    flex-direction: column;
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    box-shadow: 0 18px 60px rgba(0, 0, 0, 0.55);
  }

  input {
    padding: 12px 14px;
    border: none;
    border-bottom: 1px solid var(--border);
    background: var(--bg-elevated);
    color: var(--text);
    font-size: 0.9rem;
    outline: none;
  }

  ul {
    list-style: none;
    margin: 0;
    padding: 4px;
    overflow-y: auto;
  }

  li button {
    display: flex;
    gap: 10px;
    align-items: baseline;
    width: 100%;
    text-align: left;
    border: none;
    background: transparent;
    padding: 7px 10px;
    border-radius: 6px;
  }

  li button.selected {
    background: var(--bg-elevated);
  }

  .fname {
    font-size: 0.82rem;
    color: var(--text);
  }

  .fpath {
    font-size: 0.68rem;
    color: var(--text-muted);
    font-family: var(--font-mono);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .info {
    padding: 10px;
    font-size: 0.8rem;
  }
</style>
