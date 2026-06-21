<script>
  import { onMount, onDestroy } from "svelte";
  import { EditorView, basicSetup } from "codemirror";
  import { EditorState } from "@codemirror/state";
  import { javascript } from "@codemirror/lang-javascript";
  import { python } from "@codemirror/lang-python";
  import { markdown } from "@codemirror/lang-markdown";
  import { json } from "@codemirror/lang-json";
  import { html } from "@codemirror/lang-html";
  import { css } from "@codemirror/lang-css";
  import { yaml } from "@codemirror/lang-yaml";
  import { sql } from "@codemirror/lang-sql";
  import { ui } from "../stores/ui.svelte.js";
  import ResizableSplit from "../ResizableSplit.svelte";
  import FileTree from "../FileTree.svelte";
  import {
    buildFileTree,
    defaultExpandedForTree,
    expandParents,
    loadExpandedFolders,
    saveExpandedFolders,
  } from "../fileTree.js";

  let { paneNode = null } = $props();

  let editorHost;
  let view;
  let watchSocket = null;

  let files = $state([]);
  let tabs = $state([]); // [{ path, content, dirty }]
  let activePath = $state(null);
  let loading = $state(false);
  let saving = $state(false);
  let error = $state("");
  let newPath = $state("");
  let externalNotice = $state("");
  let expandedFolders = $state(new Set());
  let expandedReady = $state(false);

  let fileTree = $derived(buildFileTree(files));
  let activeTab = $derived.by(() => tabs.find((t) => t.path === activePath) ?? null);

  $effect(() => {
    if (!fileTree.length || expandedReady) return;
    const loaded = loadExpandedFolders();
    expandedFolders = loaded.size ? loaded : defaultExpandedForTree(fileTree);
    expandedReady = true;
  });

  $effect(() => {
    if (!activePath) return;
    expandedFolders = expandParents(activePath, expandedFolders);
  });

  $effect(() => {
    if (!expandedReady) return;
    saveExpandedFolders(expandedFolders);
  });

  function langFor(path) {
    if (!path) return [];
    if (path.endsWith(".py")) return [python()];
    if (path.endsWith(".md")) return [markdown()];
    if (path.endsWith(".json")) return [json()];
    if (path.match(/\.(html|htm|svelte|vue)$/)) return [html()];
    if (path.endsWith(".css")) return [css()];
    if (path.match(/\.(yml|yaml)$/)) return [yaml()];
    if (path.endsWith(".sql")) return [sql()];
    if (path.match(/\.(js|ts|jsx|tsx|mjs|cjs)$/)) return [javascript()];
    return [];
  }

  function mountEditor(tab) {
    view?.destroy();
    if (!tab) {
      view = null;
      return;
    }
    view = new EditorView({
      state: EditorState.create({
        doc: tab.content,
        extensions: [
          basicSetup,
          ...langFor(tab.path),
          EditorView.theme({
            "&": { height: "100%", fontSize: "13px" },
            ".cm-scroller": { fontFamily: "'JetBrains Mono', Consolas, monospace" },
            ".cm-content": { caretColor: "var(--accent)" },
            "&.cm-focused .cm-cursor": { borderLeftColor: "var(--accent)" },
            ".cm-gutters": {
              backgroundColor: "var(--bg-elevated)",
              color: "var(--text-muted)",
              border: "none"
            }
          }),
          EditorView.updateListener.of((u) => {
            if (u.docChanged) {
              const t = tabs.find((x) => x.path === tab.path);
              if (t) {
                t.content = u.state.doc.toString();
                t.dirty = true;
              }
            }
          })
        ]
      }),
      parent: editorHost
    });
  }

  async function loadFiles() {
    loading = true;
    error = "";
    try {
      const res = await fetch("/api/files/list");
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      files = data.files ?? [];
    } catch (e) {
      error = String(e.message || e);
      files = [];
    } finally {
      loading = false;
    }
  }

  async function openFile(path, { reload = false } = {}) {
    const existing = tabs.find((t) => t.path === path);
    if (existing && !reload) {
      activePath = path;
      mountEditor(existing);
      return;
    }
    loading = true;
    error = "";
    try {
      const res = await fetch(`/api/files/read?path=${encodeURIComponent(path)}`);
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      const content = data.content ?? "";
      if (existing) {
        existing.content = content;
        existing.dirty = false;
      } else {
        tabs = [...tabs, { path, content, dirty: false }];
      }
      activePath = path;
      mountEditor(tabs.find((t) => t.path === path));
    } catch (e) {
      error = String(e.message || e);
    } finally {
      loading = false;
    }
  }

  function switchTab(path) {
    activePath = path;
    mountEditor(tabs.find((t) => t.path === path));
  }

  function closeTab(path) {
    const idx = tabs.findIndex((t) => t.path === path);
    if (idx === -1) return;
    tabs = tabs.filter((t) => t.path !== path);
    if (activePath === path) {
      const next = tabs[Math.max(0, idx - 1)];
      activePath = next?.path ?? null;
      mountEditor(next ?? null);
    }
  }

  async function saveFile() {
    const tab = activeTab;
    if (!tab) return;
    saving = true;
    error = "";
    try {
      const res = await fetch("/api/files/write", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: tab.path, content: tab.content })
      });
      if (!res.ok) throw new Error(await res.text());
      tab.dirty = false;
      tabs = [...tabs];
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function createFile() {
    const path = newPath.trim();
    if (!path) return;
    newPath = "";
    tabs = [...tabs, { path, content: "", dirty: true }];
    activePath = path;
    mountEditor(tabs.find((t) => t.path === path));
    await saveFile();
    await loadFiles();
  }

  async function deleteFile(path, isDir = false) {
    const msg = isDir
      ? `Видалити папку «${path}» і весь її вміст?`
      : `Видалити файл «${path}»?`;
    if (!confirm(msg)) return;
    error = "";
    try {
      const res = await fetch(`/api/files/delete?path=${encodeURIComponent(path)}`, {
        method: "DELETE"
      });
      if (!res.ok) throw new Error(await res.text());
      if (isDir) {
        const prefix = `${path}/`;
        tabs = tabs.filter((t) => t.path !== path && !t.path.startsWith(prefix));
        if (activePath === path || activePath?.startsWith(prefix)) {
          const next = tabs[0] ?? null;
          activePath = next?.path ?? null;
          mountEditor(next);
        }
        const nextExpanded = new Set(expandedFolders);
        for (const p of expandedFolders) {
          if (p === path || p.startsWith(prefix)) nextExpanded.delete(p);
        }
        expandedFolders = nextExpanded;
      } else {
        closeTab(path);
      }
      await loadFiles();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  // Quick Open integration.
  $effect(() => {
    if (ui.openFileRequest) {
      const path = ui.openFileRequest;
      ui.openFileRequest = "";
      openFile(path);
    }
  });

  // ── File watching ──────────────────────────────────────────
  function connectWatcher() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    try {
      watchSocket = new WebSocket(`${proto}//${location.host}/api/files/watch`);
    } catch {
      return;
    }
    watchSocket.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.type !== "changes") return;
        handleFsEvents(data.events ?? []);
      } catch {
        /* ignore malformed */
      }
    };
    watchSocket.onclose = () => {
      watchSocket = null;
      // Retry later — backend may be restarting.
      setTimeout(() => {
        if (!watchSocket) connectWatcher();
      }, 5000);
    };
  }

  function handleFsEvents(events) {
    let treeDirty = false;
    for (const evt of events) {
      if (evt.type === "added" || evt.type === "deleted") treeDirty = true;
      const tab = tabs.find((t) => t.path === evt.path);
      if (!tab) continue;
      if (evt.type === "deleted") {
        externalNotice = `${evt.path} видалено поза редактором`;
      } else if (evt.type === "modified" && !tab.dirty) {
        // Auto-reload clean tabs (BridgeSpace-style file watching).
        openFile(evt.path, { reload: true });
        externalNotice = `${evt.path} оновлено ззовні — перезавантажено`;
      } else if (evt.type === "modified" && tab.dirty) {
        externalNotice = `${evt.path} змінено ззовні (є незбережені правки)`;
      }
    }
    if (treeDirty) loadFiles();
    if (externalNotice) setTimeout(() => (externalNotice = ""), 4000);
  }

  function onKeydown(e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      saveFile();
    }
  }

  onMount(() => {
    loadFiles();
    connectWatcher();
    return () => view?.destroy();
  });

  onDestroy(() => {
    watchSocket?.onclose && (watchSocket.onclose = null);
    watchSocket?.close();
  });
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="panel" onkeydown={onKeydown}>
  <div class="panel-header slim">
    <button type="button" class="hbtn" title="Quick Open (Ctrl+P)" onclick={() => ui.toggleQuickOpen()}>⌕ Ctrl+P</button>
    <span class="flex-spacer"></span>
    <button type="button" onclick={loadFiles}>↻</button>
    <button type="button" class="primary" disabled={!activeTab || saving} onclick={saveFile}>
      {saving ? "…" : "Зберегти"}
    </button>
  </div>

  {#if tabs.length}
    <div class="tabs scroll-x">
      {#each tabs as tab (tab.path)}
        <div class="tab" class:active={tab.path === activePath}>
          <button type="button" class="tab-name" onclick={() => switchTab(tab.path)} title={tab.path}>
            {tab.dirty ? "● " : ""}{tab.path.split("/").pop()}
          </button>
          <button type="button" class="tab-close" onclick={() => closeTab(tab.path)}>✕</button>
        </div>
      {/each}
    </div>
  {/if}

  <form class="create" onsubmit={(e) => { e.preventDefault(); createFile(); }}>
    <input
      bind:value={newPath}
      placeholder="новий/файл.md"
    />
    <button type="submit" class="primary" disabled={!newPath.trim()}>Створити</button>
  </form>

  <ResizableSplit initialSize={220} minSize={120} storageKey="hiveade.editor.sidebarWidth">
    {#snippet first()}
      <aside class="file-list scroll-y">
        {#if loading && !files.length}
          <p class="muted pad">Завантаження…</p>
        {/if}
        {#if fileTree.length}
          <FileTree
            nodes={fileTree}
            bind:expanded={expandedFolders}
            {activePath}
            onOpen={openFile}
            onDelete={deleteFile}
          />
        {:else if !loading}
          <p class="muted pad">Файлів немає — створіть новий</p>
        {/if}
      </aside>
    {/snippet}
    {#snippet second()}
      <div class="editor-host" bind:this={editorHost}>
        {#if !activeTab}
          <p class="muted pad">Відкрийте файл зі списку або через Ctrl+P</p>
        {/if}
      </div>
    {/snippet}
  </ResizableSplit>

  {#if externalNotice}
    <p class="notice pad">{externalNotice}</p>
  {/if}
  {#if error}
    <p class="error-text pad">{error}</p>
  {/if}
</div>

<style>
  .panel {
    height: 100%;
  }
  .panel-header.slim {
    padding: 4px 8px;
    gap: 6px;
  }
  .flex-spacer {
    flex: 1;
  }
  .hbtn {
    font-size: 0.68rem;
    padding: 2px 8px;
    color: var(--text-muted);
  }
  .hbtn:hover {
    color: var(--accent);
  }
  .tabs {
    display: flex;
    gap: 2px;
    padding: 3px 6px 0;
    border-bottom: 1px solid var(--border);
    background: var(--bg-deep);
    overflow-x: auto;
  }
  .tab {
    display: flex;
    align-items: center;
    border: 1px solid var(--border);
    border-bottom: none;
    border-radius: 6px 6px 0 0;
    background: var(--bg-deep);
    flex-shrink: 0;
  }
  .tab.active {
    background: var(--bg-panel);
    border-color: var(--accent-dim);
  }
  .tab-name {
    border: none;
    background: transparent;
    font-size: 0.7rem;
    font-family: var(--font-mono);
    padding: 4px 4px 4px 9px;
    max-width: 140px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .tab.active .tab-name {
    color: var(--accent);
  }
  .tab-close {
    border: none;
    background: transparent;
    font-size: 0.58rem;
    color: var(--text-muted);
    padding: 4px 6px;
  }
  .tab-close:hover {
    color: var(--danger);
  }
  .create {
    display: flex;
    gap: 6px;
    padding: 6px 8px;
    border-bottom: 1px solid var(--border);
  }
  .create input {
    flex: 1;
    padding: 6px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
    font-size: 0.8rem;
  }
  .file-list {
    border-right: none;
    background: var(--bg-deep);
    padding: 4px 0;
  }
  .editor-host {
    min-width: 0;
    min-height: 0;
    overflow: hidden;
  }
  .notice {
    color: var(--warning);
    font-size: 0.72rem;
  }
  .pad {
    padding: 8px;
    margin: 0;
  }
</style>
