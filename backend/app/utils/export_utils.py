"""成稿导出：md / docx / tex / pdf 的产物编排。

- md：由 `UserOutput.save_result` 写入 `res.md`，本模块只登记状态；
- docx：复用 `common_utils.md_2_docx`，行为与改造前一致；
- tex：pypandoc 把 `res.md` 转成 `ctexart` 独立文档，图片路径改写为产物目录可解析的
  相对路径，可选 `LATEX_TEMPLATE` 指定官方模板；
- pdf：环境里有 xelatex 才编译，没有则跳过并给出安装提示，不引入系统依赖；
- 任一格式失败只记 warning，不影响其他产物。
"""

import json
import os
import re
import shutil
import subprocess
from urllib.parse import unquote, urlparse

import pypandoc

from app.config.setting import settings
from app.utils.common_utils import get_work_dir, md_2_docx
from app.utils.log_util import logger

EXPORT_MD = "md"
EXPORT_DOCX = "docx"
EXPORT_TEX = "tex"
EXPORT_PDF = "pdf"

VALID_FORMATS = (EXPORT_MD, EXPORT_DOCX, EXPORT_TEX, EXPORT_PDF)
DEFAULT_FORMATS = (EXPORT_MD, EXPORT_DOCX)

EXPORTS_FILE = "exports.json"
MD_FILE = "res.md"
DOCX_FILE = "res.docx"
TEX_FILE = "res.tex"
PDF_FILE = "res.pdf"

STATUS_GENERATED = "generated"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"

# Markdown 图片语法：![图题](路径 "可选 title")
_IMAGE_RE = re.compile(r"(!\[[^\]]*\]\()([^)\s]+)(\s+\"[^\"]*\")?\)")


def get_export_formats(raw: str | None = None) -> list[str]:
    """解析导出格式配置；未知值忽略，`pdf` 自动带上 `tex`"""
    value = settings.EXPORT_FORMATS if raw is None else raw
    items = [item.strip().lower() for item in (value or "").split(",") if item.strip()]
    if not items:
        return list(DEFAULT_FORMATS)

    formats: list[str] = []
    for item in items:
        if item not in VALID_FORMATS:
            logger.warning(f"未知导出格式 {item}，已忽略（可选 md/docx/tex/pdf）")
            continue
        if item == EXPORT_PDF and EXPORT_TEX not in formats:
            formats.append(EXPORT_TEX)
        if item not in formats:
            formats.append(item)
    return formats or list(DEFAULT_FORMATS)


def static_url(task_id: str, filename: str) -> str:
    """产物的访问地址；SERVER_HOST 留空时输出 /static 相对路径"""
    base = settings.SERVER_HOST.rstrip("/")
    return f"{base}/static/{task_id}/{filename}"


def export_plan(task_id: str) -> dict:
    """提交任务时即可确定的产物路径（不代表已生成成功）"""
    formats = get_export_formats()
    return {
        "formats": formats,
        "static_base": f"{settings.SERVER_HOST.rstrip('/')}/static/{task_id}",
        "artifacts": [
            {
                "format": fmt,
                "filename": f"res.{fmt}",
                "url": static_url(task_id, f"res.{fmt}"),
            }
            for fmt in formats
        ],
    }


def _localize_image_path(raw: str, task_id: str) -> str:
    """把 /static/<task_id>/xxx.png、绝对 URL、本地绝对路径统一成本地相对路径"""
    path = raw.strip().strip("<>")
    if not path:
        return raw

    path = unquote(path)
    if path.startswith(("http://", "https://")):
        path = urlparse(path).path

    marker = f"/static/{task_id}/"
    if marker in path:
        return path.split(marker, 1)[1]
    if "/static/" in path:
        return path.split("/static/", 1)[1]
    if os.path.isabs(path):
        return os.path.basename(path)
    return path


def normalize_image_paths(content: str, task_id: str) -> tuple[str, int]:
    """改写 Markdown 图片地址，返回 (新正文, 改写数量)"""
    localized = 0

    def _replace(match: re.Match) -> str:
        nonlocal localized
        raw = match.group(2)
        local = _localize_image_path(raw, task_id)
        if local != raw:
            localized += 1
        title = match.group(3) or ""
        return f"{match.group(1)}{local}{title})"

    return _IMAGE_RE.sub(_replace, content), localized


