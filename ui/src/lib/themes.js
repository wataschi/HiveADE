/**
 * HiveSpan theme engine — 25+ themes (dark-first, BridgeSpace-style).
 * Each theme is a set of CSS custom properties applied to :root,
 * plus a derived xterm.js terminal theme.
 */

const THEME_KEY = "hiveade-theme";

function t(id, name, kind, vars) {
  return { id, name, kind, vars };
}

/* vars order: bgDeep, bgPanel, bgElevated, border, text, textMuted,
   accent, accentDim, danger, warning */
function v(bgDeep, bgPanel, bgElevated, border, text, textMuted, accent, accentDim, danger, warning) {
  return { bgDeep, bgPanel, bgElevated, border, text, textMuted, accent, accentDim, danger, warning };
}

export const THEMES = [
  // ── Dark themes ──────────────────────────────────────────────
  t("hiveade", "HiveSpan", "dark",
    v("#0b0e14", "#12161f", "#1a2030", "#2a3348", "#e6eaf2", "#8b95a8", "#6ee7b7", "#34d399", "#f87171", "#fbbf24")),
  t("void", "Void", "dark",
    v("#000000", "#0a0a0a", "#141414", "#262626", "#e5e5e5", "#737373", "#a78bfa", "#8b5cf6", "#f87171", "#fbbf24")),
  t("ghost", "Ghost", "dark",
    v("#0c0c10", "#131318", "#1b1b22", "#2c2c38", "#d4d4dc", "#7c7c8c", "#94a3b8", "#64748b", "#f87171", "#facc15")),
  t("plasma", "Plasma", "dark",
    v("#0d0617", "#150b24", "#1f1233", "#372054", "#ece4f7", "#9d8cb8", "#e879f9", "#d946ef", "#fb7185", "#fbbf24")),
  t("carbon", "Carbon", "dark",
    v("#101010", "#181818", "#222222", "#333333", "#f0f0f0", "#8a8a8a", "#78dce8", "#4cc2d0", "#ff6188", "#ffd866")),
  t("hex", "Hex", "dark",
    v("#0a0f0a", "#101810", "#172217", "#263926", "#dcecdc", "#7e947e", "#7bd88f", "#4caf6d", "#f87191", "#e5c07b")),
  t("neon-tokyo", "Neon Tokyo", "dark",
    v("#120b1a", "#1a1026", "#241636", "#3b2356", "#f4ecff", "#a98fc7", "#ff2e97", "#d6177c", "#ff5c5c", "#ffd23f")),
  t("obsidian", "Obsidian", "dark",
    v("#10141a", "#161b23", "#1e2530", "#2e3a4d", "#dde4ee", "#84919f", "#7c93f5", "#5a73e8", "#ef6a6a", "#e8b75a")),
  t("nebula", "Nebula", "dark",
    v("#0a0d1f", "#101530", "#181f44", "#2a3463", "#e4e8fb", "#8a93bd", "#82aaff", "#5d8aff", "#ff5874", "#ffcb6b")),
  t("storm", "Storm", "dark",
    v("#0f1419", "#151c23", "#1d2731", "#2e3e4e", "#dce7f0", "#7f93a4", "#39bae6", "#1e9fce", "#f07178", "#ffb454")),
  t("infrared", "Infrared", "dark",
    v("#140a0a", "#1e0f0f", "#2a1515", "#452222", "#f6e4e4", "#b08888", "#ff4444", "#dd2222", "#ff8866", "#ffaa33")),
  t("nova", "Nova", "dark",
    v("#0d1117", "#131a23", "#1b2531", "#2c3b4d", "#e2eaf4", "#8497ab", "#58e1c1", "#2fc4a0", "#ff7b72", "#f0b72f")),
  t("stealth", "Stealth", "dark",
    v("#0e0e0e", "#151515", "#1d1d1d", "#2a2a2a", "#bdbdbd", "#6a6a6a", "#9e9e9e", "#7d7d7d", "#cf6679", "#c8a24b")),
  t("hologram", "Hologram", "dark",
    v("#04111a", "#072030", "#0b2e44", "#155070", "#d8f3ff", "#6fa9c4", "#00e5ff", "#00b8d4", "#ff5252", "#ffd740")),
  t("dracula", "Dracula", "dark",
    v("#16171e", "#1e1f29", "#282a36", "#44475a", "#f8f8f2", "#9ea0b0", "#bd93f9", "#9a6ee8", "#ff5555", "#f1fa8c")),
  t("synthwave", "Synthwave", "dark",
    v("#1a0933", "#241245", "#2f1a59", "#4a2b80", "#f4eafb", "#b193cf", "#ff7edb", "#f649c2", "#fe4450", "#fede5d")),
  t("cybernetics", "Cybernetics", "dark",
    v("#020c0e", "#04181c", "#07262c", "#0e4450", "#d4fbff", "#5fa3ab", "#0ff0b3", "#0bc492", "#ff3864", "#f6c945")),
  t("quantum", "Quantum", "dark",
    v("#070b14", "#0c1322", "#131e34", "#21345a", "#e1e9fa", "#7d8db1", "#4f8fff", "#2e6fe8", "#ff6b81", "#ffc145")),
  t("mecha", "Mecha", "dark",
    v("#131210", "#1b1a16", "#26241e", "#3c3a2e", "#ece8da", "#998877", "#d7af3f", "#b8932a", "#e8553f", "#ec9f3c")),
  t("abyss", "Abyss", "dark",
    v("#000c18", "#011627", "#062138", "#103a5c", "#d6e9ff", "#6a8aa5", "#2aa9ff", "#0e85d8", "#ef5350", "#ffca28")),
  // ── Light themes ─────────────────────────────────────────────
  t("paper", "Paper", "light",
    v("#f4f1ea", "#fdfbf6", "#efe9dd", "#d8d0bf", "#33302a", "#7d7568", "#1f7a5c", "#155c45", "#c0392b", "#b07d12")),
  t("chalk", "Chalk", "light",
    v("#f0f2f5", "#ffffff", "#e8ebf0", "#cfd6e0", "#2b2f36", "#737d8c", "#3b6fe0", "#2854b8", "#d64545", "#bf8415")),
  t("solar", "Solar", "light",
    v("#fdf6e3", "#fffcf0", "#f3ecd8", "#dcd3b8", "#586e75", "#93a1a1", "#b58900", "#8f6c00", "#dc322f", "#cb4b16")),
  t("arctic", "Arctic", "light",
    v("#eceff4", "#f8f9fb", "#e5e9f0", "#c8d0dd", "#2e3440", "#6b7488", "#5e81ac", "#44688f", "#bf616a", "#d08770")),
  t("ivory", "Ivory", "light",
    v("#f7f4ef", "#fffefb", "#f0ebe2", "#dad2c4", "#3a342c", "#867d6e", "#8a5cb8", "#6d3fa0", "#c44545", "#a8841a")),
];

