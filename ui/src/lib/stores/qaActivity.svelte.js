/** QA panel shared state — activity feed and run history. */

let activityEvents = $state([]);
let runHistory = $state([]);
let selectedRunItemId = $state(null);
let sseConnected = $state(false);

export const qaActivity = {
  get events() {
    return activityEvents;
  },
  get history() {
    return runHistory;
  },
  get selectedRunItemId() {
    return selectedRunItemId;
  },
  get sseConnected() {
    return sseConnected;
  },

  setEvents(events) {
    activityEvents = events ?? [];
  },

  prependEvent(event) {
    activityEvents = [event, ...activityEvents].slice(0, 80);
  },

  setHistory(items) {
    runHistory = items ?? [];
  },

  upsertHistoryItem(item) {
    const idx = runHistory.findIndex((h) => h.run_item_id === item.run_item_id);
    if (idx >= 0) {
      const next = [...runHistory];
      next[idx] = { ...next[idx], ...item };
      runHistory = next;
    } else {
      runHistory = [item, ...runHistory].slice(0, 50);
    }
  },

  selectRunItem(id) {
    selectedRunItemId = id;
  },

  setSseConnected(v) {
    sseConnected = v;
  },
};

export async function loadActivity(projectId = null) {
  const q = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
  const res = await fetch(`/api/qa/activity${q}`);
  if (!res.ok) return;
  const data = await res.json();
  qaActivity.setEvents(data.events ?? []);
}

export async function loadRunHistory(projectId = null, status = null) {
  const params = new URLSearchParams();
  if (projectId) params.set("project_id", projectId);
  if (status) params.set("status", status);
  params.set("limit", "50");
  const res = await fetch(`/api/qa/runs/history?${params}`);
  if (!res.ok) return;
  const data = await res.json();
  qaActivity.setHistory(data.items ?? []);
}
