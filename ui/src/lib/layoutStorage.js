const KEY = "hiveade-workspace-layout";

export const DEFAULT_LAYOUT = {
  memoryWidth: 22,
  topRowHeight: 50,
  leftColWidth: 50,
};

export function loadLayout() {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return { ...DEFAULT_LAYOUT };
    const parsed = JSON.parse(raw);
    return {
      memoryWidth: clamp(parsed.memoryWidth, 15, 45, DEFAULT_LAYOUT.memoryWidth),
      topRowHeight: clamp(parsed.topRowHeight, 25, 75, DEFAULT_LAYOUT.topRowHeight),
      leftColWidth: clamp(parsed.leftColWidth, 25, 75, DEFAULT_LAYOUT.leftColWidth),
    };
  } catch {
    return { ...DEFAULT_LAYOUT };
  }
}

export function saveLayout(layout) {
  localStorage.setItem(KEY, JSON.stringify(layout));
}

function clamp(value, min, max, fallback) {
  if (typeof value !== "number" || Number.isNaN(value)) return fallback;
  return Math.min(max, Math.max(min, value));
}
