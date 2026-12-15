"""视觉模型单图摘要：Qwen-VL（DashScope OpenAI 兼容模式）经 litellm 调用。

成本控制：
- 只有 `VISION_MODEL` 与 `VISION_API_KEY` 同时非空才调用，否则回退「人工图片说明」；
- 同一张图按 sha256 去重，进程内缓存命中不重复调用；
- 单任务最多调用 `VISION_MAX_IMAGES` 张，失败按 `VISION_MAX_RETRIES` 重试；
- 调用失败只记状态与告警，不阻断任务。
"""

import base64
import hashlib
import json
import os

from litellm import acompletion

from app.config.setting import settings
from app.utils.log_util import logger

VISION_STATUS_SUCCESS = "success"
VISION_STATUS_FAILED = "failed"
VISION_STATUS_UNCONFIGURED = "unconfigured"
VISION_STATUS_SKIPPED = "skipped"

VISION_MODEL_DEFAULT = "qwen-vl-plus"

# 进程内摘要缓存上限，避免同一图片在「解析预览 → 提交任务」两次请求里重复调用
MAX_CACHED_SUMMARIES = 256

_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}

_SUMMARY_PROMPT = """你是数学建模竞赛题目的图片解析器。请阅读这张来自题目的图片，
只输出一个 JSON 对象，不要输出解释、不要使用 Markdown 代码块。字段要求：

{
  "image_type": "折线图/柱状图/散点图/饼图/表格截图/公式截图/示意图/地图/自然图像/其他",
  "axes": "坐标轴与量纲，例如 横轴：年份(2019-2023)；纵轴：销量(吨)；无坐标轴写 none",
  "data_points": ["可直接读出的关键数据或趋势，例如 2023 年约 1200 吨"],
  "text": ["图中的关键文字，例如 图1 销量趋势；数据来源：国家统计局"],
  "formulas": ["图中的数学符号或公式（LaTeX），没有则为空列表"],
  "notes": "不确定或建模时需要注意的点"
}

只描述图片中真实存在的信息；不确定的字段写空字符串或空列表，不要编造数据。"""

_CACHE: dict[tuple[str, str], dict] = {}


def vision_configured() -> bool:
    """模型与 API Key 同时存在才算配置了视觉模型"""
    model = (settings.VISION_MODEL or "").strip()
    api_key = (settings.VISION_API_KEY or "").strip()
    return bool(model and api_key)


def content_hash(content: bytes) -> str:
    """按图片内容做去重键（与文件名、来源无关）"""
    return hashlib.sha256(content).hexdigest()


def reset_cache() -> None:
    """清空进程内摘要缓存（测试与调试用）"""
    _CACHE.clear()


def _litellm_model(model: str) -> str:
    """DashScope 走 OpenAI 兼容模式，无 provider 前缀时补 openai/ 供 litellm 路由"""
    return model if "/" in model else f"openai/{model}"


def _data_url(content: bytes, suffix: str) -> str:
    mime = _MIME_BY_SUFFIX.get(suffix.lower(), "image/png")
    encoded = base64.b64encode(content).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _response_text(response) -> str:
    """兼容 content 为字符串或分段列表两种返回形态"""
    message = response.choices[0].message
    content = getattr(message, "content", "")
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(item.get("text") or "")
            else:
                parts.append(getattr(item, "text", "") or "")
        return "".join(parts)
    return content or ""


def parse_summary(text: str) -> dict:
    """解析模型返回的 JSON 摘要；容忍 ```json 包裹与前后噪声，失败返回空字典"""
    if not text:
        return {}
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lstrip().lower().startswith("json"):
            cleaned = cleaned.lstrip()[4:]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    summary: dict = {}
    for key in ("image_type", "axes", "notes"):
        value = data.get(key)
        summary[key] = str(value).strip() if isinstance(value, (str, int, float)) else ""
    for key in ("data_points", "text", "formulas"):
        value = data.get(key)
        if isinstance(value, str):
            summary[key] = [value.strip()] if value.strip() else []
        elif isinstance(value, list):
            summary[key] = [str(item).strip() for item in value if str(item).strip()]
        else:
            summary[key] = []
    return summary


def summary_to_text(summary: dict) -> str:
    """把结构化摘要拼成可直接注入 prompt 的文本"""
    if not summary:
        return ""
    labels = (
        ("image_type", "图类型"),
        ("axes", "坐标轴"),
        ("data_points", "数据要点"),
        ("text", "关键文字"),
        ("formulas", "数学符号"),
        ("notes", "补充"),
    )
    lines: list[str] = []
    for key, label in labels:
        value = summary.get(key)
        if isinstance(value, list):
            value = "；".join(item for item in value if item)
        if not value:
            continue
        lines.append(f"- {label}：{value}")
    return "\n".join(lines)


