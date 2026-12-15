"""成稿校验：res.md 生成后做一次非阻断检查。

检查项：图片引用是否存在、章节是否齐全、公式与表格是否为空。
问题写入 work_dir/validation.json 并打 warning，不中断任务。
"""

import json
import os
import re

from app.utils.log_util import logger

IMAGE_PATTERN = re.compile(
    r"!\[(.*?)\]\(([^)\s]+?\.(?:png|jpg|jpeg|gif|bmp|webp))\)", re.IGNORECASE
)
BLOCK_MATH_PATTERN = re.compile(r"\$\$(.*?)\$\$", re.DOTALL)
# 行内公式：排除 $$ 块分隔符与转义的 \$
INLINE_MATH_PATTERN = re.compile(r"(?<![\\$])\$(?!\$)([^$\n]*?)(?<!\$)\$(?!\$)")
# pandoc 风格的 \( ... \) 行内公式
PAREN_MATH_PATTERN = re.compile(r"\\\((.*?)\\\)", re.DOTALL)
TABLE_SEPARATOR_PATTERN = re.compile(r"^[\s:|-]+$")

VALIDATION_FILE = "validation.json"


def _image_filename(src: str) -> str:
    """兼容相对文件名与 /static/<task_id>/<file> 两种图片地址"""
    return os.path.basename(src.split("?")[0].rstrip("/"))


def _check_images(markdown: str, work_dir: str) -> list[str]:
    issues: list[str] = []
    for match in IMAGE_PATTERN.finditer(markdown):
        src = match.group(2)
        if not os.path.exists(os.path.join(work_dir, _image_filename(src))):
            issues.append(f"图片引用不存在：{src}")
    return issues


def _check_sections(
    expected_sections: list[str], section_contents: dict[str, str]
) -> list[str]:
    issues: list[str] = []
    for key in expected_sections:
        if key not in section_contents:
            issues.append(f"章节缺失：{key}")
        elif not str(section_contents[key]).strip():
            issues.append(f"章节内容为空：{key}")
    return issues


def _check_math(markdown: str) -> list[str]:
    issues: list[str] = []
    for pattern, label in (
        (BLOCK_MATH_PATTERN, "块级公式"),
        (INLINE_MATH_PATTERN, "行内公式"),
        (PAREN_MATH_PATTERN, "行内公式"),
    ):
        for match in pattern.finditer(markdown):
            if not match.group(1).strip():
                line = markdown.count("\n", 0, match.start()) + 1
                issues.append(f"{label}内容为空：第 {line} 行")
    return issues


def _check_tables(markdown: str) -> list[str]:
    issues: list[str] = []
    lines = markdown.splitlines()
    index = 0
    while index < len(lines):
        if not lines[index].strip().startswith("|"):
            index += 1
            continue

        start = index
        block: list[str] = []
        while index < len(lines) and lines[index].strip().startswith("|"):
            block.append(lines[index])
            index += 1

        # 至少要有表头 + 分隔行才算表格
        if len(block) < 2 or not TABLE_SEPARATOR_PATTERN.match(block[1]):
            continue

        data_rows = block[2:]
        if not data_rows:
            issues.append(f"表格没有数据行：第 {start + 1} 行")
            continue

        has_content = any(
            cell.strip() for row in data_rows for cell in row.strip().strip("|").split("|")
        )
        if not has_content:
            issues.append(f"表格数据为空：第 {start + 1} 行")
    return issues


def check_paper(
    work_dir: str,
    expected_sections: list[str],
    section_contents: dict[str, str],
) -> list[str]:
    """读取 res.md 做校验并落盘 validation.json，问题只告警不中断任务"""
    res_path = os.path.join(work_dir, "res.md")
    issues: list[str] = []
    if not os.path.exists(res_path):
        issues.append("成稿缺失：res.md 不存在")
    else:
        with open(res_path, "r", encoding="utf-8") as f:
            markdown = f.read()
        issues += _check_images(markdown, work_dir)
        issues += _check_math(markdown)
        issues += _check_tables(markdown)
    issues += _check_sections(expected_sections, section_contents)

    with open(os.path.join(work_dir, VALIDATION_FILE), "w", encoding="utf-8") as f:
        json.dump(
            {"passed": not issues, "issues": issues}, f, ensure_ascii=False, indent=2
        )

    if issues:
        logger.warning(f"成稿校验发现 {len(issues)} 个问题")
        for issue in issues:
            logger.warning(f"成稿校验：{issue}")
    else:
        logger.info("成稿校验通过")
    return issues
