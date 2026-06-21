"""In-memory + file artifact store for render_web_app HTML previews."""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from app.config import settings

_APP_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_TTL_SECONDS = 86_400
_ARTIFACT_CSP = (
    "default-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://cdn.tailwindcss.com; "
    "script-src 'unsafe-inline' 'unsafe-eval' 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://cdn.tailwindcss.com; "
    "style-src 'unsafe-inline' 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://cdn.tailwindcss.com; "
    "img-src 'self' data: https:; font-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com data:; "
    "connect-src 'self' https:; frame-ancestors 'self'"
)
_ERROR_BRIDGE = """<script>
(function(){
  function report(msg){
    try { parent.postMessage({type:'artifact-error', message:String(msg||'unknown error')}, '*'); } catch(e) {}
  }
  window.addEventListener('error', function(ev){ report(ev.message); });
  window.addEventListener('unhandledrejection', function(ev){ report(ev.reason); });
})();
</script>"""


@dataclass
class StoredArtifact:
    app_id: str
    html: str
    title: str
    created_at: float


class ArtifactStore:
    def __init__(self) -> None:
        self._lock = Lock()
        self._items: dict[str, StoredArtifact] = {}
        self._session_app: dict[str, str] = {}
        self._dir = Path(settings.hiveade_db).parent / "artifacts"
        self._dir.mkdir(parents=True, exist_ok=True)

    def _purge_expired(self) -> None:
        now = time.time()
        expired = [k for k, v in self._items.items() if now - v.created_at > _TTL_SECONDS]
        for key in expired:
            self._delete(key)

    def _delete(self, app_id: str) -> None:
        self._items.pop(app_id, None)
        (self._dir / f"{app_id}.html").unlink(missing_ok=True)
        for session_id, stored in list(self._session_app.items()):
            if stored == app_id:
                self._session_app.pop(session_id, None)

    def _wrap_html(self, html: str, title: str) -> str:
        body = html.strip()
        if not body.lower().startswith("<!doctype") and not body.lower().startswith("<html"):
            body = f"<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{title}</title></head><body>{body}</body></html>"
        if _ERROR_BRIDGE not in body:
            if "</body>" in body.lower():
                body = re.sub(r"(?i)</body>", _ERROR_BRIDGE + "</body>", body, count=1)
            else:
                body = body + _ERROR_BRIDGE
        return body

    def put(
        self,
        html: str,
        *,
        app_id: str | None = None,
        title: str = "",
        session_id: str | None = None,
    ) -> tuple[StoredArtifact, bool]:
        """Зберегти HTML. Повертає (artifact, replaced).

        app_id — стабільний URL для виправлень; session_id — один слот на чат-сесію.
        """
        logical = (app_id or "").strip()
        if logical and not _APP_ID_RE.match(logical):
            raise ValueError(f"invalid app_id: {logical}")

        sid = (session_id or "").strip()
        replaced = False

        with self._lock:
            self._purge_expired()

            if logical:
                storage_id = logical
                replaced = storage_id in self._items
            elif sid:
                prev = self._session_app.get(sid)
                storage_id = prev or uuid.uuid4().hex[:12]
                replaced = prev is not None
                if prev and prev != storage_id:
                    self._delete(prev)
                self._session_app[sid] = storage_id
            else:
                storage_id = uuid.uuid4().hex[:12]

            if sid and logical:
                prev_session = self._session_app.get(sid)
                if prev_session and prev_session != storage_id:
                    self._delete(prev_session)
                self._session_app[sid] = storage_id

            safe_title = (title or logical or "Artifact").strip()[:120] or "Artifact"
            wrapped = self._wrap_html(html, safe_title)
            item = StoredArtifact(
                app_id=storage_id,
                html=wrapped,
                title=safe_title,
                created_at=time.time(),
            )
            self._items[storage_id] = item
            (self._dir / f"{storage_id}.html").write_text(wrapped, encoding="utf-8")
            return item, replaced

    def get(self, app_id: str) -> StoredArtifact | None:
        with self._lock:
            self._purge_expired()
            item = self._items.get(app_id)
            if item is not None:
                return item
        path = self._dir / f"{app_id}.html"
        if not path.is_file():
            return None
        html = path.read_text(encoding="utf-8", errors="replace")
        item = StoredArtifact(app_id=app_id, html=html, title="", created_at=path.stat().st_mtime)
        with self._lock:
            self._items[app_id] = item
        return item

    def delete(self, app_id: str) -> bool:
        """Видалити artifact (зупинка превʼю / «зупини процеси»)."""
        with self._lock:
            if app_id not in self._items and not (self._dir / f"{app_id}.html").is_file():
                return False
            self._delete(app_id)
            return True

    def list_active(self) -> list[dict]:
        """Активні HTML artifact (ігри/додатки через render_web_app)."""
        with self._lock:
            self._purge_expired()
            now = time.time()
            for path in self._dir.glob("*.html"):
                app_id = path.stem
                if app_id in self._items:
                    continue
                mtime = path.stat().st_mtime
                if now - mtime > _TTL_SECONDS:
                    path.unlink(missing_ok=True)
                    continue
                html = path.read_text(encoding="utf-8", errors="replace")
                self._items[app_id] = StoredArtifact(
                    app_id=app_id,
                    html=html,
                    title="",
                    created_at=mtime,
                )
            items: list[dict] = []
            for item in self._items.values():
                age = now - item.created_at
                if age > _TTL_SECONDS:
                    continue
                items.append(
                    {
                        "kind": "artifact",
                        "app_id": item.app_id,
                        "title": item.title or item.app_id,
                        "url": artifact_public_url(item.app_id),
                        "created_at": item.created_at,
                        "uptime_s": int(age),
                        "running": True,
                    }
                )
            items.sort(key=lambda x: x["created_at"], reverse=True)
            return items