def _result(
    status: str,
    model: str = "",
    summary: dict | None = None,
    error: str | None = None,
) -> dict:
    summary = summary or {}
    return {
        "vision_status": status,
        "vision_model": model or None,
        "vision_summary": summary,
        "vision_summary_text": summary_to_text(summary),
        "vision_error": error,
    }


async def describe_image(
    content: bytes,
    suffix: str,
    *,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
) -> dict:
    """对单张图片调用一次视觉模型，返回结构化摘要；异常不抛出"""
    model = (model if model is not None else settings.VISION_MODEL or "").strip()
    api_key = (api_key if api_key is not None else settings.VISION_API_KEY or "").strip()
    base_url = (base_url if base_url is not None else settings.VISION_BASE_URL or "").strip()

    if not model or not api_key:
        return _result(VISION_STATUS_UNCONFIGURED)

    cache_key = (model, content_hash(content))
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": _SUMMARY_PROMPT},
                {"type": "image_url", "image_url": {"url": _data_url(content, suffix)}},
            ],
        }
    ]
    kwargs = {
        "model": _litellm_model(model),
        "api_key": api_key,
        "messages": messages,
        "stream": False,
        "temperature": 0,
        "max_tokens": 1024,
        "timeout": settings.VISION_TIMEOUT,
    }
    if base_url:
        kwargs["base_url"] = base_url

    attempts = max(1, int(settings.VISION_MAX_RETRIES) + 1)
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            response = await acompletion(**kwargs)
            summary = parse_summary(_response_text(response))
            if not summary:
                raise ValueError("视觉模型返回内容无法解析为 JSON 摘要")
            result = _result(VISION_STATUS_SUCCESS, model, summary)
            _CACHE[cache_key] = result
            if len(_CACHE) > MAX_CACHED_SUMMARIES:
                _CACHE.pop(next(iter(_CACHE)))
            return dict(result)
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
            logger.warning(f"视觉模型调用失败（第 {attempt}/{attempts} 次）: {last_error}")

    return _result(VISION_STATUS_FAILED, model, error=last_error)


async def annotate_attachments(attachments: list[dict], work_dir: str) -> list[str]:
    """给图片附件补视觉摘要，写回附件元数据（由调用方负责落盘）

    已有用户图片说明的图片不再调用视觉模型，避免无效花费。
    """
    if not vision_configured():
        for item in attachments:
            if item.get("kind") == "image":
                item.setdefault("vision_status", VISION_STATUS_UNCONFIGURED)
        return []

    max_images = max(0, int(settings.VISION_MAX_IMAGES))
    used = 0
    skipped_by_limit = False
    warnings: list[str] = []
    by_hash: dict[str, dict] = {}

    for item in attachments:
        if item.get("kind") != "image":
            continue
        if item.get("status") != "parsed":
            continue
        if (item.get("description") or "").strip():
            item["vision_status"] = VISION_STATUS_SKIPPED
            item["vision_summary_text"] = item.get("vision_summary_text") or ""
            continue

        path = os.path.join(work_dir, item.get("filename", ""))
        try:
            with open(path, "rb") as f:
                content = f.read()
        except OSError as e:
            item["vision_status"] = VISION_STATUS_FAILED
            item["vision_error"] = str(e)
            warnings.append(f"图片 {item.get('filename')} 读取失败，未生成视觉摘要：{e}")
            continue

        digest = item.get("content_hash") or content_hash(content)
        item["content_hash"] = digest
        if digest in by_hash:
            item.update(by_hash[digest])
            continue

        if used >= max_images:
            item["vision_status"] = VISION_STATUS_SKIPPED
            item["vision_error"] = f"超过单任务图片上限 {max_images}"
            skipped_by_limit = True
            continue

        used += 1
        result = await describe_image(content, item.get("suffix", ".png"))
        item.update(result)
        by_hash[digest] = dict(result)
        if result["vision_status"] == VISION_STATUS_FAILED:
            warnings.append(
                f"图片 {item.get('filename')} 视觉解析失败：{result.get('vision_error')}，"
                "已回退为人工图片说明"
            )

    if skipped_by_limit:
        warnings.append(
            f"单任务图片数超过 VISION_MAX_IMAGES={max_images}，超出部分未调用视觉模型，"
            "请补充图片说明"
        )
    return warnings
