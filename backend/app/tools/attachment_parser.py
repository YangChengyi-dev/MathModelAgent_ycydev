"""附件解析：题目附件（文本类 / 图片类）的抽取、登记与启发式分类。

本轮不接入视觉模型：
- 文本类附件（pdf / docx / md / txt）抽取正文，进入题目上下文；
- 图片类附件（png / jpg / jpeg）落盘到任务目录，登记元数据并做启发式分类，
  分类结果供后续决定走 tikz（图表）还是视觉模型（自然图像）；
- 图片内容本身不进入链路，需要用户提供「图片文字描述」通道。

解析失败只记状态与告警，不阻断任务。
"""

import io
import json
import os
import zipfile
import xml.etree.ElementTree as ET

from PIL import Image

from app.config.setting import settings
from app.utils.log_util import logger

TEXT_SUFFIXES = {".pdf", ".docx", ".md", ".txt"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}
SUPPORTED_SUFFIXES = TEXT_SUFFIXES | IMAGE_SUFFIXES

ATTACHMENTS_FILE = "attachments.json"

# 单个附件进入题目上下文的字符上限，避免附件把 prompt 撑爆
MAX_TEXT_CHARS = 20000
MAX_TOTAL_TEXT_CHARS = 30000
MAX_IMAGE_BYTES = 20 * 1024 * 1024

KIND_TEXT = "text"
KIND_IMAGE = "image"
KIND_DATA = "data"

STATUS_PARSED = "parsed"
STATUS_SAVED = "saved"
STATUS_FAILED = "failed"

# 图片启发式分类：图表/公式类（可走 tikz 重建）、自然图像（需视觉模型）、不确定
CATEGORY_DIAGRAM = "diagram"
CATEGORY_PHOTO = "photo"
CATEGORY_UNKNOWN = "unknown"

_DOCX_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def vision_configured() -> bool:
    """当前是否配置了视觉模型（本轮不接入，恒为 False 除非显式配置）"""
    return bool((settings.VISION_MODEL or "").strip())


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _docx_text(content: bytes) -> str:
    """docx 本质是 zip，直接读 word/document.xml，避免引入 python-docx"""
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        xml = zf.read("word/document.xml")

    root = ET.fromstring(xml)
    lines: list[str] = []
    for paragraph in root.iter(f"{_DOCX_NS}p"):
        text = "".join(node.text or "" for node in paragraph.iter(f"{_DOCX_NS}t"))
        if text.strip():
            lines.append(text.strip())
    return "\n".join(lines)


def _pdf_text(content: bytes) -> str:
    from pypdf import PdfReader

    # strict=False：容忍部分竞赛题目 PDF 的轻微结构问题
    reader = PdfReader(io.BytesIO(content), strict=False)
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n".join(page.strip() for page in pages if page.strip())


def _extract_text(suffix: str, content: bytes) -> tuple[str, str | None]:
    """返回 (正文, 错误信息)；错误不抛出"""
    try:
        if suffix == ".pdf":
            return _pdf_text(content), None
        if suffix == ".docx":
            return _docx_text(content), None
        return _decode_text(content), None
    except Exception as e:  # 解析失败不阻断任务
        logger.warning(f"附件解析失败（{suffix}）: {e}")
        return "", str(e)


