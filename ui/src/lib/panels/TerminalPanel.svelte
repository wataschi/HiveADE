<script>
  import { onMount, onDestroy } from "svelte";
  import { Terminal } from "@xterm/xterm";
  import { FitAddon } from "@xterm/addon-fit";
  import { SearchAddon } from "@xterm/addon-search";
  import { themeStore } from "../stores/theme.svelte.js";
  import { workspace } from "../stores/workspace.svelte.js";
  import { ui } from "../stores/ui.svelte.js";
  import { xtermTheme } from "../themes.js";

  let { paneNode = null } = $props();

  // Pane leaf nodes are recreated together with the component, so the
  // initial value is stable for this instance's lifetime.
  // svelte-ignore state_referenced_locally
  const sessionId = paneNode?.term ?? crypto.randomUUID();

  let container;
  let term;
  let fitAddon;
  let searchAddon;
  let socket;

  let status = $state("connecting");
  let error = $state("");
  let blocks = $state([]);
  let blocksOpen = $state(false);
  let searchOpen = $state(false);
  let searchQuery = $state("");
  let searchInput = $state(null);
  let showScrollDown = $state(false);
  let menu = $state(null); // { x, y }

  let currentBlock = null;

  // Re-theme terminal when theme changes.
  $effect(() => {
    const theme = xtermTheme(themeStore.theme);
    if (term) term.options.theme = theme;
  });

  // Open search when global Ctrl+F targets the active terminal pane.
  $effect(() => {
    if (
      ui.terminalSearchSignal > 0 &&
      workspace.activeTab?.activePaneId === paneNode?.id
    ) {
      openSearch();
    }
  });

  function wsUrl() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    return `${proto}//${location.host}/api/terminal/ws?session_id=${encodeURIComponent(sessionId)}`;
  }

  function send(obj) {
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(obj));
  }

  function sendResize() {
    if (term) send({ t: "r", rows: term.rows, cols: term.cols });
  }

  function connect() {
    error = "";
    status = "connecting";
    try {
      socket = new WebSocket(wsUrl());
    } catch (e) {
      status = "error";
      error = String(e);
      return;
    }

    socket.onopen = () => {
      status = "connected";
      sendResize();
    };

    socket.onmessage = (ev) => {
      if (typeof ev.data === "string") term?.write(ev.data);
    };

    socket.onclose = () => {
      status = "disconnected";
    };

    socket.onerror = () => {
      status = "error";
      error = "WebSocket error";
    };
  }

  function reconnect() {
    socket?.close();
    term?.clear();
    blocks = [];
    currentBlock = null;
    connect();
  }

  // ── OSC 133 command blocks ─────────────────────────────────
  function handleOsc133(data) {
    const [kind, arg] = data.split(";");
    if (kind === "B") {
      // User input area begins on this line.
      const marker = term.registerMarker(0);
      currentBlock = { id: crypto.randomUUID(), marker, command: "", exitCode: null, time: null };
    } else if (kind === "C" && currentBlock) {
      // Command accepted — capture the typed command line.
      const line = currentBlock.marker?.line ?? -1;
      if (line >= 0) {
        const buf = term.buffer.active;
        let text = buf.getLine(line)?.translateToString(true) ?? "";
        // Include wrapped continuation lines.
        let next = line + 1;
        while (buf.getLine(next)?.isWrapped) {
          text += buf.getLine(next).translateToString(true);
          next += 1;
        }
        currentBlock.command = text.trim();
      }
      currentBlock.time = new Date();
      blocks = [...blocks, currentBlock];
    } else if (kind === "D" && blocks.length) {
      const last = blocks[blocks.length - 1];
      if (last.exitCode === null) {
        last.exitCode = Number(arg ?? 0);
        blocks = [...blocks];
        addExitDecoration(last);
      }
      currentBlock = null;
    }
    return true;
  }

  function addExitDecoration(block) {
    if (!block.marker || block.marker.isDisposed) return;
    try {
      const deco = term.registerDecoration({ marker: block.marker, x: 0 });
      deco?.onRender((el) => {
        el.classList.add("hive-block-dot");
        el.dataset.ok = block.exitCode === 0 ? "1" : "0";
        el.title = `exit ${block.exitCode}`;
      });
    } catch {
      /* decorations are best-effort */
    }
  }

  function jumpToBlock(block) {
    if (block.marker && !block.marker.isDisposed && block.marker.line >= 0) {
      term.scrollToLine(block.marker.line);
    }
  }

  // ── Search ─────────────────────────────────────────────────
  function openSearch() {
    searchOpen = true;
    queueMicrotask(() => searchInput?.focus());
  }

  function closeSearch() {
    searchOpen = false;
    searchAddon?.clearDecorations();
    term?.focus();
  }

  function findNext() {
    if (searchQuery) searchAddon?.findNext(searchQuery, { decorations: { matchOverviewRuler: "#888" } });
  }

  function findPrev() {
    if (searchQuery) searchAddon?.findPrevious(searchQuery);
  }

  function searchKeydown(e) {
    if (e.key === "Enter") (e.shiftKey ? findPrev() : findNext());
    if (e.key === "Escape") closeSearch();
  }

  // ── Context menu ───────────────────────────────────────────
  function openMenu(e) {
    e.preventDefault();
    const rect = container.getBoundingClientRect();
    menu = { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }

  async function menuCopy() {
    const sel = term?.getSelection();
    if (sel) {
      try {
        await navigator.clipboard.writeText(sel);
      } catch {
        /* clipboard denied */
      }
    }
    menu = null;
  }

  async function menuPaste() {
    try {
      const text = await navigator.clipboard.readText();
      if (text) send({ t: "i", d: text });
    } catch {
      /* clipboard denied */
    }
    menu = null;
  }

  function clearTerminal() {
    // Clear both the local screen and the server-side replay history.
    term?.clear();
    send({ t: "c" });
    blocks = [];
    currentBlock = null;
  }

  function menuClear() {
    clearTerminal();
    menu = null;
  }

  function menuSplit(dir) {
    if (paneNode) workspace.splitPane(paneNode.id, dir);
    menu = null;
  }

  function scrollToBottom() {
    term?.scrollToBottom();
  }

  onMount(() => {
    term = new Terminal({
      theme: xtermTheme(themeStore.theme),
      fontFamily: "'JetBrains Mono', 'Cascadia Code', Consolas, monospace",
      fontSize: 13,
      cursorBlink: true,
      scrollback: 5000,
      allowProposedApi: true,
    });
    fitAddon = new FitAddon();
    searchAddon = new SearchAddon();
    term.loadAddon(fitAddon);
    term.loadAddon(searchAddon);
    term.open(container);
    fitAddon.fit();

    term.parser.registerOscHandler(133, handleOsc133);

    term.onData((data) => send({ t: "i", d: data }));
    term.onResize(() => sendResize());
    term.onScroll(() => {
      const buf = term.buffer.active;
      showScrollDown = buf.viewportY < buf.baseY - 2;
    });

    term.attachCustomKeyEventHandler((e) => {
      if (e.type !== "keydown") return true;
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === "f") {
        openSearch();
        return false;
      }
      if (mod && e.shiftKey && e.key.toLowerCase() === "c") {
        menuCopy();
        return false;
      }
      if (mod && e.shiftKey && e.key.toLowerCase() === "v") {
        menuPaste();
        return false;
      }
      return true;
    });

    connect();

    const ro = new ResizeObserver(() => {
      fitAddon?.fit();
    });
    ro.observe(container);
    return () => ro.disconnect();
  });

  onDestroy(() => {
    socket?.close();
    term?.dispose();
  });
