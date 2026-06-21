<script>
  let {
    direction = "col",
    onDragStart = () => {},
    onDrag = () => {},
    onDragEnd = () => {},
    onDoubleClick = () => {},
  } = $props();

  let active = $state(false);

  function handlePointerDown(event) {
    event.preventDefault();
    active = true;
    document.body.classList.add("is-resizing");
    document.body.dataset.resizeDir = direction;
    onDragStart();

    function handlePointerMove(ev) {
      onDrag(ev.clientX, ev.clientY);
    }

    function handlePointerUp() {
      active = false;
      document.body.classList.remove("is-resizing");
      delete document.body.dataset.resizeDir;
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      onDragEnd();
    }

    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", handlePointerUp);
  }
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
  class="handle"
  class:col={direction === "col"}
  class:row={direction === "row"}
  class:active
  onpointerdown={handlePointerDown}
  ondblclick={onDoubleClick}
  role="separator"
  aria-orientation={direction === "col" ? "vertical" : "horizontal"}
  aria-label={direction === "col" ? "Змінити ширину" : "Змінити висоту"}
></div>

<style>
  .handle {
    flex-shrink: 0;
    position: relative;
    z-index: 2;
    touch-action: none;
  }

  .handle.col {
    width: 8px;
    margin: 0 -1px;
    cursor: col-resize;
  }

  .handle.row {
    height: 8px;
    margin: -1px 0;
    cursor: row-resize;
  }

  .handle::after {
    content: "";
    position: absolute;
    border-radius: 999px;
    background: var(--border);
    transition: background 0.15s, box-shadow 0.15s;
  }

  .handle.col::after {
    left: 50%;
    top: 50%;
    width: 2px;
    height: 32px;
    transform: translate(-50%, -50%);
  }

  .handle.row::after {
    left: 50%;
    top: 50%;
    width: 32px;
    height: 2px;
    transform: translate(-50%, -50%);
  }

  .handle:hover::after,
  .handle.active::after {
    background: var(--accent-dim);
    box-shadow: 0 0 8px rgba(52, 211, 153, 0.35);
  }

  .handle.active.col {
    background: rgba(52, 211, 153, 0.08);
  }

  .handle.active.row {
    background: rgba(52, 211, 153, 0.08);
  }
</style>
