/**
 * Єдиний активний превʼю додатку в чаті: нова версія замінює попередню,
 * modалки закриваються, dev-сервер зупиняється.
 */
import { ARTIFACT_PREVIEW_TOOLS, parseArtifactToolResult } from "../artifactPreview.js";
import { markServerStopped, parseServerToolResult, stopManagedServer } from "../appPreview.js";

/** Чи це запит «зупини процеси / сервери / додаток». */
export function isStopPreviewsMessage(text) {
  return /(?:^|\s)(?:зупини|stop|halt|kill)\s*(?:усі|всі|all|все|everything)?\s*(?:процес|процеси|сервер|сервери|server|servers|process|processes|додаток|додатки|app|apps|preview|previews)?/i.test(
    String(text ?? ""),
  );
}

class PreviewSessionStore {
  /** @type {{ kind: "artifact" | "server", appId?: string, url: string, title?: string, serverId?: string } | null} */
  current = $state(null);
  /** app_id зняті з превʼю (після «зупини процеси»). */
  retiredAppIds = $state([]);
  /** Інкремент для закриття модалок при supersede/retire. */
  generation = $state(0);

  isArtifactRetired(appId) {
    return appId ? this.retiredAppIds.includes(appId) : false;
  }

  async #deleteRemoteArtifact(appId) {
    if (!appId) return;
    try {
      await fetch(`/api/sandbox/artifact/${encodeURIComponent(appId)}`, {
        method: "DELETE",
        credentials: "include",
      });
    } catch {
      /* ignore */
    }
  }

  async retireArtifact(appId, { deleteRemote = true } = {}) {
    if (!appId || this.isArtifactRetired(appId)) {
      if (this.current?.kind === "artifact" && this.current.appId === appId) {
        this.current = null;
        this.generation += 1;
      }
      return;
    }
    this.retiredAppIds = [...this.retiredAppIds, appId];
    if (this.current?.kind === "artifact" && this.current.appId === appId) {
      this.current = null;
    }
    if (deleteRemote) await this.#deleteRemoteArtifact(appId);
    this.generation += 1;
  }

  /** Зупинити всі artifact/server превʼю в чаті. */
  async retireAllFromChat(messages, { deleteRemote = true } = {}) {
    const appIds = new Set();
    for (const m of messages ?? []) {
      if (
        m?.role !== "tool" ||
        !ARTIFACT_PREVIEW_TOOLS.includes(m.tool) ||
        !m.done ||
        m.failed
      ) {
        continue;
      }
      const parsed = parseArtifactToolResult(m.result);
      if (parsed?.appId && parsed.previewReady) appIds.add(parsed.appId);
    }

    if (this.current?.kind === "server" && this.current.serverId) {
      try {
        await stopManagedServer(this.current.serverId);
      } catch {
        /* ignore */
      }
      markServerStopped(this.current.serverId);
    }

    for (const id of appIds) {
      await this.retireArtifact(id, { deleteRemote });
    }

    this.current = null;
    this.generation += 1;
  }

  async supersede(next) {
    const prev = this.current;
    if (next?.kind === "artifact" && next.appId) {
      this.retiredAppIds = this.retiredAppIds.filter((id) => id !== next.appId);
    }
    if (prev?.kind === "server" && prev.serverId) {
      const sameServer =
        next?.kind === "server" && next.serverId && next.serverId === prev.serverId;
      if (!sameServer) {
        try {
          await stopManagedServer(prev.serverId);
        } catch {
          /* ignore */
        }
        markServerStopped(prev.serverId);
      }
    }
    this.current = next;
    this.generation += 1;
  }

  /** Обробка tool_done з agent chat. */
  async onToolDone(tool, result, failed) {
    if (failed) return;
    if (ARTIFACT_PREVIEW_TOOLS.includes(tool)) {
      const parsed = parseArtifactToolResult(result);
      if (parsed?.url && parsed.previewReady) {
        await this.supersede({
          kind: "artifact",
          appId: parsed.appId,
          url: parsed.url,
          title: parsed.title,
          path: parsed.path,
          verified: parsed.verified,
          degraded: parsed.degraded,
        });
      }
      return;
    }
    if (tool === "start_server") {
      const parsed = parseServerToolResult(result);
      if (parsed?.url && parsed.serverId) {
        await this.supersede({
          kind: "server",
          url: parsed.url,
          title: parsed.title,
          serverId: parsed.serverId,
        });
      }
    }
    if (tool === "stop_server") {
      try {
        const obj = JSON.parse(String(result ?? "{}"));
        if (obj?.server_id) markServerStopped(String(obj.server_id));
      } catch {
        /* ignore */
      }
      if (this.current?.kind === "server") {
        this.current = null;
        this.generation += 1;
      }
    }
    if (tool === "stop_web_app") {
      try {
        const obj = JSON.parse(String(result ?? "{}"));
        if (obj?.app_id) await this.retireArtifact(String(obj.app_id), { deleteRemote: false });
      } catch {
        /* ignore */
      }
    }
  }

  isSuperseded(kind, id) {
    if (kind === "artifact" && id && this.isArtifactRetired(id)) return true;
    const cur = this.current;
    if (!cur) return kind === "artifact" && id ? this.isArtifactRetired(id) : false;
    if (kind === "artifact") return !(cur.kind === "artifact" && cur.appId === id);
    if (kind === "server") return !(cur.kind === "server" && cur.serverId === id);
    return true;
  }
}

export const previewSession = new PreviewSessionStore();
