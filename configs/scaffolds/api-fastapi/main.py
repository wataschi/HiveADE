from fastapi import FastAPI

app = FastAPI(title="{{title}}")


@app.get("/health")
def health():
    return {"ok": True, "app": "{{app_id}}"}
