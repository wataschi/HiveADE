/** Перенести вузол у document.body (fixed-модалки не ловляться overflow/transform предків). */
export function portal(node) {
  document.body.appendChild(node);
  return {
    destroy() {
      node.remove();
    },
  };
}
