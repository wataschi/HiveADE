<script>
  import { onMount, onDestroy } from "svelte";
  import { forceSimulation, forceLink, forceManyBody, forceCenter, forceCollide } from "d3-force";
  import Markdown from "../Markdown.svelte";

  let { paneNode = null } = $props();

  let view = $state("notes"); // "notes" | "graph"
  let notes = $state([]);
  let selected = $state(null);
  let selectedContent = $state("");
  let backlinks = $state([]);
  let suggestions = $state([]);
  let loading = $state(true);
  let error = $state("");
  let newTitle = $state("");
  let creating = $state(false);
  let query = $state("");
  let editing = $state(false);
  let editBody = $state("");
  let saving = $state(false);
  let modalOpen = $state(false);
  let guardianRunning = $state(false);
  let guardianStatus = $state(null);
  let guardianMessage = $state("");
  let dryRunPlan = $state(null);
  let dryRunOpen = $state(false);
  let guardianPollTimer = null;
  let searchResults = $state(null);
  let indexedAt = $state(null);
  let searchTimer = null;

  $effect(() => {
    const q = query.trim();
    if (searchTimer) clearTimeout(searchTimer);
    if (q.length < 3) {
      searchResults = null;
      return;
    }
    searchTimer = setTimeout(async () => {
      try {
        const res = await fetch(
          `/api/memory/search?q=${encodeURIComponent(q)}&mode=hybrid`
        );
        if (!res.ok) return;
        const data = await res.json();
        searchResults = data.matches ?? [];
      } catch {
        searchResults = null;
      }
    }, 350);
  });

  // Graph state (obsidian-style: pan/zoom, drag вузлів, підсвічування сусідів)
  let graphNodes = $state([]);
  let graphLinks = $state([]);
  let graphEl = $state(null);
  let graphW = $state(400);
  let graphH = $state(300);
  let transform = $state({ x: 0, y: 0, k: 1 });
  let hoveredId = $state(null);
  let panning = $state(false);
  let simulation = null;
  let simNodes = [];
  let adjacency = new Map();
  let panStart = null;
  let dragNode = null;
  let dragMoved = 0;

  const PALETTE = ["#7aa2f7", "#9ece6a", "#e0af68", "#bb9af7", "#f7768e", "#2ac3de", "#ff9e64"];

  function nodeColor(n) {
    const tag = (n.tags ?? [])[0];
    if (!tag) return "#8a93a6";
    let h = 0;
    for (const c of tag) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    return PALETTE[h % PALETTE.length];
  }

  let filteredNotes = $derived.by(() => {
    const q = query.trim().toLowerCase();
    if (!q) return notes;
    if (searchResults && query.trim().length >= 3 && searchResults.length) {
      const order = new Map(
        searchResults.map((m, i) => [m.path ?? m.id ?? m.title, i])
      );
      return notes
        .filter((n) => order.has(n.path ?? n.id ?? n.title))
        .sort(
          (a, b) =>
            (order.get(a.path ?? a.id) ?? 999) -
            (order.get(b.path ?? b.id) ?? 999)
        );
    }
    return notes.filter((n) => (n.title ?? n.id ?? "").toLowerCase().includes(q));
  });

  async function loadNotes() {
    loading = true;
    error = "";
    try {
      const res = await fetch("/api/memory/notes");
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      notes = data.notes ?? [];
    } catch (e) {
      error = String(e.message || e);
      notes = [];
    } finally {
      loading = false;
    }
  }

  async function openNote(noteOrId) {
    const id =
      typeof noteOrId === "string"
        ? noteOrId
        : noteOrId.path ?? noteOrId.id ?? noteOrId.title;
    selected = typeof noteOrId === "string" ? { id, path: id, title: id.replace(".md", "") } : noteOrId;
    selectedContent = "";
    backlinks = [];
    suggestions = [];
    editing = false;
    modalOpen = true;
    view = "notes";
    try {
      const res = await fetch(`/api/memory/notes/${encodeURIComponent(id)}`);
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      selectedContent = data.content ?? "";
      indexedAt = data.indexed_at ?? null;
    } catch (e) {
      selectedContent = `Помилка: ${e.message || e}`;
      return;
    }
    // Backlinks + suggestions (best-effort)
    try {
      const [bRes, sRes] = await Promise.all([
        fetch(`/api/memory/notes/${encodeURIComponent(id)}/backlinks`),
        fetch(`/api/memory/notes/${encodeURIComponent(id)}/suggestions`),
      ]);
      if (bRes.ok) backlinks = (await bRes.json()).backlinks ?? [];
      if (sRes.ok) suggestions = (await sRes.json()).suggestions ?? [];
    } catch {
      /* optional */
    }
  }

  async function deleteSelected() {
    if (!selected) return;
    const id = selected.path ?? selected.id;
    try {
      const res = await fetch(`/api/memory/notes/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (!res.ok) throw new Error(await res.text());
      closeModal();
      await loadNotes();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  function closeModal() {
    modalOpen = false;
    editing = false;
    selected = null;
    selectedContent = "";
  }

  function onModalKeydown(e) {
    if (e.key === "Escape") closeModal();
  }

  // Тіло нотатки без YAML-frontmatter (бекенд зберігає frontmatter сам)
  function noteBody(text) {
    if (text.startsWith("---")) {
      const end = text.indexOf("---", 3);
      if (end !== -1) return text.slice(end + 3).replace(/^\s+/, "");
    }
    return text;
  }

  function startEdit() {
    if (!selected) return;
    editBody = noteBody(selectedContent);
    editing = true;
  }

  function cancelEdit() {
    editing = false;
    editBody = "";
  }

  async function saveEdit() {
    if (!selected) return;
    const id = selected.path ?? selected.id;
    saving = true;
    error = "";
    try {
      const res = await fetch(`/api/memory/notes/${encodeURIComponent(id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: editBody })
      });
      if (!res.ok) throw new Error(await res.text());
      editing = false;
      await openNote(selected);
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  function formatGuardianTime(iso) {
    if (!iso) return "";
    try {
      return new Date(iso).toLocaleString("uk-UA", {
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return iso;
    }
  }

  function guardianBadge(note) {
    const g = note.guardian;
    if (!g) return null;
    if (g.cooldown_until) return { label: "cooldown", cls: "badge-cd" };
    if (g.state === "verified") return { label: "verified", cls: "badge-ok" };
    if (g.state === "archived") return { label: "archive", cls: "badge-arch" };
    if (g.state === "touched" || g.state === "pending") return { label: "attention", cls: "badge-warn" };
    if (g.state === "never_verified") return { label: "new", cls: "badge-new" };
    return null;
  }

  function phaseLabel(pass) {
    if (!pass) return "";
    return pass.phase_label || pass.phase || "";
  }

  function passProgressPct(pass) {
    if (!pass?.total) return null;
    if (pass.phase === "vectors" && (pass.scanned ?? 0) < pass.total) return null;
    if (pass.phase === "semantic" && (pass.scanned ?? 0) < pass.total) return null;
    return Math.min(100, Math.round(((pass.scanned ?? 0) / pass.total) * 100));
  }

  function startGuardianPoll() {
    stopGuardianPoll();
    guardianPollTimer = setInterval(loadGuardianStatus, 800);
  }

  function stopGuardianPoll() {
    if (guardianPollTimer) {
      clearInterval(guardianPollTimer);
      guardianPollTimer = null;
    }
  }

  async function loadGuardianStatus() {
    try {
      const res = await fetch("/api/memory/guardian/status");
      if (!res.ok) return;
      guardianStatus = await res.json();
      if (guardianStatus?.pass?.running || guardianRunning) {
        if (!guardianPollTimer) startGuardianPoll();
      } else if (!guardianRunning) {
        stopGuardianPoll();
      }
    } catch {
      /* optional */
    }
  }

  async function postGuardian(path, label) {
    guardianRunning = true;
    guardianMessage = "";
    error = "";
    startGuardianPoll();
    try {
      const res = await fetch(path, { method: "POST" });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      if (data.dry_run_plan?.length) {
        dryRunPlan = data;
        dryRunOpen = true;
        guardianMessage = `Dry-run: ${data.dry_run_plan.length} запланованих дій.`;
      } else {
        const parts = [];
        if (data.scanned) parts.push(`перевірено ${data.scanned}`);
        if (data.repaired) parts.push(`виправлено ${data.repaired}`);
        if (data.merged) parts.push(`обʼєднано ${data.merged}`);
        if (data.suggest_merge) parts.push(`HITL merge ${data.suggest_merge}`);
        if (data.renamed) parts.push(`перейменовано ${data.renamed}`);
        if (data.duration_ms) parts.push(`${Math.round(data.duration_ms / 1000)}s`);
        guardianMessage = parts.length
          ? `${label}: ${parts.join(", ")}.`
          : `${label} — змін не потрібно.`;
      }
      await Promise.all([loadGuardianStatus(), loadNotes()]);
      if (view === "graph") await loadGraph();
    } catch (e) {
      error = String(e.message || e);
    } finally {
      guardianRunning = false;
      stopGuardianPoll();
      await loadGuardianStatus();
    }
  }

  async function runGuardianIncremental() {
    await postGuardian("/api/memory/guardian/run?full=false", "L1+L2");
  }

  async function runGuardianFull() {
    await postGuardian("/api/memory/guardian/run?full=true", "Full L3");
  }

  async function runGuardianDryRun() {
    await postGuardian("/api/memory/guardian/run?full=true&dry_run=true", "Dry-run");
  }

  async function cancelGuardianPass() {
    try {
      await fetch("/api/memory/guardian/cancel", { method: "POST" });
      guardianMessage = "Скасування проходу…";
      await loadGuardianStatus();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  async function runGuardian() {
    await runGuardianFull();
  }

  async function createNote() {
    const title = newTitle.trim();
    if (!title) return;
    creating = true;
    error = "";
    try {
      const res = await fetch("/api/memory/notes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title, content: "" })
      });
      if (!res.ok) throw new Error(await res.text());
      newTitle = "";
      await loadNotes();
    } catch (e) {
      error = String(e.message || e);
    } finally {
      creating = false;
    }
  }

  // [[wikilinks]] → markdown-посилання з якорем, який ми перехоплюємо при кліку.
  let mdContent = $derived(
    selectedContent.replace(
      /\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]/g,
      (_, target, label) => {
        const name = target.trim();
        return `[${(label ?? name).trim()}](#wikilink:${encodeURIComponent(name)})`;
      }
    )
  );

  function handleContentClick(e) {
    const a = e.target.closest("a");
    if (!a) return;
    const href = a.getAttribute("href") ?? "";
    if (href.startsWith("#wikilink:")) {
      e.preventDefault();
      openNote(decodeURIComponent(href.slice("#wikilink:".length)));
    }
  }

  // ── Graph view ─────────────────────────────────────────────
  async function loadGraph() {
    error = "";
    try {
      const res = await fetch("/api/memory/graph");
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      startSimulation(data.nodes ?? [], data.edges ?? []);
    } catch (e) {
      error = String(e.message || e);
    }
  }

  function startSimulation(nodes, edges) {
    simulation?.stop();
    if (graphEl) {
      graphW = graphEl.clientWidth || 400;
      graphH = graphEl.clientHeight || 300;
    }
    const ids = new Set(nodes.map((n) => n.id));
    const simLinks = edges
      .filter((e) => ids.has(e.source) && ids.has(e.target))
      .map((e) => ({ ...e }));

    // Ступінь вузла → розмір (як в Obsidian: хаби більші)
    const degree = new Map();
    adjacency = new Map();
    for (const e of simLinks) {
      degree.set(e.source, (degree.get(e.source) ?? 0) + 1);
      degree.set(e.target, (degree.get(e.target) ?? 0) + 1);
      if (!adjacency.has(e.source)) adjacency.set(e.source, new Set());
      if (!adjacency.has(e.target)) adjacency.set(e.target, new Set());
      adjacency.get(e.source).add(e.target);
      adjacency.get(e.target).add(e.source);
    }

    simNodes = nodes.map((n) => ({
      ...n,
      r: 5 + Math.min(9, Math.sqrt(degree.get(n.id) ?? 0) * 3),
      color: nodeColor(n),
    }));

    transform = { x: 0, y: 0, k: 1 };
    hoveredId = null;

    const cx = graphW / 2;
    const cy = graphH / 2;
    const spread = Math.min(graphW, graphH) * 0.38;
    const nCount = simNodes.length;

    // Початковий розклад по колу — менше хаотичного руху на старті
    for (let i = 0; i < nCount; i++) {
      const angle = (2 * Math.PI * i) / Math.max(1, nCount);
      simNodes[i].x = cx + spread * Math.cos(angle);
      simNodes[i].y = cy + spread * Math.sin(angle);
      simNodes[i].vx = 0;
      simNodes[i].vy = 0;
    }

    const charge = -Math.min(280, 50 + Math.sqrt(nCount) * 16);

    simulation = forceSimulation(simNodes)
      .force(
        "link",
        forceLink(simLinks)
          .id((d) => d.id)
          .distance(72)
          .strength(0.35),
      )
      .force("charge", forceManyBody().strength(charge).distanceMax(460))
      .force("center", forceCenter(cx, cy).strength(0.04))
      .force("collide", forceCollide((d) => d.r + 12))
      .velocityDecay(0.72)
      .alphaDecay(0.12)
      .alphaMin(0.001);

    // Синхронний прогрів: розклад готовий до першого кадру, без «літаючих» вузлів
    const warmupTicks = Math.min(450, 100 + nCount * 4);
    simulation.stop();
    for (let i = 0; i < warmupTicks; i++) simulation.tick();

    syncGraph();
    simulation.on("tick", syncGraph);
  }

  function syncGraph() {
    graphNodes = simNodes.map((n) => ({ ...n }));
    graphLinks = simNodes.length
      ? (simulation?.force("link")?.links() ?? []).map((l) => ({
          x1: l.source.x,
          y1: l.source.y,
          x2: l.target.x,
          y2: l.target.y,
          source: l.source.id,
          target: l.target.id,
          key: `${l.source.id}->${l.target.id}`,
        }))
      : [];
  }

  function isNeighbor(id) {
    if (!hoveredId) return true;
    return id === hoveredId || (adjacency.get(hoveredId)?.has(id) ?? false);
  }

  function isEdgeActive(l) {
    if (!hoveredId) return true;
    return l.source === hoveredId || l.target === hoveredId;
  }

  // ── Pan / zoom (як по карті) ────────────────────────────────
  function toWorld(e) {
    const rect = graphEl.getBoundingClientRect();
    return {
      x: (e.clientX - rect.left - transform.x) / transform.k,
      y: (e.clientY - rect.top - transform.y) / transform.k,
    };
  }

  function onWheel(e) {
    e.preventDefault();
    const rect = graphEl.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
    const k = Math.max(0.15, Math.min(6, transform.k * factor));
    // Зум до курсора: точка під мишею лишається на місці
    transform = {
      k,
      x: mx - ((mx - transform.x) / transform.k) * k,
      y: my - ((my - transform.y) / transform.k) * k,
    };
  }

  function findNodeAt(world) {
    for (let i = simNodes.length - 1; i >= 0; i--) {
      const n = simNodes[i];
      const dx = world.x - n.x;
      const dy = world.y - n.y;
      if (dx * dx + dy * dy <= (n.r + 4) ** 2) return n;
    }
    return null;
  }

  function onPointerDown(e) {
    if (e.button !== 0) return;
    graphEl.setPointerCapture(e.pointerId);
    const world = toWorld(e);
    dragMoved = 0;
    const hit = findNodeAt(world);
    if (hit) {
      dragNode = hit;
      simulation?.alphaTarget(0.12).restart();
      hit.fx = world.x;
      hit.fy = world.y;
    } else {
      panning = true;
      panStart = { x: e.clientX - transform.x, y: e.clientY - transform.y };
    }
  }

  function onPointerMove(e) {
    const world = toWorld(e);
    if (dragNode) {
      dragMoved += Math.abs(e.movementX) + Math.abs(e.movementY);
      dragNode.fx = world.x;
      dragNode.fy = world.y;
      return;
    }
    if (panning && panStart) {
      dragMoved += Math.abs(e.movementX) + Math.abs(e.movementY);
      transform = { ...transform, x: e.clientX - panStart.x, y: e.clientY - panStart.y };
      return;
    }
    hoveredId = findNodeAt(world)?.id ?? null;
  }

  function onPointerUp(e) {
    if (dragNode) {
      const clicked = dragMoved < 5 ? dragNode : null;
      dragNode.fx = null;
      dragNode.fy = null;
      dragNode = null;
      simulation?.alphaTarget(0);
      if (clicked) openNote(clicked.file ?? clicked.id);
    }
    panning = false;
    panStart = null;
    try {
      graphEl.releasePointerCapture(e.pointerId);
    } catch {
      /* pointer уже відпущений */
    }
  }

  function resetView() {
    transform = { x: 0, y: 0, k: 1 };
  }

  function switchView(v) {
    view = v;
    if (v === "graph") queueMicrotask(loadGraph);
  }

  onMount(() => {
    loadNotes();
    loadGuardianStatus();
  });
  onDestroy(() => {
    simulation?.stop();
    stopGuardianPoll();
  });
</script>

<div class="panel">
  <div class="panel-header slim">
    <button type="button" class="vbtn" class:on={view === "notes"} onclick={() => switchView("notes")}>Notes</button>
    <button type="button" class="vbtn" class:on={view === "graph"} onclick={() => switchView("graph")}>Graph</button>
    <span class="flex-spacer"></span>
    <button
      type="button"
      class="guardian-btn"
      title="L1+L2 incremental"
      disabled={guardianRunning}
      onclick={runGuardianIncremental}
    >
      L1
    </button>
    <button
      type="button"
      class="guardian-btn"
      title="Full L3 + graph"
      disabled={guardianRunning}
      onclick={runGuardianFull}
    >
      Full
    </button>
    <button
      type="button"
      class="guardian-btn"
      title="Dry-run — план без запису"
      disabled={guardianRunning}
      onclick={runGuardianDryRun}
    >
      Dry
    </button>
    <button
      type="button"
      class="guardian-btn"
      title="Скасувати поточний проход"
      disabled={!guardianStatus?.pass?.running && !guardianRunning}
      onclick={cancelGuardianPass}
    >
      ✕
    </button>
    <button type="button" onclick={() => (view === "graph" ? loadGraph() : loadNotes())}>↻</button>
  </div>

  {#if guardianStatus?.pass?.running || guardianRunning}
    {@const pass = guardianStatus?.pass}
    {@const pct = passProgressPct(pass)}
    <div class="guardian-progress">
      <div class="gp-head">
        <span class="gp-phase">
          {#if pass?.dry_run || pass?.phase === "starting" && guardianRunning}
            {#if pass?.dry_run}Dry-run · {/if}
          {/if}
          {phaseLabel(pass) || "Запуск…"}
        </span>
        {#if pass?.total}
          <span class="gp-count">
            {#if pass.phase === "vectors" && (pass.scanned ?? 0) < pass.total}
              {pass.scanned ?? 0} / {pass.total} · embedding…
            {:else}
              {pass.scanned ?? 0} / {pass.total}
            {/if}
          </span>
        {/if}
      </div>
      {#if pct != null}
        <div class="gp-bar"><div class="gp-fill" style="width: {pct}%"></div></div>
      {:else}
        <div class="gp-bar indeterminate"><div class="gp-fill"></div></div>
      {/if}
      {#if pass?.current_note}
        <p class="gp-note mono">{pass.current_note}</p>
      {/if}
      {#if pass?.stats && Object.keys(pass.stats).length}
        <p class="gp-stats">
          {#if pass.stats.repaired}виправл. {pass.stats.repaired}{/if}
          {#if pass.stats.merged} · merge {pass.stats.merged}{/if}
          {#if pass.stats.renamed} · rename {pass.stats.renamed}{/if}
          {#if pass.stats.skipped_cooldown} · skip cd {pass.stats.skipped_cooldown}{/if}
          {#if pass.plan_count} · план {pass.plan_count}{/if}
        </p>
      {/if}
      {#if pass?.recent_actions?.length}
        <ul class="gp-actions">
          {#each pass.recent_actions.slice(-5) as act, i (i)}
            <li><code>{act.action}</code> {act.note_id}{#if act.target_id} → {act.target_id}{/if}</li>
          {/each}
        </ul>
      {/if}
    </div>
  {/if}

  {#if guardianStatus?.health && !guardianStatus?.pass?.running && !guardianRunning}
    <p class="guardian-msg muted">
      Health avg {guardianStatus.health.avg_score}
      · orphans {guardianStatus.health.orphans}
      · queue L1 {guardianStatus.queue?.pending_l1 ?? 0}
    </p>
  {/if}

  {#if guardianMessage}
    <p class="guardian-msg">{guardianMessage}</p>
  {:else if guardianStatus?.last_run?.finished_at}
    <p class="guardian-msg muted">
      Остання авто-перевірка: {formatGuardianTime(guardianStatus.last_run.finished_at)}
      {#if guardianStatus.last_run.merged || guardianStatus.last_run.repaired}
        — обʼєднано {guardianStatus.last_run.merged ?? 0}, виправлено {guardianStatus.last_run.repaired ?? 0}
      {/if}
    </p>
  {/if}

  {#if view === "notes"}
    <form class="create" onsubmit={(e) => { e.preventDefault(); createNote(); }}>
      <input
        bind:value={newTitle}
        placeholder="Нова нотатка…"
        disabled={creating}
      />
      <button type="submit" class="primary" disabled={creating || !newTitle.trim()}>+</button>
    </form>
    <input class="filter" bind:value={query} placeholder="Семантичний пошук (≥3 символи)…" />

    <ul class="notes scroll-y">
      {#if loading}
        <li class="muted pad">Завантаження…</li>
      {:else if !filteredNotes.length}
        <li class="muted pad">Нотаток немає</li>
      {:else}
        {#each filteredNotes as note (note.path ?? note.id)}
          <li>
            <button
              type="button"
              class="note-btn"
              class:active={selected?.path === note.path || selected?.id === note.id}
              onclick={() => openNote(note)}
            >
              {note.title ?? note.id}
              {#if guardianBadge(note)}
                <span class="note-badge {guardianBadge(note).cls}">{guardianBadge(note).label}</span>
              {/if}
            </button>
          </li>
        {/each}
      {/if}
    </ul>
  {:else}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div
      class="graph-host"
      class:panning
      bind:this={graphEl}
      onwheel={onWheel}
      onpointerdown={onPointerDown}
      onpointermove={onPointerMove}
      onpointerup={onPointerUp}
      onpointerleave={() => (hoveredId = null)}
    >
      {#if !graphNodes.length}
        <p class="muted pad">Граф порожній — створіть нотатки з [[wikilinks]]</p>
      {:else}
        <svg width="100%" height="100%" role="img" aria-label="Граф нотаток">
          <g transform="translate({transform.x},{transform.y}) scale({transform.k})">
            {#each graphLinks as l (l.key)}
              <line
                x1={l.x1}
                y1={l.y1}
                x2={l.x2}
                y2={l.y2}
                class="edge"
                class:dim={hoveredId && !isEdgeActive(l)}
                class:lit={hoveredId && isEdgeActive(l)}
                stroke-width={1.1 / transform.k}
              />
            {/each}
            {#each graphNodes as n (n.id)}
              <g class="gnode" class:dim={hoveredId && !isNeighbor(n.id)}>
                <circle
                  cx={n.x}
                  cy={n.y}
                  r={n.id === hoveredId ? n.r * 1.35 : n.r}
                  fill={n.color}
                  class:hovered={n.id === hoveredId}
                />
                {#if transform.k >= 0.8 || n.id === hoveredId || (hoveredId && isNeighbor(n.id))}
                  <text
                    x={n.x}
                    y={n.y + n.r + 11 / transform.k}
                    font-size={10 / Math.max(0.9, transform.k)}
                    class:lit={n.id === hoveredId}
                  >
                    {n.title ?? n.id}
                  </text>
                {/if}
              </g>
            {/each}
          </g>
        </svg>
        <div class="graph-hud">
          <button type="button" class="hud-btn" onclick={resetView} title="Скинути вигляд">⊙</button>
          <span class="hud-zoom">{Math.round(transform.k * 100)}%</span>
        </div>
      {/if}
    </div>
  {/if}

  {#if error}
    <p class="error-text pad">{error}</p>
  {/if}
</div>

<svelte:window onkeydown={modalOpen ? onModalKeydown : undefined} />

{#if dryRunOpen && dryRunPlan}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="backdrop" onclick={() => (dryRunOpen = false)}>
    <div class="modal dry-run-modal" role="dialog" onclick={(e) => e.stopPropagation()}>
      <div class="modal-head">
        <strong class="modal-title">Dry-run plan ({dryRunPlan.dry_run_plan?.length ?? 0})</strong>
        <button type="button" class="mini close" onclick={() => (dryRunOpen = false)}>✕</button>
      </div>
      <div class="modal-body scroll-y">
        <ul class="dry-run-list">
          {#each dryRunPlan.dry_run_plan ?? [] as action, i (i)}
            <li>
              <code>{action.action}</code>
              <span>{action.note_id}</span>
              {#if action.target_id}<span>→ {action.target_id}</span>{/if}
              {#if action.reason}<span class="muted"> — {action.reason}</span>{/if}
            </li>
          {/each}
        </ul>
        <div class="dry-run-actions">
          <button type="button" class="primary mini" onclick={() => { dryRunOpen = false; runGuardianFull(); }}>
            Застосувати Full
          </button>
          <button type="button" class="mini" onclick={() => (dryRunOpen = false)}>Закрити</button>
        </div>
      </div>
    </div>
  </div>
{/if}

{#if modalOpen && selected}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="backdrop" onclick={closeModal}>
    <div
      class="modal"
      role="dialog"
      tabindex="-1"
      aria-label="Нотатка {selected.title}"
      onclick={(e) => e.stopPropagation()}
    >
      <div class="modal-head">
        <strong class="modal-title">{selected.title}</strong>
        <span class="toolbar-actions">
          {#if editing}
            <button type="button" class="mini save" onclick={saveEdit} disabled={saving} title="Зберегти">✓ зберегти</button>
            <button type="button" class="mini" onclick={cancelEdit} disabled={saving} title="Скасувати">↩ скасувати</button>
          {:else}
            <button type="button" class="mini" onclick={startEdit} title="Редагувати нотатку">✎ редагувати</button>
            <button type="button" class="mini del" onclick={deleteSelected} title="Видалити нотатку">видалити</button>
          {/if}
          <button type="button" class="mini close" onclick={closeModal} title="Закрити">✕</button>
        </span>
      </div>
      {#if indexedAt}
        <p class="muted pad indexed-meta">Векторний індекс: {indexedAt}</p>
      {/if}

      <div class="modal-body scroll-y">
        {#if !selectedContent}
          <p class="muted pad">Завантаження…</p>
        {:else if editing}
          <textarea class="note-editor" bind:value={editBody} disabled={saving} spellcheck="false"></textarea>
        {:else}
          <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
          <div class="note-content" onclick={handleContentClick}>
            <Markdown text={mdContent} />
          </div>

          {#if backlinks.length}
            <div class="links-block">
              <h4>Backlinks ({backlinks.length})</h4>
              {#each backlinks as b (b.id)}
                <button type="button" class="wikilink" onclick={() => openNote(b.id)}>{b.title}</button>
              {/each}
            </div>
          {/if}
          {#if suggestions.length}
            <div class="links-block">
              <h4>Можливі зв'язки</h4>
              {#each suggestions as s (s.id)}
                <button type="button" class="wikilink dim" onclick={() => openNote(s.id)}>{s.title}</button>
              {/each}
            </div>
          {/if}
        {/if}
      </div>
    </div>
  </div>
{/if}

<style>
  .panel {
    height: 100%;
  }
  .panel-header.slim {
    padding: 4px 8px;
    gap: 6px;
    justify-content: flex-start;
  }
  .flex-spacer {
    flex: 1;
  }
  .guardian-btn {
    font-size: 0.65rem;
    padding: 2px 8px;
    border-radius: 999px;
    color: var(--text-muted);
    white-space: nowrap;
  }
  .guardian-btn:hover:not(:disabled) {
    color: var(--accent);
    border-color: var(--accent-dim);
  }
  .guardian-btn:disabled {
    opacity: 0.55;
    cursor: wait;
  }
  .guardian-msg {
    margin: 0;
    padding: 4px 10px 6px;
    font-size: 0.62rem;
    color: var(--text-muted);
    border-bottom: 1px solid var(--border);
  }
  .guardian-msg.muted {
    opacity: 0.85;
  }
  .guardian-progress {
    margin: 0;
    padding: 8px 10px 10px;
    border-bottom: 1px solid var(--border);
    background: var(--bg-deep);
  }
  .gp-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
    font-size: 0.68rem;
    color: var(--accent);
  }
  .gp-count {
    color: var(--text-muted);
    font-family: var(--font-mono);
  }
  .gp-bar {
    height: 4px;
    background: var(--border);
    border-radius: 999px;
    margin-top: 6px;
    overflow: hidden;
  }
  .gp-fill {
    height: 100%;
    background: var(--accent);
    border-radius: 999px;
    transition: width 0.25s ease;
  }
  .gp-bar.indeterminate .gp-fill {
    width: 40%;
    animation: gp-slide 1.2s ease-in-out infinite;
  }
  @keyframes gp-slide {
    0% { transform: translateX(-100%); }
    100% { transform: translateX(350%); }
  }
  .gp-note {
    margin: 6px 0 0;
    font-size: 0.6rem;
    color: var(--text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .gp-stats {
    margin: 4px 0 0;
    font-size: 0.6rem;
    color: var(--text-muted);
  }
  .gp-actions {
    list-style: none;
    margin: 6px 0 0;
    padding: 0;
    font-size: 0.58rem;
    font-family: var(--font-mono);
    color: var(--text-muted);
    max-height: 4.5em;
    overflow: hidden;
  }
  .gp-actions li {
    padding: 1px 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .mono {
    font-family: var(--font-mono);
  }
  .vbtn {
    font-size: 0.68rem;
    padding: 2px 9px;
    border-radius: 999px;
    color: var(--text-muted);
  }
  .vbtn.on {
    color: var(--accent);
    border-color: var(--accent-dim);
  }
  .create {
    display: flex;
    gap: 6px;
    padding: 6px 8px;
    border-bottom: 1px solid var(--border);
  }
  .create input,
  .filter {
    flex: 1;
    min-width: 0;
    padding: 6px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
    font-size: 0.8rem;
  }
  .filter {
    margin: 6px 8px 0;
    width: calc(100% - 16px);
    flex: none;
  }
  .notes {
    list-style: none;
    margin: 6px 0 0;
    padding: 0;
    flex: 1;
    min-height: 0;
    overflow-y: auto;
  }
  .note-btn {
    display: block;
    width: 100%;
    text-align: left;
    border: none;
    border-radius: 0;
    padding: 7px 10px;
    font-size: 0.8rem;
    background: transparent;
  }
  .note-btn:hover {
    background: var(--bg-elevated);
  }
  .note-btn.active {
    background: var(--bg-elevated);
    color: var(--accent);
  }
  .note-badge {
    margin-left: 6px;
    font-size: 0.55rem;
    padding: 1px 5px;
    border-radius: 999px;
    text-transform: uppercase;
    vertical-align: middle;
  }
  .badge-cd { background: rgba(224, 175, 104, 0.2); color: #e0af68; }
  .badge-ok { background: rgba(158, 206, 106, 0.2); color: #9ece6a; }
  .badge-warn { background: rgba(247, 118, 142, 0.15); color: #f7768e; }
  .badge-arch { background: rgba(138, 147, 166, 0.2); color: #8a93a6; }
  .badge-new { background: rgba(122, 162, 247, 0.2); color: #7aa2f7; }
  .badge-warn.inline { font-size: inherit; padding: 0 4px; }
  .dry-run-list {
    list-style: none;
    padding: 0;
    margin: 0;
    font-size: 0.72rem;
    font-family: var(--font-mono);
  }
  .dry-run-list li {
    padding: 4px 0;
    border-bottom: 1px dashed var(--border);
  }
  .dry-run-actions {
    display: flex;
    gap: 8px;
    margin-top: 12px;
  }
  .dry-run-modal {
    max-width: min(640px, 92vw);
  }
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 100;
    background: rgba(0, 0, 0, 0.55);
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .modal {
    width: min(720px, 92vw);
    max-height: 82vh;
    display: flex;
    flex-direction: column;
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    box-shadow: 0 18px 60px rgba(0, 0, 0, 0.5);
    overflow: hidden;
  }
  .modal-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    padding: 12px 16px;
    border-bottom: 1px solid var(--border);
  }
  .modal-title {
    font-size: 0.85rem;
    color: var(--accent);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .modal-body {
    padding: 12px 16px;
    overflow-y: auto;
    min-height: 120px;
  }
  .mini.close {
    font-size: 0.8rem;
  }
  .mini {
    border: none;
    background: transparent;
    font-size: 0.65rem;
    color: var(--text-muted);
    padding: 2px 5px;
  }
  .mini.del:hover {
    color: var(--danger);
  }
  .mini.save:hover {
    color: var(--accent);
  }
  .toolbar-actions {
    display: flex;
    gap: 2px;
  }
  .note-editor {
    width: 100%;
    min-height: 45vh;
    resize: vertical;
    padding: 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
    font-family: var(--font-mono);
    font-size: 0.75rem;
    line-height: 1.5;
  }
  .note-content {
    font-size: 0.78rem;
  }
  .note-content :global(.md) {
    font-size: inherit;
  }
  .wikilink {
    border: none;
    background: transparent;
    color: var(--accent);
    font-family: var(--font-mono);
    font-size: 0.75rem;
    padding: 0 2px;
    text-decoration: underline;
    text-underline-offset: 2px;
  }
  .wikilink.dim {
    color: var(--accent-dim);
    text-decoration-style: dashed;
  }
  .links-block {
    margin-top: 12px;
    padding-top: 8px;
    border-top: 1px dashed var(--border);
  }
  .links-block h4 {
    margin: 0 0 4px;
    font-size: 0.65rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--text-muted);
  }
  .graph-host {
    flex: 1;
    min-height: 0;
    position: relative;
    background: radial-gradient(ellipse at center, var(--bg-panel) 0%, var(--bg-deep) 75%);
    cursor: grab;
    touch-action: none;
    overflow: hidden;
    user-select: none;
  }
  .graph-host.panning {
    cursor: grabbing;
  }
  .graph-host svg {
    display: block;
  }
  .edge {
    stroke: var(--border);
    stroke-opacity: 0.55;
    transition: stroke-opacity 0.15s;
  }
  .edge.dim {
    stroke-opacity: 0.08;
  }
  .edge.lit {
    stroke: var(--accent-dim);
    stroke-opacity: 0.9;
  }
  .gnode {
    transition: opacity 0.15s;
  }
  .gnode.dim {
    opacity: 0.15;
  }
  .gnode circle {
    stroke: rgba(0, 0, 0, 0.35);
    stroke-width: 1;
    pointer-events: none;
  }
  .gnode circle.hovered {
    stroke: var(--text);
    stroke-width: 1.5;
  }
  .gnode text {
    fill: var(--text-muted);
    text-anchor: middle;
    font-family: var(--font-mono);
    pointer-events: none;
    paint-order: stroke;
    stroke: var(--bg-deep);
    stroke-width: 3px;
    stroke-linejoin: round;
  }
  .gnode text.lit {
    fill: var(--text);
  }
  .graph-hud {
    position: absolute;
    right: 10px;
    bottom: 10px;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .hud-btn {
    width: 26px;
    height: 26px;
    padding: 0;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--bg-panel);
    color: var(--text-muted);
    font-size: 0.85rem;
    line-height: 1;
  }
  .hud-btn:hover {
    color: var(--accent);
  }
  .hud-zoom {
    font-size: 0.62rem;
    color: var(--text-muted);
    font-family: var(--font-mono);
  }
  .pad {
    padding: 8px;
    margin: 0;
  }
</style>
