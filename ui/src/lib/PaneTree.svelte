<script>
  import Self from "./PaneTree.svelte";
  import Pane from "./Pane.svelte";
  import ResizeHandle from "./ResizeHandle.svelte";
  import { workspace } from "./stores/workspace.svelte.js";

  let { node } = $props();

  let containerEl = $state(null);
  let drag = null;

  function startDrag(i) {
    if (!containerEl) return;
    drag = {
      i,
      rect: containerEl.getBoundingClientRect(),
      sizes: [...node.sizes],
    };
  }

  function onDrag(clientX, clientY) {
    if (!drag) return;
    const horizontal = node.dir === "h";
    const total = horizontal ? drag.rect.width : drag.rect.height;
    if (!total) return;
    const pos = horizontal ? clientX - drag.rect.left : clientY - drag.rect.top;
    const before = drag.sizes.slice(0, drag.i).reduce((a, b) => a + b, 0);
    const pair = drag.sizes[drag.i] + drag.sizes[drag.i + 1];
    let size = (pos / total) * 100 - before;
    size = Math.min(pair - 8, Math.max(8, size));
    node.sizes[drag.i] = size;
    node.sizes[drag.i + 1] = pair - size;
  }

  function endDrag() {
    drag = null;
    workspace.save();
  }

  function evenOut() {
    const even = 100 / node.children.length;
    node.sizes = node.children.map(() => even);
    workspace.save();
  }
</script>

{#if node.type === "leaf"}
  <Pane {node} />
{:else}
  <div class="tree" class:h={node.dir === "h"} class:v={node.dir === "v"} bind:this={containerEl}>
    {#each node.children as child, i (child.id)}
      {#if i > 0}
        <ResizeHandle
          direction={node.dir === "h" ? "col" : "row"}
          onDragStart={() => startDrag(i - 1)}
          {onDrag}
          onDragEnd={endDrag}
          onDoubleClick={evenOut}
        />
      {/if}
      <div
        class="slot"
        style="flex-basis: {node.sizes[i]}%"
      >
        <Self node={child} />
      </div>
    {/each}
  </div>
{/if}

<style>
  .tree {
    display: flex;
    height: 100%;
    width: 100%;
    min-width: 0;
    min-height: 0;
  }

  .tree.h {
    flex-direction: row;
  }

  .tree.v {
    flex-direction: column;
  }

  .slot {
    flex-grow: 0;
    flex-shrink: 1;
    min-width: 0;
    min-height: 0;
    display: flex;
  }

  .slot > :global(*) {
    flex: 1;
    min-width: 0;
    min-height: 0;
  }
</style>
