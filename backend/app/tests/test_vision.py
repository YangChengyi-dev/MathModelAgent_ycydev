import io
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from unittest import mock

from PIL import Image

from app.config.setting import settings
from app.tools import vision


class _Message:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Message(content)


class _Response:
    def __init__(self, content):
        self.choices = [_Choice(content)]


_SUMMARY_JSON = json.dumps(
    {
        "image_type": "折线图",
        "axes": "横轴：年份(2019-2023)；纵轴：销量(吨)",
        "data_points": ["2023 年约 1200 吨", "整体逐年上升"],
        "text": ["图1 销量趋势"],
        "formulas": ["$y = ax + b$"],
        "notes": "坐标轴无单位标注",
    },
    ensure_ascii=False,
)


def _configure(
    stack: ExitStack,
    model: str = "qwen-vl-plus",
    api_key: str = "sk-test",
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1",
):
    stack.enter_context(mock.patch.object(settings, "VISION_MODEL", model))
    stack.enter_context(mock.patch.object(settings, "VISION_API_KEY", api_key))
    stack.enter_context(mock.patch.object(settings, "VISION_BASE_URL", base_url))


def _png_bytes(color=(255, 255, 255), size=(32, 32)) -> bytes:
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _ok_call(content: str = _SUMMARY_JSON) -> mock.AsyncMock:
    return mock.AsyncMock(return_value=_Response(content))


def _write(path: str, content: bytes) -> None:
    with open(path, "wb") as f:
        f.write(content)


class TestVisionConfig(unittest.TestCase):
    def test_configured_requires_model_and_key(self):
        with ExitStack() as stack:
            _configure(stack, api_key="")
            self.assertFalse(vision.vision_configured())
        with ExitStack() as stack:
            _configure(stack, model="")
            self.assertFalse(vision.vision_configured())
        with ExitStack() as stack:
            _configure(stack)
            self.assertTrue(vision.vision_configured())

    def test_content_hash_is_content_based(self):
        self.assertEqual(vision.content_hash(b"abc"), vision.content_hash(b"abc"))
        self.assertNotEqual(vision.content_hash(b"abc"), vision.content_hash(b"abd"))


class TestParseSummary(unittest.TestCase):
    def test_plain_json(self):
        summary = vision.parse_summary(_SUMMARY_JSON)

        self.assertEqual(summary["image_type"], "折线图")
        self.assertEqual(summary["data_points"][0], "2023 年约 1200 吨")
        self.assertEqual(summary["formulas"], ["$y = ax + b$"])

    def test_fenced_json_with_noise(self):
        text = f"```json\n{_SUMMARY_JSON}\n```"
        self.assertEqual(vision.parse_summary(text)["image_type"], "折线图")

    def test_invalid_json_returns_empty(self):
        self.assertEqual(vision.parse_summary("这不是 JSON"), {})
        self.assertEqual(vision.parse_summary(""), {})

    def test_summary_to_text_contains_fields(self):
        text = vision.summary_to_text(vision.parse_summary(_SUMMARY_JSON))

        self.assertIn("- 图类型：折线图", text)
        self.assertIn("数据要点", text)
        self.assertIn("数学符号", text)