def classify_image(path: str) -> tuple[str, dict]:
    """启发式区分图表/公式类与自然图像，不确定返回 unknown"""
    try:
        with Image.open(path) as image:
            width, height = image.size
            rgb = image.convert("RGB")
            rgb.thumbnail((160, 160))
            pixels = list(rgb.getdata())
            total = len(pixels) or 1
            white_ratio = sum(
                1 for r, g, b in pixels if r >= 240 and g >= 240 and b >= 240
            ) / total
            colors = rgb.getcolors(maxcolors=65536) or []
            unique_colors = len(colors)
            dominant_ratio = max((count for count, _ in colors), default=0) / total
    except Exception as e:
        logger.warning(f"图片分类失败: {path}: {e}")
        return CATEGORY_UNKNOWN, {"width": 0, "height": 0, "error": str(e)}

    detail = {
        "width": width,
        "height": height,
        "white_ratio": round(white_ratio, 3),
        "dominant_ratio": round(dominant_ratio, 3),
        "unique_colors": unique_colors,
    }

    # 图表/公式截图：大面积纯色底（通常是白底）+ 少量颜色
    if white_ratio >= 0.3 or dominant_ratio >= 0.35:
        return CATEGORY_DIAGRAM, detail
    # 自然图像：几乎没有纯白，颜色丰富
    if white_ratio <= 0.12 and unique_colors >= 3000:
        return CATEGORY_PHOTO, detail
    return CATEGORY_UNKNOWN, detail


def _trim(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def parse_attachment(filename: str, content: bytes, work_dir: str) -> dict:
    """解析并登记单个附件；调用方负责把文本类附件落盘策略

    图片会写入 work_dir；其他文件由调用方保存，这里只做解析与登记。
    """
    name = os.path.basename(filename)
    suffix = os.path.splitext(name)[1].lower()
    entry: dict = {
        "filename": name,
        "suffix": suffix,
        "size": len(content),
        "kind": KIND_DATA,
        "status": STATUS_SAVED,
        "is_question_image": False,
        "text_chars": 0,
        "text": "",
        "truncated": False,
        "description": "",
    }

    if suffix in IMAGE_SUFFIXES:
        entry["kind"] = KIND_IMAGE
        entry["is_question_image"] = True
        path = os.path.join(work_dir, name)
        try:
            if len(content) > MAX_IMAGE_BYTES:
                raise ValueError(f"图片超过 {MAX_IMAGE_BYTES // 1024 // 1024}MB 限制")
            with open(path, "wb") as f:
                f.write(content)
            category, detail = classify_image(path)
            entry.update(detail)
            entry["category"] = category
            entry["status"] = STATUS_PARSED
        except Exception as e:
            logger.warning(f"图片附件处理失败: {name}: {e}")
            entry["category"] = CATEGORY_UNKNOWN
            entry["status"] = STATUS_FAILED
            entry["error"] = str(e)
        return entry

    if suffix in TEXT_SUFFIXES:
        entry["kind"] = KIND_TEXT
        text, error = _extract_text(suffix, content)
        if error:
            entry["status"] = STATUS_FAILED
            entry["error"] = error
            return entry
        trimmed, truncated = _trim(text, MAX_TEXT_CHARS)
        entry.update(
            {
                "status": STATUS_PARSED,
                "text": trimmed,
                "text_chars": len(text),
                "truncated": truncated,
            }
        )
        return entry

    # 数据文件（csv / xlsx 等）保持原有行为：只保存，不解析
    return entry


def parse_attachments(
    files: list[tuple[str, bytes]], work_dir: str
) -> list[dict]:
    """解析一批附件并落盘 attachments.json"""
    attachments: list[dict] = []
    for filename, content in files:
        try:
            attachments.append(parse_attachment(filename, content, work_dir))
        except Exception as e:  # 单个附件失败不影响其他附件
            logger.warning(f"附件登记失败: {filename}: {e}")
            attachments.append(
                {
                    "filename": os.path.basename(filename),
                    "kind": KIND_DATA,
                    "status": STATUS_FAILED,
                    "error": str(e),
                    "is_question_image": False,
                    "description": "",
                }
            )
    save_attachments(work_dir, attachments)
    return attachments


def apply_image_descriptions(
    attachments: list[dict], descriptions: dict[str, str]
) -> list[dict]:
    """把前端逐图填写的「图片文字描述」写入附件元数据"""
    if not descriptions:
        return attachments
    for item in attachments:
        if item.get("kind") != KIND_IMAGE:
            continue
        description = (descriptions.get(item["filename"]) or "").strip()
        if description:
            item["description"] = description
    return attachments


def save_attachments(work_dir: str, attachments: list[dict]) -> str:
    path = os.path.join(work_dir, ATTACHMENTS_FILE)
    os.makedirs(work_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"attachments": attachments}, f, ensure_ascii=False, indent=2)
    return path


