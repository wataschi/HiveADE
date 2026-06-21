from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="{{title}}")

dist = Path(__file__).parent / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=str(dist), html=True), name="static")


@app.get("/api/health")
def health():
    return {"ok": True, "app": "{{app_id}}"}
