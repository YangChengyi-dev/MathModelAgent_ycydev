"""健康检查：Redis 连通性与各角色模型配置是否存在（不返回任何密钥）。"""

from urllib.parse import urlparse, urlunparse

from fastapi import APIRouter

from app.config.setting import settings
from app.services.redis_manager import redis_manager
from app.tools.vision import vision_configured
from app.utils.export_utils import get_export_formats

router = APIRouter()

# 与 /config 保持一致的模型角色；只暴露是否配置，不读取也不返回 Key 内容
MODEL_ROLES = ("COORDINATOR", "MODELER", "CODER", "WRITER", "DEFAULT")


def redact_url(url: str) -> str:
    """去掉 Redis URL 里的账号密码，避免健康检查泄露凭据"""
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return ""
    if not (parsed.username or parsed.password):
        return url or ""

    netloc = parsed.hostname or ""
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc))


def model_status(role: str) -> dict:
    """单个模型角色的配置情况：model 与 key 同时存在才算已配置"""
    model = (getattr(settings, f"{role}_MODEL", "") or "").strip()
    api_key = (getattr(settings, f"{role}_API_KEY", "") or "").strip()
    base_url = (getattr(settings, f"{role}_BASE_URL", "") or "").strip()
    return {
        "role": role.lower(),
        "model": model or None,
        "api_key_configured": bool(api_key),
        "base_url_configured": bool(base_url),
        "configured": bool(model and api_key),
    }


@router.get("/healthz")
async def healthz():
    """Redis 连通性与模型配置自检；任一缺失返回 degraded，但不返回 5xx"""
    redis_ok = await redis_manager.ping(settings.HEALTHZ_REDIS_TIMEOUT)
    models = [model_status(role) for role in MODEL_ROLES]
    models_ok = all(item["configured"] for item in models)

    return {
        "status": "ok" if redis_ok and models_ok else "degraded",
        "redis": {
            "ok": redis_ok,
            "url": redact_url(settings.REDIS_URL),
            "timeout_seconds": settings.HEALTHZ_REDIS_TIMEOUT,
        },
        "models": models,
        "vision": {
            "configured": vision_configured(),
            "model": (settings.VISION_MODEL or "").strip() or None,
        },
        "exports": {"formats": get_export_formats()},
    }