</script>

<div class="panel">
  <div class="panel-header slim">
    <span class="status" data-state={status}>{status}</span>
    <button
      type="button"
      class="hbtn"
      class:on={blocksOpen}
      title="Command blocks"
      onclick={() => (blocksOpen = !blocksOpen)}
    >
      ▤ {blocks.length}
    </button>
    <button type="button" class="hbtn" title="Пошук (Ctrl+F)" onclick={openSearch}>⌕</button>
    <button type="button" class="hbtn" title="Очистити термінал і збережену історію" onclick={clearTerminal}>🗑</button>
    <button type="button" class="hbtn" title="Перепідключити" onclick={reconnect}>↻</button>
  </div>

  {#if searchOpen}
    <div class="search-bar">
      <input
        bind:this={searchInput}
        bind:value={searchQuery}
        placeholder="Пошук у виводі…"
        onkeydown={searchKeydown}
      />
      <button type="button" class="hbtn" onclick={findPrev} title="Попередній (Shift+Enter)">↑</button>
      <button type="button" class="hbtn" onclick={findNext} title="Наступний (Enter)">↓</button>
      <button type="button" class="hbtn" onclick={closeSearch}>✕</button>
    </div>
  {/if}

  <div class="term-zone">
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="terminal-wrap" bind:this={container} oncontextmenu={openMenu}></div>

    {#if blocksOpen}
      <aside class="blocks scroll-y">
        {#if !blocks.length}
          <p class="muted pad">Команд ще немає</p>
        {/if}
        {#each [...blocks].reverse() as b (b.id)}
          <button type="button" class="block" onclick={() => jumpToBlock(b)}>
            <span
              class="dot"
              data-ok={b.exitCode === 0 ? "1" : b.exitCode === null ? "" : "0"}
            ></span>
            <span class="cmd" title={b.command}>{b.command || "(порожня команда)"}</span>
            <span class="meta">
              {#if b.exitCode !== null}exit {b.exitCode} ·{/if}
              {b.time ? b.time.toLocaleTimeString() : ""}
            </span>
          </button>
        {/each}
      </aside>
    {/if}

    {#if showScrollDown}
      <button type="button" class="scroll-down" onclick={scrollToBottom} title="Вниз">▼</button>
    {/if}

    {#if menu}
      <!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
      <div class="menu-backdrop" onclick={() => (menu = null)} oncontextmenu={(e) => { e.preventDefault(); menu = null; }}></div>
      <div class="ctx-menu" style:left="{menu.x}px" style:top="{menu.y}px">
        <button type="button" onclick={menuCopy}>Copy <kbd>Ctrl+Shift+C</kbd></button>
        <button type="button" onclick={menuPaste}>Paste <kbd>Ctrl+Shift+V</kbd></button>
        <button type="button" onclick={menuClear}>Clear</button>
        <hr />
        <button type="button" onclick={() => menuSplit("h")}>Split вертикально</button>
        <button type="button" onclick={() => menuSplit("v")}>Split горизонтально</button>
      </div>
    {/if}
  </div>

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
    justify-content: flex-end;
  }

  .hbtn {
    font-size: 0.68rem;
    padding: 2px 7px;
    border-radius: 4px;
    color: var(--text-muted);
  }

  .hbtn.on,
  .hbtn:hover {
    color: var(--accent);
  }

  .search-bar {
    display: flex;
    gap: 4px;
    align-items: center;
    padding: 4px 8px;
    background: var(--bg-elevated);
    border-bottom: 1px solid var(--border);
  }

  .search-bar input {
    flex: 1;
    min-width: 0;
    font-size: 0.78rem;
    padding: 3px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
  }

  .term-zone {
    position: relative;
    flex: 1;
    min-height: 0;
    display: flex;
  }

  .terminal-wrap {
    flex: 1;
    min-width: 0;
    background: var(--bg-panel);
  }

  .terminal-wrap :global(.xterm) {
    height: 100%;
    padding: 6px;
  }

  :global(.hive-block-dot) {
    width: 5px !important;
    height: 100%;
    border-radius: 2px;
    background: var(--danger);
    opacity: 0.85;
  }

  :global(.hive-block-dot[data-ok="1"]) {
    background: var(--accent-dim);
  }

  .blocks {
    width: 220px;
    flex-shrink: 0;
    border-left: 1px solid var(--border);
    background: var(--bg-deep);
    display: flex;
    flex-direction: column;
  }

  .block {
    display: grid;
    grid-template-columns: 10px 1fr;
    gap: 2px 6px;
    align-items: center;
    text-align: left;
    border: none;
    border-bottom: 1px solid var(--border);
    border-radius: 0;
    background: transparent;
    padding: 6px 8px;
    font-size: 0.72rem;
  }

  .block:hover {
    background: var(--bg-elevated);
  }

  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--text-muted);
  }

  .dot[data-ok="1"] {
    background: var(--accent-dim);
  }

  .dot[data-ok="0"] {
    background: var(--danger);
  }

  .cmd {
    font-family: var(--font-mono);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .meta {
    grid-column: 2;
    font-size: 0.62rem;
    color: var(--text-muted);
  }

  .scroll-down {
    position: absolute;
    right: 16px;
    bottom: 14px;
    z-index: 5;
    border-radius: 50%;
    width: 30px;
    height: 30px;
    padding: 0;
    font-size: 0.7rem;
    background: var(--bg-elevated);
    border-color: var(--accent-dim);
    color: var(--accent);
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.4);
  }

  .menu-backdrop {
    position: fixed;
    inset: 0;
    z-index: 40;
  }

  .ctx-menu {
    position: absolute;
    z-index: 41;
    min-width: 190px;
    display: flex;
    flex-direction: column;
    background: var(--bg-elevated);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 4px;
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5);
  }

  .ctx-menu button {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    border: none;
    background: transparent;
    text-align: left;
    font-size: 0.78rem;
    padding: 6px 10px;
    border-radius: 5px;
  }

  .ctx-menu button:hover {
    background: var(--bg-deep);
  }

  .ctx-menu hr {
    border: none;
    border-top: 1px solid var(--border);
    margin: 3px 0;
  }

  kbd {
    font-size: 0.62rem;
    color: var(--text-muted);
  }

  .status {
    font-size: 0.7rem;
    text-transform: lowercase;
    color: var(--text-muted);
    margin-right: auto;
  }

  .status[data-state="connected"] {
    color: var(--accent);
  }

  .pad {
    padding: 0 12px 8px;
    margin: 0;
  }
</style>
