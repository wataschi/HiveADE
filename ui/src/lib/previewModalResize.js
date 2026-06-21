/** Persisted size for artifact/server preview modals. */

export const PREVIEW_MODAL_W_KEY = "hiveade.preview.modalWidth";
export const PREVIEW_MODAL_H_KEY = "hiveade.preview.modalHeight";
export const DEFAULT_PREVIEW_W = 1120;
export const DEFAULT_PREVIEW_H = 720;

export function clampPreviewWidth(w) {
  if (typeof window === "undefined") return DEFAULT_PREVIEW_W;
  return Math.min(window.innerWidth * 0.96, Math.max(480, w));
}

export function clampPreviewHeight(h) {
  if (typeof window === "undefined") return DEFAULT_PREVIEW_H;
  return Math.min(window.innerHeight * 0.88, Math.max(320, h));
}

export function readPreviewModalSize() {
  if (typeof window === "undefined") {
    return { width: DEFAULT_PREVIEW_W, height: DEFAULT_PREVIEW_H };
  }
  const w = Number(localStorage.getItem(PREVIEW_MODAL_W_KEY));
  const h = Number(localStorage.getItem(PREVIEW_MODAL_H_KEY));
  return {
    width: clampPreviewWidth(Number.isFinite(w) && w > 0 ? w : DEFAULT_PREVIEW_W),
    height: clampPreviewHeight(Number.isFinite(h) && h > 0 ? h : DEFAULT_PREVIEW_H),
  };
}

export function savePreviewModalSize(width, height) {
  if (typeof window === "undefined") return;
  localStorage.setItem(PREVIEW_MODAL_W_KEY, String(Math.round(width)));
  localStorage.setItem(PREVIEW_MODAL_H_KEY, String(Math.round(height)));
}

export function resetPreviewModalSize() {
  if (typeof window === "undefined") return;
  localStorage.removeItem(PREVIEW_MODAL_W_KEY);
  localStorage.removeItem(PREVIEW_MODAL_H_KEY);
}