def load_attachments(work_dir: str) -> list[dict]:
    path = os.path.join(work_dir, ATTACHMENTS_FILE)
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f).get("attachments", [])


def summarize_attachment(item: dict, with_preview: bool = False) -> dict:
    """返回给前端/接口的附件摘要，不含完整正文"""
    summary = {
        "filename": item.get("filename"),
        "suffix": item.get("suffix"),
        "size": item.get("size", 0),
        "kind": item.get("kind"),
        "status": item.get("status"),
        "text_chars": item.get("text_chars", 0),
        "truncated": item.get("truncated", False),
        "category": item.get("category"),
        "is_question_image": item.get("is_question_image", False),
        "description": item.get("description", ""),
        "error": item.get("error"),
    }
    if with_preview and item.get("text"):
        summary["preview"] = item["text"][:200]
    return summary


def summarize_attachments(
    attachments: list[dict], with_preview: bool = False
) -> list[dict]:
    return [summarize_attachment(item, with_preview) for item in attachments]


def build_attachment_context(attachments: list[dict]) -> tuple[str, list[str]]:
    """把附件解析结果拼成题目上下文，并返回需要提示用户的问题

    无附件或只有数据文件时返回空上下文，纯文本题目路径保持不变。
    """
    if not attachments:
        return "", []

    text_blocks: list[str] = []
    image_blocks: list[str] = []
    warnings: list[str] = []
    total_chars = 0

    for item in attachments:
        name = item.get("filename", "")
        kind = item.get("kind")
        if kind == KIND_TEXT:
            if item.get("status") != STATUS_PARSED:
                warnings.append(
                    f"附件 {name} 解析失败：{item.get('error', '未知错误')}，未进入题目上下文"
                )
                continue
            text = item.get("text", "")
            if not text.strip():
                warnings.append(f"附件 {name} 未抽取到正文，请确认文件内容")
                continue
            remaining = MAX_TOTAL_TEXT_CHARS - total_chars
            if remaining <= 0:
                warnings.append("附件正文总量超过上限，后续附件未进入题目上下文")
                continue
            text, truncated = _trim(text, remaining)
            total_chars += len(text)
            if truncated or item.get("truncated"):
                warnings.append(f"附件 {name} 正文过长，已截断后进入题目上下文")
            text_blocks.append(
                f"文件 {name}（{item.get('suffix', '').lstrip('.').upper()}，"
                f"{item.get('text_chars', len(text))} 字）：\n{text}"
            )
        elif kind == KIND_IMAGE:
            category = item.get("category", CATEGORY_UNKNOWN)
            description = (item.get("description") or "").strip()
            if description:
                image_blocks.append(
                    f"- {name}（启发式分类：{category}）：用户图片说明：{description}"
                )
            else:
                image_blocks.append(
                    f"- {name}（启发式分类：{category}）：无图片说明，"
                    "当前未配置视觉模型，图片内容未被读取"
                )
                warnings.append(
                    f"题目图片 {name} 未填写文字说明且未配置视觉模型，"
                    "图片内容不会进入分析，建议补充图片说明"
                )

    if not text_blocks and not image_blocks:
        return "", warnings

    sections: list[str] = []
    if text_blocks:
        sections.append("【附件解析文本】\n" + "\n\n".join(text_blocks))
    if image_blocks:
        sections.append(
            "【题目图片】\n"
            + "\n".join(image_blocks)
            + "\n说明：图片本身未被读取，以上为用户提供的文字说明或占位提示，"
            "请结合题目文本理解图片含义。"
        )
    return "\n\n".join(sections), warnings
