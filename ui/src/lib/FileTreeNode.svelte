<script>
  import Self from "./FileTreeNode.svelte";

  let {
    node,
    depth = 0,
    expanded = $bindable(new Set()),
    activePath = "",
    onOpen = () => {},
    onDelete = () => {},
    toggle = () => {},
  } = $props();

  const isDir = $derived(node.type === "dir");
  const isOpen = $derived(isDir && expanded.has(node.path));
  const isActive = $derived(!isDir && activePath === node.path);
</script>

{#if isDir}
  <div class="tree-row folder" style={`--depth:${depth}`}>
    <button
      type="button"
      class="tree-toggle"
      aria-expanded={isOpen}
      aria-label={isOpen ? `Згорнути ${node.name}` : `Розгорнути ${node.name}`}
      onclick={() => toggle(node.path)}
    >
      <span class="chev" class:open={isOpen}>▸</span>
    </button>
    <button type="button" class="tree-label folder-label" onclick={() => toggle(node.path)}>
      <span class="icon">📁</span>
      <span class="name">{node.name}</span>
    </button>
    <button
      type="button"
      class="tree-delete"
      title="Видалити папку"
      onclick={(e) => {
        e.stopPropagation();
        onDelete(node.path, true);
      }}
    >✕</button>
  </div>
  {#if isOpen && node.children?.length}
    {#each node.children as child (child.path)}
      <Self
        node={child}
        depth={depth + 1}
        bind:expanded
        {activePath}
        {onOpen}
        {onDelete}
        {toggle}
      />
    {/each}
  {/if}
{:else}
  <div class="tree-row file" class:active={isActive} style={`--depth:${depth}`}>
    <span class="tree-spacer" aria-hidden="true"></span>
    <button
      type="button"
      class="tree-label file-label"
      onclick={() => onOpen(node.path)}
      title={node.path}
    >
      <span class="icon">{node.name.endsWith(".md") ? "📝" : node.name.endsWith(".json") ? "{}" : "📄"}</span>
      <span class="name">{node.name}</span>
    </button>
    <button
      type="button"
      class="tree-delete"
      title="Видалити файл"
      onclick={(e) => {
        e.stopPropagation();
        onDelete(node.path, false);
      }}
    >✕</button>
  </div>
{/if}

<style>
  .tree-row {
    display: flex;
    align-items: center;
    min-height: 26px;
    padding-right: 4px;
    padding-left: calc(var(--depth) * 14px + 4px);
  }

  .tree-row.folder:hover,
  .tree-row.file:hover {
    background: var(--bg-elevated);
  }

  .tree-row.file.active {
    background: color-mix(in srgb, var(--accent) 12%, var(--bg-elevated));
  }

  .tree-row.file.active .name {
    color: var(--accent);
  }

  .tree-toggle,
  .tree-spacer {
    width: 18px;
    flex-shrink: 0;
    display: grid;
    place-items: center;
  }

  .tree-toggle {
    border: none;
    background: transparent;
    padding: 0;
    cursor: pointer;
    color: var(--text-muted);
  }

  .chev {
    display: inline-block;
    font-size: 0.62rem;
    transition: transform 0.15s ease;
  }

  .chev.open {
    transform: rotate(90deg);
  }

  .tree-label {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 6px;
    border: none;
    background: transparent;
    text-align: left;
    padding: 4px 2px;
    cursor: pointer;
    color: var(--text);
    font-size: 0.74rem;
    font-family: var(--font-mono, monospace);
  }

  .folder-label {
    font-weight: 500;
    color: var(--text-muted);
  }

  .icon {
    flex-shrink: 0;
    font-size: 0.72rem;
    opacity: 0.85;
  }

  .name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .tree-delete {
    border: none;
    background: transparent;
    padding: 2px 6px;
    font-size: 0.62rem;
    color: var(--text-muted);
    opacity: 0;
    cursor: pointer;
    flex-shrink: 0;
  }

  .tree-row.file:hover .tree-delete,
  .tree-row.folder:hover .tree-delete {
    opacity: 1;
  }

  .tree-delete:hover {
    color: var(--danger);
  }
</style>
