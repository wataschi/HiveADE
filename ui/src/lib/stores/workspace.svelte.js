/**
 * Workspace state: tabs, each with a recursive pane tree (BridgeSpace-style).
 *
 * Tree node shapes:
 *   split: { id, type: "split", dir: "h"|"v", sizes: number[], children: Node[] }
 *     dir "h" — children placed side by side; "v" — stacked vertically.
 *   leaf:  { id, type: "leaf", pane: PaneType, term?: string }
 *     `term` is a stable terminal session id (PTY reconnect).
 */

import { PANES } from "../paneRegistry.js";

const STORAGE_KEY = "hiveade-workspace-v2";
export const MAX_PANES = 16;

export const TAB_COLORS = [
  "#6ee7b7", "#82aaff", "#ff7edb", "#fbbf24",
  "#f87171", "#a78bfa", "#39bae6", "#7bd88f",
];

let counter = 0;
function uid(prefix = "n") {
  counter += 1;
  return `${prefix}-${Date.now().toString(36)}-${counter}`;
}

function leaf(pane) {
  const node = { id: uid("p"), type: "leaf", pane };
  if (pane === "terminal") node.term = uid("term");
  return node;
}

function split(dir, children, sizes = null) {
  return {
    id: uid("s"),
    type: "split",
    dir,
    sizes: sizes ?? children.map(() => 100 / children.length),
    children,
  };
}

/** Grid of terminal panes: rows x cols. */
function terminalGrid(rows, cols) {
  if (rows === 1 && cols === 1) return leaf("terminal");
  const rowNodes = [];
  for (let r = 0; r < rows; r += 1) {
    const cells = [];
    for (let c = 0; c < cols; c += 1) cells.push(leaf("terminal"));
    rowNodes.push(cells.length === 1 ? cells[0] : split("h", cells));
  }
  return rowNodes.length === 1 ? rowNodes[0] : split("v", rowNodes);
}

/** Classic HiveSpan 5-panel layout. */
function bridgeLayout() {
  return split(
    "h",
    [
      split("v", [
        split("h", [leaf("terminal"), leaf("editor")]),
        split("h", [leaf("kanban"), leaf("agent")]),
      ]),
      leaf("memory"),
    ],
    [78, 22],
  );
}

export const TEMPLATES = [
  { id: "bridge", name: "BridgeSpace", desc: "Terminal · Editor · Kanban · Agent · Memory", build: bridgeLayout },
  { id: "bookmarks", name: "Bookmarks", desc: "Каталог закладок", build: () => leaf("bookmarks") },
  { id: "single", name: "Single", desc: "1 термінал", build: () => terminalGrid(1, 1) },
  { id: "split2", name: "Split", desc: "2 термінали", build: () => terminalGrid(1, 2) },
  { id: "quad", name: "Quad", desc: "4 термінали", build: () => terminalGrid(2, 2) },
  { id: "six", name: "Six", desc: "6 терміналів", build: () => terminalGrid(2, 3) },
  { id: "eight", name: "Eight", desc: "8 терміналів", build: () => terminalGrid(2, 4) },
  { id: "ten", name: "Ten", desc: "10 терміналів", build: () => terminalGrid(2, 5) },
  { id: "twelve", name: "Twelve", desc: "12 терміналів", build: () => terminalGrid(3, 4) },
  { id: "fourteen", name: "Fourteen", desc: "14 терміналів", build: () => terminalGrid(2, 7) },
  { id: "sixteen", name: "Sixteen", desc: "16 терміналів", build: () => terminalGrid(4, 4) },
];

function findNode(node, id, parent = null) {
  if (!node) return null;
  if (node.id === id) return { node, parent };
  if (node.type === "split") {
    for (const child of node.children) {
      const hit = findNode(child, id, node);
      if (hit) return hit;
    }
  }
  return null;
}

function countLeaves(node) {
  if (!node) return 0;
  if (node.type === "leaf") return 1;
  return node.children.reduce((acc, c) => acc + countLeaves(c), 0);
}

function collectTerms(node, out = []) {
  if (!node) return out;
  if (node.type === "leaf") {
    if (node.term) out.push(node.term);
    return out;
  }
  for (const child of node.children) collectTerms(child, out);
  return out;
}

