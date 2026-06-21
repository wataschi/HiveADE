<script>
  import { onMount } from "svelte";
  import ResizeHandle from "./ResizeHandle.svelte";

  let {
    initialSize = 220,
    minSize = 120,
    maxRatio = 0.5,
    storageKey = "",
    first,
    second,
  } = $props();

  let containerEl = $state(null);
  let size = $state(220);

  function defaultSize() {
    return initialSize;
  }

  function clamp(w) {
    const max = containerEl ? containerEl.clientWidth * maxRatio : 640;
    return Math.min(max, Math.max(minSize, w));
  }

  onMount(() => {
    size = defaultSize();
    if (!storageKey) return;
    const raw = localStorage.getItem(storageKey);
    if (raw) size = clamp(Number(raw) || defaultSize());
  });

  function onDrag(clientX) {
    if (!containerEl) return;
    const rect = containerEl.getBoundingClientRect();
    size = clamp(clientX - rect.left);
  }

  function onDragEnd() {
    if (storageKey) localStorage.setItem(storageKey, String(Math.round(size)));
  }

  function reset() {
    size = defaultSize();
    if (storageKey) localStorage.removeItem(storageKey);
  }
</script>

<div class="rsplit" bind:this={containerEl}>
  <div class="rsplit-first" style:width="{size}px">
    {@render first()}
  </div>
  <ResizeHandle direction="col" {onDrag} {onDragEnd} onDoubleClick={reset} />
  <div class="rsplit-second">
    {@render second()}
  </div>
</div>

<style>
  .rsplit {
    display: flex;
    flex: 1;
    min-height: 0;
    min-width: 0;
  }

  .rsplit-first {
    flex-shrink: 0;
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .rsplit-first > :global(*) {
    flex: 1;
    min-height: 0;
    min-width: 0;
  }

  .rsplit-second {
    flex: 1;
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .rsplit-second > :global(*) {
    flex: 1;
    min-height: 0;
    min-width: 0;
  }
</style>
