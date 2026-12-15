import io
import json
import os
import tempfile
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.routers import modeling_router as mr
from app.routers.modeling_router import _parse_image_descriptions

app = FastAPI()
app.include_router(mr.router)
client = TestClient(app)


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


if __name__ == "__main__":
    unittest.main()