def get_latex_template() -> str | None:
    """返回可用的 LaTeX 模板绝对路径；未配置或文件缺失时返回 None 并告警"""
    path = (settings.LATEX_TEMPLATE or "").strip()
    if not path:
        return None

    resolved = path if os.path.isabs(path) else os.path.abspath(path)
    if not os.path.isfile(resolved):
        logger.warning(
            f"未找到 LaTeX 模板: {path}（解析为 {resolved}），已回退 pandoc 默认模板"
        )
        return None
    return resolved


def markdown_to_tex(task_id: str, work_dir: str | None = None) -> dict:
    """res.md -> res.tex（ctexart standalone）；失败返回 failed，不抛异常"""
    work_dir = work_dir or get_work_dir(task_id)
    md_path = os.path.join(work_dir, MD_FILE)
    tex_path = os.path.join(work_dir, TEX_FILE)
    artifact = {
        "format": EXPORT_TEX,
        "filename": TEX_FILE,
        "url": static_url(task_id, TEX_FILE),
        "status": STATUS_FAILED,
    }

    if not os.path.isfile(md_path):
        artifact["error"] = f"{MD_FILE} 不存在，无法导出 tex"
        return artifact

    try:
        with open(md_path, "r", encoding="utf-8") as f:
            content = f.read()
        content, localized = normalize_image_paths(content, task_id)

        extra_args = [
            "--standalone",
            "--wrap=none",
            "--number-sections",
            "--resource-path",
            work_dir,
            "-V",
            "documentclass=ctexart",
        ]
        template = get_latex_template()
        if template:
            extra_args += ["--template", template]
            logger.info(f"使用 LaTeX 模板: {template}")

        pypandoc.convert_text(
            content,
            to="latex",
            format="markdown+tex_math_dollars-auto_identifiers",
            outputfile=tex_path,
            extra_args=extra_args,
        )

        artifact.update({"status": STATUS_GENERATED, "localized_images": localized})
        logger.info(f"LaTeX 导出完成: {tex_path}（改写图片路径 {localized} 处）")
    except Exception as e:
        logger.warning(f"LaTeX 导出失败（不影响 md/docx）: {e}")
        artifact["error"] = str(e)
    return artifact


def _engine_hint(engine: str) -> str:
    return (
        f"未检测到 {engine}，已跳过 PDF 编译；安装 TeX Live（含中文支持）后可生成 res.pdf，"
        "例如 Debian/Ubuntu: apt-get install texlive-xetex texlive-lang-chinese，"
        "macOS: brew install --cask mactex"
    )


def tex_to_pdf(
    task_id: str,
    work_dir: str | None = None,
    tex_result: dict | None = None,
) -> dict:
    """用 xelatex 编译 res.tex；引擎缺失或编译失败只记录状态"""
    work_dir = work_dir or get_work_dir(task_id)
    artifact = {
        "format": EXPORT_PDF,
        "filename": PDF_FILE,
        "url": static_url(task_id, PDF_FILE),
        "status": STATUS_SKIPPED,
    }

    tex_path = os.path.join(work_dir, TEX_FILE)
    tex_missing = tex_result is not None and tex_result.get("status") != STATUS_GENERATED
    if tex_missing or not os.path.isfile(tex_path):
        artifact.update(
            {"status": STATUS_FAILED, "error": "res.tex 未生成，无法编译 PDF"}
        )
        return artifact

    engine_name = (settings.LATEX_ENGINE or "xelatex").strip()
    engine = shutil.which(engine_name)
    if not engine:
        artifact["error"] = _engine_hint(engine_name)
        logger.warning(artifact["error"])
        return artifact

    output = ""
    returncode = 0
    try:
        # 跑两遍让交叉引用/目录收敛；第一遍失败直接退出
        for _ in range(2):
            proc = subprocess.run(
                [engine, "-interaction=nonstopmode", "-halt-on-error", TEX_FILE],
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=settings.LATEX_TIMEOUT,
            )
            output = (proc.stdout or "") + (proc.stderr or "")
            returncode = proc.returncode
            if returncode != 0:
                break
    except subprocess.TimeoutExpired:
        artifact.update(
            {"status": STATUS_FAILED, "error": f"{engine_name} 编译超时（>{settings.LATEX_TIMEOUT}s）"}
        )
        logger.warning(artifact["error"])
        return artifact
    except Exception as e:
        artifact.update({"status": STATUS_FAILED, "error": str(e)})
        logger.warning(f"PDF 编译失败: {e}")
        return artifact

    pdf_path = os.path.join(work_dir, PDF_FILE)
    if returncode == 0 and os.path.isfile(pdf_path):
        artifact["status"] = STATUS_GENERATED
        logger.info(f"PDF 编译完成: {pdf_path}")
    else:
        artifact.update(
            {
                "status": STATUS_FAILED,
                "error": f"{engine_name} 退出码 {returncode}",
                "log_tail": output.strip()[-800:],
            }
        )
        logger.warning(f"PDF 编译失败（{engine_name} 退出码 {returncode}），日志见 res.log")
    return artifact


