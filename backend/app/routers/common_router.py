from fastapi import APIRouter
from app.config.setting import settings
from app.utils.common_utils import get_config_template
from app.schemas.enums import CompTemplate

router = APIRouter()


@router.get("/")
async def root():
    return {"message": "Hello World"}


@router.get("/config")
async def config():
    # 只返回实际生效的非敏感配置，不返回任何 API Key
    return {
        "environment": settings.ENV,
        "models": {
            "coordinator": {
                "model": settings.COORDINATOR_MODEL,
                "base_url": settings.COORDINATOR_BASE_URL,
            },
            "modeler": {
                "model": settings.MODELER_MODEL,
                "base_url": settings.MODELER_BASE_URL,
            },
            "coder": {
                "model": settings.CODER_MODEL,
                "base_url": settings.CODER_BASE_URL,
            },
            "writer": {
                "model": settings.WRITER_MODEL,
                "base_url": settings.WRITER_BASE_URL,
            },
            "default": {
                "model": settings.DEFAULT_MODEL,
                "base_url": settings.DEFAULT_BASE_URL,
            },
        },
        "max_chat_turns": settings.MAX_CHAT_TURNS,
        "max_retries": settings.MAX_RETRIES,
        "cors_allow_origins": settings.CORS_ALLOW_ORIGINS,
    }


@router.get("/writer_seque")
async def get_writer_seque():
    # 返回论文顺序
    config_template: dict = get_config_template(CompTemplate.CHINA)
    return list(config_template.keys())


@router.get("/track")
async def track(task_id: str):
    # 获取任务的token使用情况

    pass
