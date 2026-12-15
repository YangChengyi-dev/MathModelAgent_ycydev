import io
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.config.setting import settings
from app.routers import modeling_router as mr
from app.routers.modeling_router import _parse_image_descriptions
from app.tools import vision

app = FastAPI()
app.include_router(mr.router)
client = TestClient(app)


class _VisionMessage:
    def __init__(self, content):
        self.content = content


class _VisionChoice:
    def __init__(self, content):
        self.message = _VisionMessage(content)


class _VisionResponse:
    def __init__(self, content):
        self.choices = [_VisionChoice(content)]


_VISION_SUMMARY = json.dumps(
    {
        "image_type": "折线图",
        "axes": "横轴：年份；纵轴：销量",
        "data_points": ["逐年上升"],
        "text": ["图1 销量趋势"],
        "formulas": [],
        "notes": "",
    },
    ensure_ascii=False,
)


def _png_bytes(size=(160, 160), color=(255, 255, 255)) -> bytes:
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class TestImageDescriptionsParsing(unittest.TestCase):
    def test_empty_input(self):
        self.assertEqual(_parse_image_descriptions(""), ({}, None))

    def test_valid_json(self):
        descriptions, warning = _parse_image_descriptions(
            '{"fig1.png": "折线图", "fig2.png": "  "}'
        )
        self.assertEqual(descriptions, {"fig1.png": "折线图"})
        self.assertIsNone(warning)

    def test_invalid_json_returns_warning(self):
        descriptions, warning = _parse_image_descriptions("not json")
        self.assertEqual(descriptions, {})
        self.assertIsNotNone(warning)

    def test_non_dict_json_returns_warning(self):
        descriptions, warning = _parse_image_descriptions('["a"]')
        self.assertEqual(descriptions, {})
        self.assertIsNotNone(warning)


