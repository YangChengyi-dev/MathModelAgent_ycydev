import os
import datetime
import hashlib
import tomllib
from app.schemas.enums import CompTemplate
from app.utils.log_util import logger
import re
import pypandoc
from app.config.setting import settings


def create_task_id() -> str:
    """生成任务ID"""
    # 生成时间戳和随机hash
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    random_hash = hashlib.md5(str(datetime.datetime.now()).encode()).hexdigest()[:8]
    return f"{timestamp}-{random_hash}"


def create_work_dir(task_id: str) -> str:
    # 设置主工作目录和子目录
    work_dir = os.path.join("project", "work_dir", task_id)

    try:
        # 创建目录，如果目录已存在也不会报错
        os.makedirs(work_dir, exist_ok=True)
        return work_dir
    except Exception as e:
        # 捕获并记录创建目录时的异常
        logger.error(f"创建工作目录失败: {str(e)}")
        raise


def get_work_dir(task_id: str) -> str:
    work_dir = os.path.join("project", "work_dir", task_id)
    if os.path.exists(work_dir):
        return work_dir
    else:
        logger.error(f"工作目录不存在: {work_dir}")
        raise FileNotFoundError(f"工作目录不存在: {work_dir}")


# TODO: 是不是应该将 Prompt 写成一个 class
def get_config_template(comp_template: CompTemplate = CompTemplate.CHINA) -> dict:
    # 目前只实现了国赛模板，未支持的模板显式回退到 CHINA 并告警，避免返回 None
    if comp_template != CompTemplate.CHINA:
        logger.warning(
            f"暂不支持模板 {comp_template}（当前仅实现 {CompTemplate.CHINA.value}），"
            f"已回退使用 {CompTemplate.CHINA.value} 模板"
        )
    template = load_toml(os.path.join("app", "config", "md_template.toml"))
    # section_order 是章节顺序配置，不是写作模板，不参与提示词与 /writer_seque 输出
    template.pop("section_order", None)
    return template


def load_toml(path: str) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_markdown(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def get_current_files(folder_path: str, type: str = "all") -> list[str]:
    files = os.listdir(folder_path)
    if type == "all":
        return files
    elif type == "md":
        return [file for file in files if file.endswith(".md")]
    elif type == "ipynb":
        return [file for file in files if file.endswith(".ipynb")]
    elif type == "data":
        return [
            file for file in files if file.endswith(".xlsx") or file.endswith(".csv")
        ]
    elif type == "image":
        return [
            file for file in files if file.endswith(".png") or file.endswith(".jpg")
        ]


# 判断content是否包含图片 xx.png,对其处理为 ![filename](/static/20250428-200915-ebc154d4/filename.jpg)
# SERVER_HOST 为空时输出相对地址（同源部署/反代），配置后输出绝对地址
def transform_link(task_id: str, content: str):
    base_url = settings.SERVER_HOST.rstrip("/")
    content = re.sub(
        r"!\[(.*?)\]\((.*?\.(?:png|jpg|jpeg|gif|bmp|webp))\)",
        lambda match: f"![{match.group(1)}]({base_url}/static/{task_id}/{match.group(2)})",
        content,
    )
    return content


def get_docx_reference_doc() -> str | None:
    """返回可用的 Word 参考模板绝对路径；未配置或文件缺失时返回 None"""
    path = (settings.DOCX_REFERENCE_DOC or "").strip()
    if not path:
        return None

    resolved = path if os.path.isabs(path) else os.path.abspath(path)
    if not os.path.isfile(resolved):
        logger.warning(
            f"未找到 docx 参考模板: {path}（解析为 {resolved}），"
            "已回退 pypandoc 默认样式"
        )
        return None
    return resolved


# TODO: fix 公式显示
def md_2_docx(task_id: str, work_dir: str | None = None):
    work_dir = work_dir or get_work_dir(task_id)
    md_path = os.path.join(work_dir, "res.md")
    docx_path = os.path.join(work_dir, "res.docx")

    extra_args = [
        "--resource-path",
        str(work_dir),
        "--mathml",  # MathML 格式公式
        "--standalone",
    ]

    reference_doc = get_docx_reference_doc()
    if reference_doc:
        extra_args += ["--reference-doc", reference_doc]
        logger.info(f"使用 docx 参考模板: {reference_doc}")

    pypandoc.convert_file(
        source_file=md_path,
        to="docx",
        outputfile=docx_path,
        format="markdown+tex_math_dollars",
        extra_args=extra_args,
    )
    print(f"转换完成: {docx_path}")
    logger.info(f"转换完成: {docx_path}")


def split_footnotes(text: str) -> tuple[str, list[tuple[str, str]]]:
    """把脚注定义块从正文里拆出，供流式正文展示使用

    调用方（`core/llm/llm.py` 的 Writer 分支）只用返回的正文，前端也没有脚注渲染区，
    所以正文里不能留下悬空的裸引用标记 `[^1]`；而提示词要求引用写成句末
    `[^1]: 完整引用` 的内联形式，这类带定义的内联引用要原样保留。
    """
    main_text = re.sub(
        r"\n\[\^\d+\]:.*?(?=\n\[\^|\n\n|\Z)", "", text, flags=re.DOTALL
    ).strip()
    # 去掉没有对应定义可展示的裸引用标记，保留后面紧跟冒号的内联完整引用
    main_text = re.sub(r"\[\^\d+\](?!:)", "", main_text).strip()

    # 匹配脚注定义
    footnotes = re.findall(r"\[\^(\d+)\]:\s*(.+?)(?=\n\[\^|\n\n|\Z)", text, re.DOTALL)
    logger.info(f"main_text:{main_text} \n footnotes:{footnotes}")
    return main_text, footnotes
