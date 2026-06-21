from fastapi import APIRouter

from app.llm.probe import probe_llm

router = APIRouter()


@router.get("/status")
async def llm_status():
    return await probe_llm()
