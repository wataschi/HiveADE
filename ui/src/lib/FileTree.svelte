<script>
  import Self from "./FileTreeNode.svelte";

  let {
    nodes = [],
    expanded = $bindable(new Set()),
    activePath = "",
    onOpen = () => {},
    onDelete = () => {},
    depth = 0,
  } = $props();

  function toggle(path) {
    const next = new Set(expanded);
    if (next.has(path)) next.delete(path);
    else next.add(path);
    expanded = next;
  }
</script>

{#each nodes as node (node.path)}
  <Self
    {node}
    {depth}
    bind:expanded
    {activePath}
    {onOpen}
    {onDelete}
    {toggle}
  />
{/each}