def export_documents(task_id: str, work_dir: str | None = None) -> dict:
    """按 EXPORT_FORMATS 依次导出；任何单步失败都不影响其他产物"""
    work_dir = work_dir or get_work_dir(task_id)
    formats = get_export_formats()
    artifacts: list[dict] = []
    warnings: list[str] = []

    if EXPORT_MD in formats:
        md_path = os.path.join(work_dir, MD_FILE)
        exists = os.path.isfile(md_path)
        artifacts.append(
            {
                "format": EXPORT_MD,
                "filename": MD_FILE,
                "url": static_url(task_id, MD_FILE),
                "status": STATUS_GENERATED if exists else STATUS_FAILED,
                **({} if exists else {"error": f"{MD_FILE} 不存在"}),
            }
        )
        if not exists:
            warnings.append(f"{MD_FILE} 不存在，md 产物缺失")

    if EXPORT_DOCX in formats:
        docx_artifact = {
            "format": EXPORT_DOCX,
            "filename": DOCX_FILE,
            "url": static_url(task_id, DOCX_FILE),
            "status": STATUS_FAILED,
        }
        try:
            md_2_docx(task_id, work_dir)
            docx_artifact["status"] = STATUS_GENERATED
        except Exception as e:
            logger.warning(f"docx 导出失败: {e}")
            docx_artifact["error"] = str(e)
            warnings.append(f"docx 导出失败：{e}")
        artifacts.append(docx_artifact)

    tex_result: dict | None = None
    if EXPORT_TEX in formats:
        tex_result = markdown_to_tex(task_id, work_dir)
        artifacts.append(tex_result)
        if tex_result["status"] != STATUS_GENERATED:
            warnings.append(f"LaTeX 导出失败：{tex_result.get('error', '未知错误')}")

    if EXPORT_PDF in formats:
        pdf_result = tex_to_pdf(task_id, work_dir, tex_result)
        artifacts.append(pdf_result)
        if pdf_result["status"] == STATUS_SKIPPED:
            warnings.append(pdf_result.get("error") or "PDF 编译已跳过")
        elif pdf_result["status"] == STATUS_FAILED:
            warnings.append(f"PDF 编译失败：{pdf_result.get('error', '未知错误')}")

    result = {
        "task_id": task_id,
        "formats": formats,
        "static_base": f"{settings.SERVER_HOST.rstrip('/')}/static/{task_id}",
        "artifacts": artifacts,
        "warnings": warnings,
        "tex": next(
            (
                {"filename": a["filename"], "url": a["url"], "status": a["status"]}
                for a in artifacts
                if a["format"] == EXPORT_TEX
            ),
            None,
        ),
    }
    save_exports(work_dir, result)
    for warning in warnings:
        logger.warning(f"导出提示: {warning}")
    return result


def save_exports(work_dir: str, result: dict) -> str:
    path = os.path.join(work_dir, EXPORTS_FILE)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return path


def load_exports(work_dir: str) -> dict | None:
    path = os.path.join(work_dir, EXPORTS_FILE)
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
