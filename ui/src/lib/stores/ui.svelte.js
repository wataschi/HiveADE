/** Global UI state: modals, quick open, cross-panel signals. */

export class UiStore {
  templateModalOpen = $state(false);
  quickOpenVisible = $state(false);
  /** Increments to ask the focused terminal pane to open its search bar. */
  terminalSearchSignal = $state(0);
  /** Prompt text inserted into the agent chat from the prompts library. */
  insertPromptText = $state("");
  /** Pipeline id requested from a Kanban card ("Run agent"). */
  watchPipelineId = $state("");
  /** File path requested via Quick Open — consumed by an editor pane. */
  openFileRequest = $state("");

  openTemplateModal() {
    this.templateModalOpen = true;
  }

  closeTemplateModal() {
    this.templateModalOpen = false;
  }

  toggleQuickOpen() {
    this.quickOpenVisible = !this.quickOpenVisible;
  }

  requestTerminalSearch() {
    this.terminalSearchSignal += 1;
  }

  insertPrompt(text) {
    this.insertPromptText = text;
  }

  watchPipeline(id) {
    this.watchPipelineId = id;
  }

  requestOpenFile(path) {
    this.openFileRequest = path;
    this.quickOpenVisible = false;
  }
}

export const ui = new UiStore();