function killTerminalSessions(termIds) {
  for (const id of termIds) {
    fetch(`/api/terminal/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }).catch(() => {});
  }
}

function firstLeaf(node) {
  if (!node) return null;
  if (node.type === "leaf") return node;
  for (const child of node.children) {
    const l = firstLeaf(child);
    if (l) return l;
  }
  return null;
}

/** Усі листові панелі вкладки в порядку обходу дерева. */
export function collectLeaves(node, out = []) {
  if (!node) return out;
  if (node.type === "leaf") {
    out.push(node);
    return out;
  }
  for (const child of node.children) collectLeaves(child, out);
  return out;
}

/** Унікальні типи панелей у дереві вкладки. */
function uniquePaneTypes(node, out = new Set()) {
  if (!node) return out;
  if (node.type === "leaf") {
    out.add(node.pane);
    return out;
  }
  for (const child of node.children) uniquePaneTypes(child, out);
  return out;
}

/** Якщо всі панелі одного типу — назва модуля (Terminal, Agent…). */
export function autoTabName(root, fallback = "Workspace") {
  const types = uniquePaneTypes(root);
  if (types.size === 1) {
    const pane = [...types][0];
    return PANES[pane]?.label ?? pane;
  }
  return fallback;
}

export class WorkspaceStore {
  tabs = $state([]);
  activeTabId = $state(null);

  activeTab = $derived.by(() => this.tabs.find((t) => t.id === this.activeTabId) ?? null);

  constructor() {
    this.load();
  }

  // ── Persistence ────────────────────────────────────────────
  load() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const data = JSON.parse(raw);
        if (Array.isArray(data.tabs) && data.tabs.length) {
          this.tabs = data.tabs.map((tab) => ({
            ...tab,
            // Старі збереження без прапорця — не перезаписувати назву при завантаженні
            nameLocked: tab.nameLocked ?? true,
            templateId: tab.templateId ?? "bridge",
          }));
          this.activeTabId = data.activeTabId ?? data.tabs[0].id;
          return;
        }
      }
    } catch {
      /* fall through to default */
    }
    const tab = this.#makeTab("bridge");
    this.tabs = [tab];
    this.activeTabId = tab.id;
  }

  save() {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ tabs: $state.snapshot(this.tabs), activeTabId: this.activeTabId }),
      );
    } catch {
      /* ignore quota errors */
    }
  }

  // ── Tabs ───────────────────────────────────────────────────
  #tabFallbackName(tab) {
    const tpl = TEMPLATES.find((t) => t.id === tab.templateId);
    if (tpl?.id === "bridge") return tpl.name;
    if (uniquePaneTypes(tab.root).size > 1) return "Workspace";
    return tpl?.name ?? "Workspace";
  }

  /** Оновити назву вкладки з layout, якщо користувач не перейменовував вручну. */
  #syncTabName(tab) {
    if (tab.nameLocked) return;
    tab.name = autoTabName(tab.root, this.#tabFallbackName(tab));
  }

  #makeTab(templateId) {
    const tpl = TEMPLATES.find((t) => t.id === templateId) ?? TEMPLATES[0];
    const root = tpl.build();
    const first = firstLeaf(root);
    const tab = {
      id: uid("tab"),
      templateId: tpl.id,
      name: autoTabName(root, tpl.name),
      nameLocked: false,
      color: TAB_COLORS[this.tabs.length % TAB_COLORS.length],
      root,
      activePaneId: first?.id ?? null,
    };
    return tab;
  }

  newTab(templateId = "bridge") {
    const tab = this.#makeTab(templateId);
    this.tabs.push(tab);
    this.activeTabId = tab.id;
    this.save();
    return tab;
  }

  closeTab(tabId) {
    const idx = this.tabs.findIndex((t) => t.id === tabId);
    if (idx === -1) return;
    killTerminalSessions(collectTerms(this.tabs[idx].root));
    // Чат вкладки: закрити стрім і забути прив'язку сесії (сесія лишається в архіві).
    // Динамічний імпорт — щоб не створювати циклічну залежність модулів.
    import("./agentChat.svelte.js")
      .then((m) => m.disposeAgentChat(tabId))
      .catch(() => {});
    this.tabs.splice(idx, 1);
    if (!this.tabs.length) {
      const tab = this.#makeTab("bridge");
      this.tabs.push(tab);
      this.activeTabId = tab.id;
    } else if (this.activeTabId === tabId) {
      this.activeTabId = this.tabs[Math.max(0, idx - 1)].id;
    }
    this.save();
  }

  setActiveTab(tabId) {
    if (this.tabs.some((t) => t.id === tabId)) {
      this.activeTabId = tabId;
      this.save();
    }
  }

  switchToIndex(i) {
    const tab = this.tabs[i];
    if (tab) this.setActiveTab(tab.id);
  }

  renameTab(tabId, name) {
    const tab = this.tabs.find((t) => t.id === tabId);
    if (tab && name.trim()) {
      tab.name = name.trim();
      tab.nameLocked = true;
      this.save();
    }
  }

  setTabColor(tabId, color) {
    const tab = this.tabs.find((t) => t.id === tabId);
    if (tab) {
      tab.color = color;
      this.save();
    }
  }

  // ── Panes ──────────────────────────────────────────────────
  setActivePane(paneId) {
    const tab = this.activeTab;
    if (tab) {
      tab.activePaneId = paneId;
      this.save();
    }
  }

  paneCount(tab = this.activeTab) {
    return tab ? countLeaves(tab.root) : 0;
  }

  tabPanes(tab = this.activeTab) {
    return tab ? collectLeaves(tab.root) : [];
  }

  /** Перемикання панелі свайпом: delta +1 — наступна, -1 — попередня. */
  switchPaneByDelta(delta) {
    const tab = this.activeTab;
    if (!tab || !delta) return;
    const panes = collectLeaves(tab.root);
    if (panes.length <= 1) return;
    let idx = panes.findIndex((p) => p.id === tab.activePaneId);
    if (idx === -1) idx = 0;
    const next = (idx + delta + panes.length) % panes.length;
    this.setActivePane(panes[next].id);
  }

  /** Split a leaf pane; the new pane appears after it. */
  splitPane(paneId, dir = "h", newPaneType = null) {
    const tab = this.activeTab;
    if (!tab || this.paneCount(tab) >= MAX_PANES) return null;
    const hit = findNode(tab.root, paneId);
    if (!hit || hit.node.type !== "leaf") return null;

    const fresh = leaf(newPaneType ?? hit.node.pane);
    const { node, parent } = hit;

    if (parent && parent.dir === dir) {
      const idx = parent.children.findIndex((c) => c.id === node.id);
      const half = parent.sizes[idx] / 2;
      parent.children.splice(idx + 1, 0, fresh);
      parent.sizes.splice(idx, 1, half, half);
    } else if (parent) {
      const idx = parent.children.findIndex((c) => c.id === node.id);
      parent.children.splice(idx, 1, split(dir, [node, fresh]));
    } else {
      tab.root = split(dir, [node, fresh]);
    }
    tab.activePaneId = fresh.id;
    this.#syncTabName(tab);
    this.save();
    return fresh;
  }

  closePane(paneId) {
    const tab = this.activeTab;
    if (!tab) return;
    if (tab.root.type === "leaf") {
      // Last pane in tab — close the whole tab.
      this.closeTab(tab.id);
      return;
    }
    const hit = findNode(tab.root, paneId);
    if (!hit || hit.node.type !== "leaf" || !hit.parent) return;
    if (hit.node.term) killTerminalSessions([hit.node.term]);
    const parent = hit.parent;
    const idx = parent.children.findIndex((c) => c.id === paneId);
    parent.children.splice(idx, 1);
    const removed = parent.sizes.splice(idx, 1)[0];
    // Redistribute freed space.
    const share = removed / (parent.sizes.length || 1);
    parent.sizes = parent.sizes.map((s) => s + share);
    // Collapse single-child splits.
    if (parent.children.length === 1) {
      const only = parent.children[0];
      const ghit = findNode(tab.root, parent.id);
      if (ghit?.parent) {
        const gidx = ghit.parent.children.findIndex((c) => c.id === parent.id);
        ghit.parent.children.splice(gidx, 1, only);
      } else {
        tab.root = only;
      }
    }
    if (tab.activePaneId === paneId) {
      tab.activePaneId = firstLeaf(tab.root)?.id ?? null;
    }
    this.#syncTabName(tab);
    this.save();
  }

  setPaneType(paneId, paneType) {
    const tab = this.activeTab;
    if (!tab) return;
    const hit = findNode(tab.root, paneId);
    if (!hit || hit.node.type !== "leaf") return;
    if (hit.node.pane === "terminal" && paneType !== "terminal" && hit.node.term) {
      killTerminalSessions([hit.node.term]);
      delete hit.node.term;
    }
    hit.node.pane = paneType;
    if (paneType === "terminal" && !hit.node.term) hit.node.term = uid("term");
    this.#syncTabName(tab);
    this.save();
  }

  resizeSplit(splitId, sizes) {
    const tab = this.activeTab;
    if (!tab) return;
    const hit = findNode(tab.root, splitId);
    if (hit?.node?.type === "split") {
      hit.node.sizes = sizes;
    }
  }

  resetLayout() {
    const tab = this.activeTab;
    if (!tab) return;
    killTerminalSessions(collectTerms(tab.root));
    const tpl = TEMPLATES[0];
    tab.templateId = tpl.id;
    tab.root = tpl.build();
    tab.activePaneId = firstLeaf(tab.root)?.id ?? null;
    this.#syncTabName(tab);
    this.save();
  }
}

export const workspace = new WorkspaceStore();