class TestDescribeImage(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        vision.reset_cache()
        self.addCleanup(vision.reset_cache)

    async def test_unconfigured_returns_status_without_call(self):
        with (
            mock.patch.object(settings, "VISION_MODEL", "qwen-vl-plus"),
            mock.patch.object(settings, "VISION_API_KEY", ""),
            mock.patch.object(vision, "acompletion", new=mock.AsyncMock()) as call,
        ):
            result = await vision.describe_image(_png_bytes(), ".png")

        self.assertEqual(result["vision_status"], vision.VISION_STATUS_UNCONFIGURED)
        self.assertEqual(result["vision_summary_text"], "")
        call.assert_not_called()

    async def test_success_request_shape_and_parsing(self):
        with ExitStack() as stack:
            _configure(stack)
            call = stack.enter_context(mock.patch.object(vision, "acompletion", new=_ok_call()))
            result = await vision.describe_image(_png_bytes(), ".png")

        self.assertEqual(result["vision_status"], vision.VISION_STATUS_SUCCESS)
        self.assertEqual(result["vision_model"], "qwen-vl-plus")
        self.assertIn("折线图", result["vision_summary_text"])

        kwargs = call.call_args.kwargs
        # DashScope 走 OpenAI 兼容模式，需补 provider 前缀
        self.assertEqual(kwargs["model"], "openai/qwen-vl-plus")
        self.assertEqual(kwargs["api_key"], "sk-test")
        self.assertEqual(
            kwargs["base_url"], "https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
        content = kwargs["messages"][0]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    async def test_retry_then_success(self):
        with ExitStack() as stack:
            _configure(stack)
            stack.enter_context(mock.patch.object(settings, "VISION_MAX_RETRIES", 2))
            call = stack.enter_context(
                mock.patch.object(
                    vision,
                    "acompletion",
                    new=mock.AsyncMock(
                        side_effect=[RuntimeError("503"), _Response(_SUMMARY_JSON)]
                    ),
                )
            )
            result = await vision.describe_image(_png_bytes(), ".png")

        self.assertEqual(result["vision_status"], vision.VISION_STATUS_SUCCESS)
        self.assertEqual(call.call_count, 2)

    async def test_failure_exhausts_retries(self):
        with ExitStack() as stack:
            _configure(stack)
            stack.enter_context(mock.patch.object(settings, "VISION_MAX_RETRIES", 2))
            call = stack.enter_context(
                mock.patch.object(
                    vision,
                    "acompletion",
                    new=mock.AsyncMock(side_effect=RuntimeError("boom")),
                )
            )
            result = await vision.describe_image(_png_bytes(), ".png")

        self.assertEqual(result["vision_status"], vision.VISION_STATUS_FAILED)
        self.assertIn("boom", result["vision_error"])
        self.assertEqual(call.call_count, 3)

    async def test_unparsable_response_counts_as_failure(self):
        with ExitStack() as stack:
            _configure(stack)
            stack.enter_context(mock.patch.object(settings, "VISION_MAX_RETRIES", 0))
            stack.enter_context(
                mock.patch.object(vision, "acompletion", new=_ok_call("抱歉，我看不清"))
            )
            result = await vision.describe_image(_png_bytes(), ".png")

        self.assertEqual(result["vision_status"], vision.VISION_STATUS_FAILED)

    async def test_cache_hit_avoids_second_call(self):
        with ExitStack() as stack:
            _configure(stack)
            call = stack.enter_context(mock.patch.object(vision, "acompletion", new=_ok_call()))
            await vision.describe_image(_png_bytes(), ".png")
            await vision.describe_image(_png_bytes(), ".png")

        self.assertEqual(call.call_count, 1)


class TestAnnotateAttachments(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        vision.reset_cache()
        self.addCleanup(vision.reset_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work_dir = self.tmp.name

    def _entry(self, name: str, content: bytes, description: str = "") -> dict:
        _write(os.path.join(self.work_dir, name), content)
        return {
            "filename": name,
            "suffix": os.path.splitext(name)[1].lower(),
            "kind": "image",
            "status": "parsed",
            "description": description,
        }

    async def test_unconfigured_marks_status(self):
        entry = self._entry("a.png", _png_bytes())
        with mock.patch.object(settings, "VISION_API_KEY", ""):
            warnings = await vision.annotate_attachments([entry], self.work_dir)

        self.assertEqual(entry["vision_status"], vision.VISION_STATUS_UNCONFIGURED)
        self.assertEqual(warnings, [])

    async def test_same_content_calls_once(self):
        content = _png_bytes()
        first = self._entry("a.png", content)
        second = self._entry("b.png", content)
        with ExitStack() as stack:
            _configure(stack)
            call = stack.enter_context(mock.patch.object(vision, "acompletion", new=_ok_call()))
            await vision.annotate_attachments([first, second], self.work_dir)

        self.assertEqual(call.call_count, 1)
        self.assertEqual(first["vision_summary_text"], second["vision_summary_text"])
        self.assertTrue(second["vision_summary_text"])

    async def test_max_images_limit(self):
        first = self._entry("a.png", _png_bytes((255, 0, 0)))
        second = self._entry("b.png", _png_bytes((0, 0, 255)))
        with ExitStack() as stack:
            _configure(stack)
            stack.enter_context(mock.patch.object(settings, "VISION_MAX_IMAGES", 1))
            call = stack.enter_context(mock.patch.object(vision, "acompletion", new=_ok_call()))
            warnings = await vision.annotate_attachments([first, second], self.work_dir)

        self.assertEqual(call.call_count, 1)
        self.assertEqual(first["vision_status"], vision.VISION_STATUS_SUCCESS)
        self.assertEqual(second["vision_status"], vision.VISION_STATUS_SKIPPED)
        self.assertTrue(any("VISION_MAX_IMAGES" in w for w in warnings))

    async def test_exactly_at_limit_has_no_limit_warning(self):
        entry = self._entry("a.png", _png_bytes())
        with ExitStack() as stack:
            _configure(stack)
            stack.enter_context(mock.patch.object(settings, "VISION_MAX_IMAGES", 1))
            stack.enter_context(mock.patch.object(vision, "acompletion", new=_ok_call()))
            warnings = await vision.annotate_attachments([entry], self.work_dir)

        self.assertEqual(entry["vision_status"], vision.VISION_STATUS_SUCCESS)
        self.assertEqual([w for w in warnings if "VISION_MAX_IMAGES" in w], [])

    async def test_user_description_skips_vision(self):
        entry = self._entry("a.png", _png_bytes(), description="用户已描述")
        with ExitStack() as stack:
            _configure(stack)
            call = stack.enter_context(
                mock.patch.object(vision, "acompletion", new=mock.AsyncMock())
            )
            await vision.annotate_attachments([entry], self.work_dir)

        call.assert_not_called()
        self.assertEqual(entry["vision_status"], vision.VISION_STATUS_SKIPPED)

    async def test_failure_adds_warning(self):
        entry = self._entry("a.png", _png_bytes())
        with ExitStack() as stack:
            _configure(stack)
            stack.enter_context(mock.patch.object(settings, "VISION_MAX_RETRIES", 0))
            stack.enter_context(
                mock.patch.object(
                    vision,
                    "acompletion",
                    new=mock.AsyncMock(side_effect=RuntimeError("down")),
                )
            )
            warnings = await vision.annotate_attachments([entry], self.work_dir)

        self.assertEqual(entry["vision_status"], vision.VISION_STATUS_FAILED)
        self.assertTrue(any("视觉解析失败" in w for w in warnings))


@unittest.skipUnless(
    os.getenv("DASHSCOPE_API_KEY"), "未设置 DASHSCOPE_API_KEY，跳过真实 Qwen-VL 调用"
)
class TestRealDashScopeCall(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        vision.reset_cache()
        self.addCleanup(vision.reset_cache)

    async def test_real_call(self):
        content = _png_bytes()
        result = await vision.describe_image(
            content,
            ".png",
            model=os.getenv("VISION_MODEL", vision.VISION_MODEL_DEFAULT),
            api_key=os.environ["DASHSCOPE_API_KEY"],
            base_url=os.getenv(
                "VISION_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
            ),
        )

        self.assertEqual(result["vision_status"], vision.VISION_STATUS_SUCCESS)
        self.assertTrue(result["vision_summary_text"])


if __name__ == "__main__":
    unittest.main()
