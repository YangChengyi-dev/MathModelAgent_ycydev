import io
import os
import tempfile
import unittest
import zipfile
from unittest import mock

from PIL import Image

from app.tools import attachment_parser as ap


def _write_image(path: str, pixels: list[tuple[int, int, int]], size=(160, 160)):
    image = Image.new("RGB", size)
    image.putdata(pixels)
    image.save(path)


def _docx_bytes(text: str) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buffer.getvalue()


class TestAttachmentParser(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_txt_and_md(self):
        txt = ap.parse_attachment("题目.txt", "最小二乘拟合".encode(), self.work_dir)
        self.assertEqual(txt["kind"], ap.KIND_TEXT)
        self.assertEqual(txt["status"], ap.STATUS_PARSED)
        self.assertIn("最小二乘", txt["text"])

        md = ap.parse_attachment("题目.md", b"# Title\nbody", self.work_dir)
        self.assertEqual(md["status"], ap.STATUS_PARSED)
        self.assertIn("Title", md["text"])

    def test_parse_docx_without_extra_dependency(self):
        entry = ap.parse_attachment(
            "题目.docx", _docx_bytes("问题一：预测销量"), self.work_dir
        )
        self.assertEqual(entry["status"], ap.STATUS_PARSED)
        self.assertIn("问题一", entry["text"])

    def test_parse_pdf_uses_extractor(self):
        with mock.patch.object(ap, "_pdf_text", return_value="PDF 正文"):
            entry = ap.parse_attachment("题目.pdf", b"%PDF-1.4", self.work_dir)
        self.assertEqual(entry["status"], ap.STATUS_PARSED)
        self.assertEqual(entry["text"], "PDF 正文")

    def test_invalid_pdf_fails_without_raising(self):
        entry = ap.parse_attachment("坏文件.pdf", b"not a pdf", self.work_dir)
        self.assertEqual(entry["status"], ap.STATUS_FAILED)
        self.assertTrue(entry["error"])

    def test_data_file_kept_as_data(self):
        entry = ap.parse_attachment("data.csv", b"a,b\n1,2\n", self.work_dir)
        self.assertEqual(entry["kind"], ap.KIND_DATA)
        self.assertEqual(entry["status"], ap.STATUS_SAVED)

    def test_classify_diagram(self):
        pixels = [(255, 255, 255)] * 25600
        for i in range(0, 25600, 160):
            pixels[i] = (0, 0, 0)
        path = os.path.join(self.work_dir, "chart.png")
        _write_image(path, pixels)

        category, detail = ap.classify_image(path)
        self.assertEqual(category, ap.CATEGORY_DIAGRAM)
        self.assertGreaterEqual(detail["white_ratio"], 0.3)

    def test_classify_photo(self):
        import random

        random.seed(7)
        pixels = [
            (random.randrange(256), random.randrange(256), random.randrange(256))
            for _ in range(25600)
        ]
        path = os.path.join(self.work_dir, "photo.jpg")
        _write_image(path, pixels)

        category, _ = ap.classify_image(path)
        self.assertEqual(category, ap.CATEGORY_PHOTO)

    def test_classify_unknown_for_flat_gradient(self):
        pixels = []
        for y in range(160):
            value = int(40 + y * 0.8)
            pixels.extend([(value, value, value)] * 160)
        path = os.path.join(self.work_dir, "gradient.png")
        _write_image(path, pixels)

        category, _ = ap.classify_image(path)
        self.assertEqual(category, ap.CATEGORY_UNKNOWN)

    def test_image_registered_in_work_dir(self):
        path = os.path.join(self.work_dir, "fig1.png")
        _write_image(path, [(255, 255, 255)] * 25600)
        with open(path, "rb") as f:
            content = f.read()
        os.remove(path)

        entry = ap.parse_attachment("fig1.png", content, self.work_dir)

        self.assertEqual(entry["kind"], ap.KIND_IMAGE)
        self.assertEqual(entry["status"], ap.STATUS_PARSED)
        self.assertTrue(entry["is_question_image"])
        self.assertTrue(os.path.exists(os.path.join(self.work_dir, "fig1.png")))

    def test_parse_attachments_roundtrip_file(self):
        files = [("题目.txt", "正文".encode()), ("data.csv", b"a,b\n")]
        attachments = ap.parse_attachments(files, self.work_dir)

        self.assertEqual(len(attachments), 2)
        saved = ap.load_attachments(self.work_dir)
        self.assertEqual([item["filename"] for item in saved], ["题目.txt", "data.csv"])

    def test_context_text_only(self):
        attachments = ap.parse_attachments([("题目.md", b"# hi")], self.work_dir)
        context, warnings = ap.build_attachment_context(attachments)

        self.assertIn("【附件解析文本】", context)
        self.assertIn("# hi", context)
        # 纯文本附件不产生图片相关告警
        self.assertEqual([w for w in warnings if "图片" in w], [])

    def test_empty_attachments_keep_text_only_path(self):
        context, warnings = ap.build_attachment_context([])
        self.assertEqual(context, "")
        self.assertEqual(warnings, [])

    def test_image_without_description_warns(self):
        path = os.path.join(self.work_dir, "fig.png")
        _write_image(path, [(255, 255, 255)] * 25600)
        with open(path, "rb") as f:
            content = f.read()
        attachments = ap.parse_attachments([("fig.png", content)], self.work_dir)

        context, warnings = ap.build_attachment_context(attachments)

        self.assertIn("【题目图片】", context)
        self.assertIn("无图片说明", context)
        self.assertTrue(any("未配置视觉模型" in w for w in warnings))

    def test_image_with_description_enters_context(self):
        path = os.path.join(self.work_dir, "fig.png")
        _write_image(path, [(255, 255, 255)] * 25600)
        with open(path, "rb") as f:
            content = f.read()
        attachments = ap.parse_attachments([("fig.png", content)], self.work_dir)
        ap.apply_image_descriptions(attachments, {"fig.png": "折线图：销量随月份上升"})

        context, warnings = ap.build_attachment_context(attachments)

        self.assertIn("销量随月份上升", context)
        self.assertEqual([w for w in warnings if "未配置视觉模型" in w], [])

    def test_failed_attachment_warns(self):
        attachments = [
            {"filename": "x.pdf", "kind": ap.KIND_TEXT, "status": ap.STATUS_FAILED, "error": "broken"}
        ]
        context, warnings = ap.build_attachment_context(attachments)
        self.assertEqual(context, "")
        self.assertTrue(any("解析失败" in w for w in warnings))


if __name__ == "__main__":
    unittest.main()
