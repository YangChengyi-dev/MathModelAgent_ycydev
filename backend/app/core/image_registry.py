import json
import os
import re

from app.utils.log_util import logger

# 匹配 Markdown 图片引用，例如 ![图题](xxx.png)
IMAGE_PATTERN = re.compile(
    r"!\[(.*?)\]\(([^)\s]+?\.(?:png|jpg|jpeg|gif|bmp|webp))\)", re.IGNORECASE
)

MISSING_IMAGE_TEMPLATE = "<!-- TODO: 图片缺失，请补充：{filename}（{caption}） -->"


class ImageRegistry:
    """图片注册表（images.json）。

    Writer 只能从注册表选图，避免模型自行拼接图片文件名；写作产出后按注册表/磁盘做存在性校验。
    """

    FILE_NAME = "images.json"

    def __init__(self, work_dir: str):
        self.work_dir = work_dir
        self.path = os.path.join(work_dir, self.FILE_NAME)
        self.images: list[dict] = []

    @staticmethod
    def _caption_from_filename(filename: str) -> str:
        name = os.path.splitext(os.path.basename(filename))[0]
        return re.sub(r"[_\-]+", " ", name).strip()

    def register(
        self,
        section: str,
        filenames: list[str] | None,
        captions: dict[str, str] | None = None,
    ) -> list[dict]:
        """登记某个 section 产出的图片，并落盘 images.json

        captions 为代码手回传的「文件名 -> 图题」；缺失或为空时回退按文件名派生。
        """
        if not filenames:
            return []

        captions = captions or {}
        added: list[dict] = []
        known = {(item["section"], item["filename"]) for item in self.images}
        for filename in filenames:
            filename = os.path.basename(filename)
            if (section, filename) in known:
                continue
            caption = (captions.get(filename) or "").strip()
            entry = {
                "section": section,
                "filename": filename,
                "caption": caption or self._caption_from_filename(filename),
                "source": section,
                "exists": os.path.exists(os.path.join(self.work_dir, filename)),
            }
            self.images.append(entry)
            known.add((section, filename))
            added.append(entry)
            if not entry["exists"]:
                logger.warning(f"图片注册表中的图片在磁盘上不存在: {filename}")

        self.save()
        return added

    def save(self) -> None:
        os.makedirs(self.work_dir, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"images": self.images}, f, ensure_ascii=False, indent=2)

    def to_prompt(self) -> str:
        """生成注入 Writer 的选图约束段落"""
        if not self.images:
            return (
                "\n## 可用图片\n"
                "当前没有生成任何图片，请不要输出任何 Markdown 图片引用。\n"
            )

        lines = [
            "\n## 可用图片注册表（唯一选图来源）",
            "只能从下表选图，文件名必须与表中完全一致，禁止自行编造或改写图片文件名：",
        ]
        lines.extend(
            f"- 文件名：{item['filename']} | 图题：{item['caption']} | 来源：{item['source']}"
            for item in self.images
        )
        lines.append(
            "引用格式为 ![图题](文件名)，例如 ![特征相关性](feature_correlation.png)，图片单独成行。"
        )
        return "\n".join(lines) + "\n"

    def validate(self, content: str) -> tuple[str, list[str]]:
        """校验正文图片引用是否存在；缺失的替换为 TODO 注释并返回缺失文件名列表"""
        missing: list[str] = []

        def _replace(match: re.Match) -> str:
            alt, src = match.group(1), match.group(2)
            filename = os.path.basename(src)
            if os.path.exists(os.path.join(self.work_dir, filename)):
                return match.group(0)
            missing.append(filename)
            caption = alt or self._caption_from_filename(filename)
            logger.warning(f"写作输出引用了不存在的图片: {filename}")
            return MISSING_IMAGE_TEMPLATE.format(filename=filename, caption=caption)

        return IMAGE_PATTERN.sub(_replace, content), missing
