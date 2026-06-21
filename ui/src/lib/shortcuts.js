/**
 * Central keyboard shortcut manager.
 * Ctrl+T new tab · Ctrl+W close tab · Ctrl+D split pane ·
 * Ctrl+P quick open · Ctrl+F terminal search · Ctrl+1..9 switch tab.
 */
import { workspace } from "./stores/workspace.svelte.js";
import { ui } from "./stores/ui.svelte.js";

export function handleGlobalKeydown(event) {
  const mod = event.ctrlKey || event.metaKey;
  if (!mod) return;

  const key = event.key.toLowerCase();

  if (key >= "1" && key <= "9") {
    event.preventDefault();
    workspace.switchToIndex(Number(key) - 1);
    return;
  }

  switch (key) {
    case "t":
      event.preventDefault();
      ui.openTemplateModal();
      break;
    case "w":
      event.preventDefault();
      workspace.closeTab(workspace.activeTabId);
      break;
    case "d":
      event.preventDefault();
      if (workspace.activeTab?.activePaneId) {
        workspace.splitPane(
          workspace.activeTab.activePaneId,
          event.shiftKey ? "v" : "h",
        );
      }
      break;
    case "p":
      event.preventDefault();
      ui.toggleQuickOpen();
      break;
    case "f": {
      const tab = workspace.activeTab;
      const hitTerm = tab && isTerminalActive(tab);
      if (hitTerm) {
        event.preventDefault();
        ui.requestTerminalSearch();
      }
      break;
    }
    default:
      break;
  }
}

function isTerminalActive(tab) {
  return findLeafPane(tab.root, tab.activePaneId) === "terminal";
}

function findLeafPane(node, id) {
  if (!node) return null;
  if (node.type === "leaf") return node.id === id ? node.pane : null;
  for (const child of node.children) {
    const hit = findLeafPane(child, id);
    if (hit) return hit;
  }
  return null;
}
