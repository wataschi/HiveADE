import TerminalPanel from "./panels/TerminalPanel.svelte";
import EditorPanel from "./panels/EditorPanel.svelte";
import KanbanPanel from "./panels/KanbanPanel.svelte";
import AgentPanel from "./panels/AgentPanel.svelte";
import MemoryPanel from "./panels/MemoryPanel.svelte";
import BookmarksPanel from "./panels/BookmarksPanel.svelte";
import QAPanel from "./panels/QAPanel.svelte";
import AgentsConfigPanel from "./panels/AgentsConfigPanel.svelte";
import PromptsPanel from "./panels/PromptsPanel.svelte";

export const PANES = {
  terminal: { label: "Terminal", component: TerminalPanel },
  editor: { label: "Editor", component: EditorPanel },
  kanban: { label: "Kanban", component: KanbanPanel },
  agent: { label: "Agent", component: AgentPanel },
  memory: { label: "Memory", component: MemoryPanel },
  bookmarks: { label: "Bookmarks", component: BookmarksPanel },
  qa: { label: "QA", component: QAPanel },
  agents: { label: "Agents", component: AgentsConfigPanel },
  prompts: { label: "Prompts", component: PromptsPanel },
};

export const PANE_TYPES = Object.keys(PANES);