artifact_store = ArtifactStore()


def artifact_public_url(app_id: str) -> str:
    """Завжди відносний URL — iframe в UI завантажує з того ж origin (з cookies)."""
    return f"/api/sandbox/artifact/{app_id}/"


ARTIFACT_TOOLS = frozenset({"render_web_app", "patch_web_app", "stop_web_app"})


def _artifact_result(item: StoredArtifact, *, replaced: bool, patched: bool = False) -> str:
    url = artifact_public_url(item.app_id)
    return json.dumps(
        {
            "app_id": item.app_id,
            "url": url,
            "title": item.title,
            "replaced": replaced,
            "patched": patched,
        },
        ensure_ascii=False,
    )


def execute_artifact_tool(
    tool_name: str,
    args: dict,
    *,
    session_id: str | None = None,
) -> str:
    if tool_name == "patch_web_app":
        app_id = str(args.get("app_id", "")).strip()
        search = str(args.get("search", ""))
        replace = str(args.get("replace", ""))
        if not app_id:
            return json.dumps({"error": "app_id is required for patch_web_app"}, ensure_ascii=False)
        if not search:
            return json.dumps({"error": "search block is empty"}, ensure_ascii=False)
        item = artifact_store.get(app_id)
        if item is None:
            return json.dumps({"error": f"unknown app_id: {app_id}"}, ensure_ascii=False)
        count = item.html.count(search)
        if count == 0:
            return json.dumps({"error": "search block not found in artifact HTML"}, ensure_ascii=False)
        if count > 1:
            return json.dumps(
                {"error": f"search block is ambiguous ({count} matches); add more context"},
                ensure_ascii=False,
            )
        new_html = item.html.replace(search, replace, 1)
        try:
            patched_item, _replaced = artifact_store.put(
                new_html,
                app_id=app_id,
                title=str(args.get("title", "")).strip() or item.title,
                session_id=session_id,
            )
        except ValueError as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        return _artifact_result(patched_item, replaced=True, patched=True)

    if tool_name == "stop_web_app":
        app_id = str(args.get("app_id", "")).strip()
        if not app_id:
            return json.dumps({"error": "app_id is required for stop_web_app"}, ensure_ascii=False)
        if artifact_store.delete(app_id):
            return json.dumps({"app_id": app_id, "stopped": True, "kind": "artifact"}, ensure_ascii=False)
        return json.dumps({"error": f"unknown app_id: {app_id}"}, ensure_ascii=False)

    if tool_name != "render_web_app":
        return json.dumps({"error": f"unknown artifact tool: {tool_name}"}, ensure_ascii=False)
    html = str(args.get("html", ""))
    if not html.strip():
        return json.dumps({"error": "html is required"}, ensure_ascii=False)
    if len(html) > 500_000:
        return json.dumps({"error": "html exceeds 500000 chars"}, ensure_ascii=False)
    app_id = str(args.get("app_id", "")).strip() or None
    title = str(args.get("title", "")).strip()
    try:
        item, replaced = artifact_store.put(
            html,
            app_id=app_id,
            title=title,
            session_id=session_id,
        )
    except ValueError as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    url = artifact_public_url(item.app_id)
    return _artifact_result(item, replaced=replaced)


def artifact_csp_header() -> str:
    return _ARTIFACT_CSP
