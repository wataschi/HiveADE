from fastapi import APIRouter

router = APIRouter()


@router.get("/api/ping")
async def ping():
    return {"ok": True, "service": "hivespan-orchestrator"}
