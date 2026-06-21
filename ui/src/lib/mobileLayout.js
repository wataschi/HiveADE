/** Breakpoint для одно-панельного мобільного режиму. */
export const MOBILE_MAX_WIDTH = 768;

export function createMobileQuery(onChange) {
  if (typeof window === "undefined") return () => {};

  const mq = window.matchMedia(`(max-width: ${MOBILE_MAX_WIDTH}px)`);
  onChange(mq.matches);

  const handler = (event) => onChange(event.matches);
  mq.addEventListener("change", handler);
  return () => mq.removeEventListener("change", handler);
}

const SWIPE_MIN_PX = 56;
const SWIPE_DOMINANCE = 1.35;
const SWIPE_LOCK_PX = 14;

/**
 * @returns {{ onStart: (e: TouchEvent) => void, onMove: (e: TouchEvent) => void, onEnd: (e: TouchEvent) => void, onCancel: () => void }}
 */
export function createPaneSwipe(onSwitch) {
  /** @type {{ x: number, y: number } | null} */
  let start = null;
  /** @type {"unknown" | "horizontal" | "vertical"} */
  let axis = "unknown";

  return {
    onStart(event) {
      if (event.touches.length !== 1) return;
      start = { x: event.touches[0].clientX, y: event.touches[0].clientY };
      axis = "unknown";
    },
    onMove(event) {
      if (!start || event.touches.length !== 1) return;
      const dx = event.touches[0].clientX - start.x;
      const dy = event.touches[0].clientY - start.y;
      if (axis === "unknown") {
        if (Math.abs(dx) < SWIPE_LOCK_PX && Math.abs(dy) < SWIPE_LOCK_PX) return;
        axis = Math.abs(dx) >= Math.abs(dy) * SWIPE_DOMINANCE ? "horizontal" : "vertical";
      }
      if (axis === "horizontal") event.preventDefault();
    },
    onEnd(event) {
      if (axis !== "horizontal") {
        start = null;
        axis = "unknown";
        return;
      }
      const delta = swipeDirectionFromTouch(event, start);
      start = null;
      axis = "unknown";
      if (delta) onSwitch(delta);
    },
    onCancel() {
      start = null;
      axis = "unknown";
    },
  };
}

/**
 * @param {TouchEvent} event
 * @param {{ x: number, y: number } | null} start
 * @returns {-1 | 0 | 1} -1 попередня, 1 наступна, 0 без дії
 */
export function swipeDirectionFromTouch(event, start) {
  if (!start || event.changedTouches.length !== 1) return 0;

  const touch = event.changedTouches[0];
  const dx = touch.clientX - start.x;
  const dy = touch.clientY - start.y;

  if (Math.abs(dx) < SWIPE_MIN_PX) return 0;
  if (Math.abs(dx) < Math.abs(dy) * SWIPE_DOMINANCE) return 0;

  return dx < 0 ? 1 : -1;
}
