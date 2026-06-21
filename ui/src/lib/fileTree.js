/** Build nested tree from flat workspace file paths. */

const SKIP_DIRS = new Set(["__pycache__", "node_modules", ".git"]);

/**
 * @param {Array<string | { path: string }>} files
 * @returns {import('./fileTree.js').TreeNode[]}
 */
export function buildFileTree(files) {
  /** @type {Map<string, import('./fileTree.js').TreeNode>} */
  const root = new Map();

  for (const entry of files) {
    const full = typeof entry === "string" ? entry : entry?.path;
    if (!full) continue;
    const parts = full.split("/").filter(Boolean);
    if (parts.some((p) => p.startsWith(".") || SKIP_DIRS.has(p))) continue;
    if (full.endsWith(".pyc")) continue;

    /** @type {Map<string, import('./fileTree.js').TreeNode>} */
    let level = root;

    for (let i = 0; i < parts.length; i++) {
      const name = parts[i];
      const isFile = i === parts.length - 1;
      const nodePath = parts.slice(0, i + 1).join("/");

      if (!level.has(name)) {
        level.set(name, {
          name,
          path: nodePath,
          type: isFile ? "file" : "dir",
          children: isFile ? null : new Map(),
        });
      }

      const node = level.get(name);
      if (!isFile && node?.children) level = node.children;
    }
  }

  return sortNodes(root);
}

/**
 * @typedef {{ name: string, path: string, type: 'file' | 'dir', children: TreeNode[] | null }} TreeNode
 */

/** @param {Map<string, TreeNode>} map */
function sortNodes(map) {
  return [...map.values()]
    .sort((a, b) => {
      if (a.type !== b.type) return a.type === "dir" ? -1 : 1;
      return a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
    })
    .map((node) => ({
      ...node,
      children: node.children ? sortNodes(node.children) : null,
    }));
}

export const EXPANDED_STORAGE_KEY = "hiveade.editor.expandedFolders";

/** @returns {Set<string>} */
export function loadExpandedFolders() {
  if (typeof localStorage === "undefined") return new Set();
  try {
    const raw = localStorage.getItem(EXPANDED_STORAGE_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(arr) ? arr : []);
  } catch {
    return new Set();
  }
}

/** @param {Set<string>} expanded */
export function saveExpandedFolders(expanded) {
  if (typeof localStorage === "undefined") return;
  localStorage.setItem(EXPANDED_STORAGE_KEY, JSON.stringify([...expanded]));
}

/** @param {string} filePath @param {Set<string>} expanded */
export function expandParents(filePath, expanded) {
  const parts = filePath.split("/").filter(Boolean);
  const next = new Set(expanded);
  let prefix = "";
  for (let i = 0; i < parts.length - 1; i++) {
    prefix = prefix ? `${prefix}/${parts[i]}` : parts[i];
    next.add(prefix);
  }
  return next;
}

/** Default: expand top-level folders on first visit. */
export function defaultExpandedForTree(nodes) {
  const set = new Set();
  for (const n of nodes) {
    if (n.type === "dir") set.add(n.path);
  }
  return set;
}