export function getTheme(id) {
  return THEMES.find((th) => th.id === id) ?? THEMES[0];
}

export function applyTheme(theme) {
  const root = document.documentElement;
  const { vars } = theme;
  root.style.setProperty("--bg-deep", vars.bgDeep);
  root.style.setProperty("--bg-panel", vars.bgPanel);
  root.style.setProperty("--bg-elevated", vars.bgElevated);
  root.style.setProperty("--border", vars.border);
  root.style.setProperty("--text", vars.text);
  root.style.setProperty("--text-muted", vars.textMuted);
  root.style.setProperty("--accent", vars.accent);
  root.style.setProperty("--accent-dim", vars.accentDim);
  root.style.setProperty("--danger", vars.danger);
  root.style.setProperty("--warning", vars.warning);
  root.style.setProperty("--scrollbar-thumb", vars.border);
  root.dataset.themeKind = theme.kind;
}

export function xtermTheme(theme) {
  const { vars } = theme;
  return {
    background: vars.bgPanel,
    foreground: vars.text,
    cursor: vars.accent,
    cursorAccent: vars.bgPanel,
    selectionBackground: vars.border,
  };
}

export function loadThemeId() {
  try {
    const id = localStorage.getItem(THEME_KEY);
    if (id && THEMES.some((th) => th.id === id)) return id;
  } catch {
    /* ignore */
  }
  return THEMES[0].id;
}

export function saveThemeId(id) {
  try {
    localStorage.setItem(THEME_KEY, id);
  } catch {
    /* ignore */
  }
}