class TestAttachmentParseRoute(unittest.TestCase):
    def test_parse_files_returns_status_and_classification(self):
        response = client.post(
            "/attachments/parse",
            files=[
                ("files", ("题目.txt", "问题一：预测销量".encode(), "text/plain")),
                ("files", ("fig.png", _png_bytes(), "image/png")),
            ],
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        by_name = {item["filename"]: item for item in body["attachments"]}
        self.assertEqual(by_name["题目.txt"]["status"], "parsed")
        self.assertEqual(by_name["题目.txt"]["kind"], "text")
        self.assertEqual(by_name["fig.png"]["kind"], "image")
        self.assertTrue(by_name["fig.png"]["is_question_image"])
        self.assertIn(by_name["fig.png"]["category"], {"diagram", "photo", "unknown"})
        self.assertFalse(body["vision_configured"])
        self.assertTrue(any("未配置视觉模型" in w for w in body["warnings"]))


class TestModelingRouteUpload(unittest.TestCase):
    def _post_modeling(self, tmp_dir: str, descriptions: str):
        with (
            mock.patch.object(mr, "create_work_dir", return_value=tmp_dir),
            mock.patch.object(mr.redis_manager, "set", new=mock.AsyncMock()),
            mock.patch.object(
                mr, "run_modeling_task_async", new=mock.MagicMock()
            ) as task,
        ):
            response = client.post(
                "/modeling",
                data={
                    "ques_all": "题目背景",
                    "comp_template": "CHINA",
                    "format_output": "Markdown",
                    "image_descriptions": descriptions,
                },
                files=[
                    ("files", ("题目.md", "# 题干".encode(), "text/markdown")),
                    ("files", ("fig.png", _png_bytes(), "image/png")),
                ],
            )
        return response, task

    def test_attachment_context_appended_to_question(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            response, task = self._post_modeling(
                tmp_dir, json.dumps({"fig.png": "折线图：销量上升"})
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["status"], "processing")
            self.assertTrue(any(a["kind"] == "image" for a in body["attachments"]))
            # 已填写图片说明时不再提示「未配置视觉模型」
            self.assertEqual(
                [w for w in body["warnings"] if "未配置视觉模型" in w], []
            )

            ques_all = task.call_args.args[1]
            self.assertIn("题目背景", ques_all)
            self.assertIn("【附件解析文本】", ques_all)
            self.assertIn("销量上升", ques_all)
            self.assertTrue(
                os.path.exists(os.path.join(tmp_dir, "attachments.json"))
            )

    def test_image_without_description_returns_warning(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            response, _ = self._post_modeling(tmp_dir, "")

            body = response.json()
            self.assertTrue(any("未配置视觉模型" in w for w in body["warnings"]))
            image = next(a for a in body["attachments"] if a["kind"] == "image")
            self.assertEqual(image["description"], "")

    def test_text_only_keeps_original_path(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with (
                mock.patch.object(mr, "create_work_dir", return_value=tmp_dir),
                mock.patch.object(mr.redis_manager, "set", new=mock.AsyncMock()),
                mock.patch.object(
                    mr, "run_modeling_task_async", new=mock.MagicMock()
                ) as task,
            ):
                response = client.post(
                    "/modeling",
                    data={
                        "ques_all": "纯文本题目",
                        "comp_template": "CHINA",
                        "format_output": "Markdown",
                    },
                )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["attachments"], [])
            self.assertEqual(body["warnings"], [])
            self.assertEqual(task.call_args.args[1], "纯文本题目")

    def test_exports_plan_includes_tex_url(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with (
                mock.patch.object(settings, "EXPORT_FORMATS", "md,docx,tex"),
                mock.patch.object(mr, "create_work_dir", return_value=tmp_dir),
                mock.patch.object(mr.redis_manager, "set", new=mock.AsyncMock()),
                mock.patch.object(mr, "run_modeling_task_async", new=mock.MagicMock()),
            ):
                response = client.post(
                    "/modeling",
                    data={
                        "ques_all": "纯文本题目",
                        "comp_template": "CHINA",
                        "format_output": "Markdown",
                    },
                )

        body = response.json()
        self.assertEqual(body["exports"]["formats"], ["md", "docx", "tex"])
        urls = {item["format"]: item["url"] for item in body["exports"]["artifacts"]}
        self.assertEqual(urls["tex"], f"/static/{body['task_id']}/res.tex")


class TestVisionAnnotationFlow(unittest.TestCase):
    """视觉模型接入后的接口行为：摘要返回、上下文注入、缓存复用"""

    def setUp(self):
        vision.reset_cache()
        self.addCleanup(vision.reset_cache)

    def _configure_vision(self, stack: ExitStack):
        stack.enter_context(mock.patch.object(settings, "VISION_MODEL", "qwen-vl-plus"))
        stack.enter_context(mock.patch.object(settings, "VISION_API_KEY", "sk-test"))
        stack.enter_context(
            mock.patch.object(
                settings,
                "VISION_BASE_URL",
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
            )
        )

    def test_parse_route_returns_vision_summary(self):
        with ExitStack() as stack:
            self._configure_vision(stack)
            call = stack.enter_context(
                mock.patch.object(
                    vision,
                    "acompletion",
                    new=mock.AsyncMock(return_value=_VisionResponse(_VISION_SUMMARY)),
                )
            )
            response = client.post(
                "/attachments/parse",
                files=[("files", ("fig.png", _png_bytes(), "image/png"))],
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        image = body["attachments"][0]
        self.assertTrue(body["vision_configured"])
        self.assertEqual(image["vision_status"], "success")
        self.assertIn("折线图", image["vision_summary_text"])
        self.assertEqual(call.call_count, 1)
        self.assertFalse(any("未配置视觉模型" in w for w in body["warnings"]))

    def test_modeling_reuses_cached_summary(self):
        png = _png_bytes(color=(10, 20, 30))
        with tempfile.TemporaryDirectory() as tmp_dir:
            with ExitStack() as stack:
                self._configure_vision(stack)
                call = stack.enter_context(
                    mock.patch.object(
                        vision,
                        "acompletion",
                        new=mock.AsyncMock(return_value=_VisionResponse(_VISION_SUMMARY)),
                    )
                )
                # 提交前解析已经调用过一次视觉模型
                client.post(
                    "/attachments/parse",
                    files=[("files", ("fig.png", png, "image/png"))],
                )
                stack.enter_context(
                    mock.patch.object(mr, "create_work_dir", return_value=tmp_dir)
                )
                stack.enter_context(
                    mock.patch.object(mr.redis_manager, "set", new=mock.AsyncMock())
                )
                task = stack.enter_context(
                    mock.patch.object(mr, "run_modeling_task_async", new=mock.MagicMock())
                )
                response = client.post(
                    "/modeling",
                    data={
                        "ques_all": "题目背景",
                        "comp_template": "CHINA",
                        "format_output": "Markdown",
                    },
                    files=[("files", ("fig.png", png, "image/png"))],
                )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(call.call_count, 1)
            ques_all = task.call_args.args[1]
            self.assertIn("视觉摘要来自 qwen-vl-plus", ques_all)
            self.assertIn("逐年上升", ques_all)

            with open(
                os.path.join(tmp_dir, "attachments.json"), "r", encoding="utf-8"
            ) as f:
                saved = json.load(f)["attachments"]
            image = next(item for item in saved if item["kind"] == "image")
            self.assertEqual(image["vision_status"], "success")
            self.assertIn("逐年上升", image["vision_summary_text"])

    def test_description_overrides_vision_and_saves_cost(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with ExitStack() as stack:
                self._configure_vision(stack)
                call = stack.enter_context(
                    mock.patch.object(vision, "acompletion", new=mock.AsyncMock())
                )
                stack.enter_context(
                    mock.patch.object(mr, "create_work_dir", return_value=tmp_dir)
                )
                stack.enter_context(
                    mock.patch.object(mr.redis_manager, "set", new=mock.AsyncMock())
                )
                task = stack.enter_context(
                    mock.patch.object(mr, "run_modeling_task_async", new=mock.MagicMock())
                )
                response = client.post(
                    "/modeling",
                    data={
                        "ques_all": "题目背景",
                        "comp_template": "CHINA",
                        "format_output": "Markdown",
                        "image_descriptions": json.dumps(
                            {"fig.png": "折线图：销量逐年上升"}
                        ),
                    },
                    files=[("files", ("fig.png", _png_bytes(), "image/png"))],
                )

            call.assert_not_called()
            body = response.json()
            image = next(a for a in body["attachments"] if a["kind"] == "image")
            self.assertEqual(image["description"], "折线图：销量逐年上升")
            self.assertIn("销量逐年上升", task.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
