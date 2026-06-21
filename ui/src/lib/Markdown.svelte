<script>
  import { marked } from "marked";
  import DOMPurify from "dompurify";

  let { text = "" } = $props();

  marked.setOptions({ gfm: true, breaks: true });

  // Зовнішні посилання відкриваємо в новій вкладці (без window.opener).
  // Внутрішні якорі (напр. #wikilink:...) лишаємо в поточній вкладці.
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A" && /^https?:/i.test(node.getAttribute("href") ?? "")) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    }
  });

  let html = $derived(
    DOMPurify.sanitize(marked.parse(text ?? ""), {
      USE_PROFILES: { html: true },
      FORBID_TAGS: ["style", "form", "button"],
    })
  );
</script>

<div class="md">{@html html}</div>

<style>
  .md {
    font-size: 0.85rem;
    line-height: 1.55;
    color: var(--text);
    overflow-wrap: anywhere;
  }
  .md :global(> :first-child) {
    margin-top: 0;
  }
  .md :global(> :last-child) {
    margin-bottom: 0;
  }
  .md :global(p) {
    margin: 0.4em 0;
  }
  .md :global(h1),
  .md :global(h2),
  .md :global(h3),
  .md :global(h4),
  .md :global(h5),
  .md :global(h6) {
    margin: 0.9em 0 0.35em;
    line-height: 1.3;
    color: var(--text);
  }
  .md :global(h1) {
    font-size: 1.2em;
    border-bottom: 1px solid var(--border);
    padding-bottom: 0.2em;
  }
  .md :global(h2) {
    font-size: 1.1em;
    border-bottom: 1px solid var(--border);
    padding-bottom: 0.15em;
  }
  .md :global(h3) {
    font-size: 1.02em;
  }
  .md :global(h4),
  .md :global(h5),
  .md :global(h6) {
    font-size: 0.95em;
  }
  .md :global(ul),
  .md :global(ol) {
    margin: 0.35em 0;
    padding-left: 1.4em;
  }
  .md :global(li) {
    margin: 0.18em 0;
  }
  .md :global(li > ul),
  .md :global(li > ol) {
    margin: 0.15em 0;
  }
  .md :global(code) {
    font-family: var(--font-mono);
    font-size: 0.92em;
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 0.08em 0.35em;
  }
  .md :global(pre) {
    margin: 0.5em 0;
    padding: 8px 10px;
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow-x: auto;
    white-space: pre;
    font-family: var(--font-mono);
    font-size: 0.8rem;
    line-height: 1.45;
  }
  .md :global(pre code) {
    background: transparent;
    border: none;
    padding: 0;
    font-size: inherit;
  }
  .md :global(table) {
    border-collapse: collapse;
    margin: 0.5em 0;
    width: 100%;
    display: block;
    overflow-x: auto;
    font-size: 0.8rem;
  }
  .md :global(th),
  .md :global(td) {
    border: 1px solid var(--border);
    padding: 4px 9px;
    text-align: left;
    vertical-align: top;
  }
  .md :global(th) {
    background: var(--bg-deep);
    font-weight: 600;
    white-space: nowrap;
  }
  .md :global(tr:nth-child(even) td) {
    background: color-mix(in srgb, var(--bg-deep) 50%, transparent);
  }
  .md :global(blockquote) {
    margin: 0.5em 0;
    padding: 2px 12px;
    border-left: 3px solid var(--accent-dim);
    color: var(--text-muted);
    background: color-mix(in srgb, var(--bg-deep) 60%, transparent);
    border-radius: 0 4px 4px 0;
  }
  .md :global(hr) {
    border: none;
    border-top: 1px solid var(--border);
    margin: 0.8em 0;
  }
  .md :global(a) {
    color: var(--accent);
    text-decoration: underline;
    text-underline-offset: 2px;
  }
  .md :global(img) {
    max-width: 100%;
    border-radius: 6px;
  }
  .md :global(strong) {
    color: var(--text);
    font-weight: 700;
  }
  .md :global(input[type="checkbox"]) {
    margin-right: 0.35em;
  }
</style>
