import { applyTheme, getTheme, loadThemeId, saveThemeId, THEMES } from "../themes.js";

export class ThemeStore {
  themeId = $state(loadThemeId());

  theme = $derived.by(() => getTheme(this.themeId));

  constructor() {
    applyTheme(this.theme);
  }

  set(id) {
    this.themeId = id;
    applyTheme(this.theme);
    saveThemeId(id);
  }

  cycle() {
    const idx = THEMES.findIndex((t) => t.id === this.themeId);
    this.set(THEMES[(idx + 1) % THEMES.length].id);
  }
}

export const themeStore = new ThemeStore();
