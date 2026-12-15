from pydantic import BeforeValidator
from pydantic_settings import BaseSettings, SettingsConfigDict
import os
from typing import Annotated, Optional


def parse_cors(value: str) -> list[str]:
    """
    Parses the CORS settings from a string to a list of URLs.
    """
    if value == "*":
        return ["*"]
    if "," in value:
        return [url.strip() for url in value.split(",")]
    return [value]


class Settings(BaseSettings):
    ENV: str

    COORDINATOR_API_KEY: str
    COORDINATOR_MODEL: str
    COORDINATOR_BASE_URL: Optional[str] = None

    MODELER_API_KEY: str
    MODELER_MODEL: str
    MODELER_BASE_URL: Optional[str] = None

    CODER_API_KEY: str
    CODER_MODEL: str
    CODER_BASE_URL: Optional[str] = None

    WRITER_API_KEY: str
    WRITER_MODEL: str
    WRITER_BASE_URL: Optional[str] = None

    DEFAULT_API_KEY: str
    DEFAULT_MODEL: str
    DEFAULT_BASE_URL: Optional[str] = None

    MAX_CHAT_TURNS: int
    MAX_RETRIES: int
    E2B_API_KEY: Optional[str] = None
    LOG_LEVEL: str
    DEBUG: bool
    REDIS_URL: str
    REDIS_MAX_CONNECTIONS: int
    CORS_ALLOW_ORIGINS: Annotated[list[str] | str, BeforeValidator(parse_cors)] = [
        "http://localhost:5173",
        "http://localhost:3000",
    ]
    # 留空表示图片等静态资源输出 /static 相对地址（同源部署推荐）；
    # 跨域部署可填 http://host:8000，环境变量可覆盖
    SERVER_HOST: str = ""
    # Word 官方模板（.docx）路径，供 pypandoc --reference-doc 使用；
    # 留空或文件缺失时回退 pypandoc 默认样式。模板文件不入库，由使用者自行放置
    DOCX_REFERENCE_DOC: str = ""
    # 成稿导出格式：逗号分隔，可选 md / docx / tex / pdf；默认保持改造前的 md + docx，
    # tex/pdf 为增量产物，失败只记 warning。pdf 自动依赖 tex，需要环境里有 xelatex
    EXPORT_FORMATS: str = "md,docx"
    # LaTeX 官方模板路径（pandoc --template）；留空用 pandoc 默认 ctexart 样式。
    # 模板文件不入库，由使用者自行放置；缺失时回退默认模板并告警
    LATEX_TEMPLATE: str = ""
    LATEX_ENGINE: str = "xelatex"
    LATEX_TIMEOUT: int = 120
    # 视觉模型（Qwen-VL / DashScope OpenAI 兼容模式）：
    # 只有 MODEL 与 API_KEY 同时非空才视为「已配置」，否则保持人工图片说明回退路径
    VISION_MODEL: str = "qwen-vl-plus"
    VISION_API_KEY: str = ""
    VISION_BASE_URL: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    # 成本控制：单任务最多解析几张图、单张图失败重试次数与调用超时（秒）
    VISION_MAX_IMAGES: int = 8
    VISION_MAX_RETRIES: int = 2
    VISION_TIMEOUT: int = 120
    # 成本估算单价：每 1K prompt / completion token 的价格（币种自定，仅做量级参考）。
    # 两项都留 0 时不估算成本，任务轨迹里只统计 token
    PRICE_PROMPT_PER_1K: float = 0.0
    PRICE_COMPLETION_PER_1K: float = 0.0
    # GET /healthz 探测 Redis 的超时（秒），避免 Redis 不可达时接口长时间挂起
    HEALTHZ_REDIS_TIMEOUT: float = 2.0
    OPENALEX_EMAIL: Optional[str] = None

    model_config = SettingsConfigDict(
        env_file=".env.dev",
        env_file_encoding="utf-8",
        extra="allow",
    )

    @classmethod
    def from_env(cls, env: str = None):
        env = env or os.getenv("ENV", "dev")
        env_file = f".env.{env.lower()}"
        return cls(_env_file=env_file, _env_file_encoding="utf-8")


settings = Settings()
