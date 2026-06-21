<script>
  import { TEMPLATES, workspace } from "./stores/workspace.svelte.js";
  import { ui } from "./stores/ui.svelte.js";

  function pick(templateId) {
    workspace.newTab(templateId);
    ui.closeTemplateModal();
  }

  function onKeydown(e) {
    if (e.key === "Escape") ui.closeTemplateModal();
  }
</script>

<svelte:window onkeydown={ui.templateModalOpen ? onKeydown : undefined} />

{#if ui.templateModalOpen}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="backdrop" onclick={() => ui.closeTemplateModal()}>
    <div class="modal" role="dialog" tabindex="-1" aria-label="Шаблон робочого простору" onclick={(e) => e.stopPropagation()}>
      <h2>Нова вкладка — оберіть шаблон</h2>
      <div class="grid">
        {#each TEMPLATES as tpl (tpl.id)}
          <button type="button" class="card" onclick={() => pick(tpl.id)}>
            <span class="name">{tpl.name}</span>
            <span class="desc">{tpl.desc}</span>
          </button>
        {/each}
      </div>
    </div>
  </div>
{/if}

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 100;
    background: rgba(0, 0, 0, 0.55);
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .modal {
    width: min(640px, 92vw);
    max-height: 80vh;
    overflow-y: auto;
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px;
    box-shadow: 0 18px 60px rgba(0, 0, 0, 0.5);
  }

  h2 {
    margin: 0 0 14px;
    font-size: 0.95rem;
    color: var(--accent);
  }

  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
    gap: 10px;
  }

  .card {
    display: flex;
    flex-direction: column;
    gap: 4px;
    align-items: flex-start;
    text-align: left;
    padding: 12px;
    border-radius: 8px;
    background: var(--bg-deep);
  }

  .card:hover {
    border-color: var(--accent-dim);
  }

  .name {
    font-weight: 700;
    font-size: 0.85rem;
  }

  .desc {
    font-size: 0.7rem;
    color: var(--text-muted);
  }
</style>
