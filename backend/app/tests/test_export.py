import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from PIL import Image

from app.config.setting import settings
from app.utils import export_utils


def _png_bytes(size=(8, 8), color=(255, 255, 255)) -> bytes:
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _sample_markdown(task_id: str) -> str:
    return (
        "# 问题重述\n\n"
        "本题要求根据历史销量建立预测模型，核心关系为 $y = ax + b$。\n\n"
        "## 1.1 背景\n\n"
        "$$\n\\sum_{i=1}^{n} x_i^2\n$$\n\n"
        f"![图1 销量趋势](/static/{task_id}/fig1.png)\n\n"
        f"![图2 绝对地址](http://127.0.0.1:8000/static/{task_id}/fig2.png)\n\n"
        "| 年份 | 销量 |\n| --- | --- |\n| 2023 | 1200 |\n| 2024 | 1500 |\n"
    )


def _prepare_work_dir(task_id: str) -> str:
    work_dir = tempfile.mkdtemp()
    with open(os.path.join(work_dir, "res.md"), "w", encoding="utf-8") as f:
        f.write(_sample_markdown(task_id))
    for name in ("fig1.png", "fig2.png"):
        with open(os.path.join(work_dir, name), "wb") as f:
            f.write(_png_bytes())
    return work_dir


class TestExportFormats(unittest.TestCase):
    def test_default_formats_keep_md_docx(self):
        with mock.patch.object(settings, "EXPORT_FORMATS", "md,docx"):
            self.assertEqual(export_utils.get_export_formats(), ["md", "docx"])

    def test_empty_value_falls_back_to_default(self):
        self.assertEqual(export_utils.get_export_formats(""), ["md", "docx"])

    def test_pdf_implies_tex(self):
        self.assertEqual(export_utils.get_export_formats("pdf"), ["tex", "pdf"])

    def test_unknown_format_ignored(self):
        self.assertEqual(export_utils.get_export_formats("html,tex"), ["tex"])

    def test_all_invalid_falls_back_to_default(self):
        self.assertEqual(export_utils.get_export_formats("html,doc"), ["md", "docx"])

    def test_static_url_respects_server_host(self):
        with mock.patch.object(settings, "SERVER_HOST", ""):
            self.assertEqual(
                export_utils.static_url("t1", "res.tex"), "/static/t1/res.tex"
            )
        with mock.patch.object(settings, "SERVER_HOST", "http://host:8000/"):
            self.assertEqual(
                export_utils.static_url("t1", "res.tex"),
                "http://host:8000/static/t1/res.tex",
            )


class TestNormalizeImagePaths(unittest.TestCase):
    def test_localizes_static_absolute_and_filesystem_paths(self):
        content = (
            "![a](/static/task-1/fig1.png)\n"
            "![b](http://host:8000/static/task-1/fig2.png)\n"
            "![c](/tmp/work/fig3.png)\n"
            "![d](fig4.png)\n"
            "![e](/static/task-1/%E5%9B%BE5.png)\n"
        )
        normalized, count = export_utils.normalize_image_paths(content, "task-1")

        self.assertEqual(count, 4)
        self.assertIn("![a](fig1.png)", normalized)
        self.assertIn("![b](fig2.png)", normalized)
        self.assertIn("![c](fig3.png)", normalized)
        self.assertIn("![d](fig4.png)", normalized)
        self.assertIn("![e](图5.png)", normalized)
        self.assertNotIn("/static/", normalized)

    def test_other_task_static_path_keeps_subpath(self):
        normalized, count = export_utils.normalize_image_paths(
            "![x](/static/other-task/fig.png)", "task-1"
        )
        self.assertEqual(count, 1)
        self.assertEqual(normalized, "![x](other-task/fig.png)")


class TestMarkdownToTex(unittest.TestCase):
    def setUp(self):
        self.task_id = "20261215-130000-testcase"
        self.work_dir = _prepare_work_dir(self.task_id)
        self.addCleanup(shutil.rmtree, self.work_dir, True)

    def test_generates_ctexart_with_math_images_and_sections(self):
        with mock.patch.object(settings, "LATEX_TEMPLATE", ""):
            result = export_utils.markdown_to_tex(self.task_id, self.work_dir)

        self.assertEqual(result["status"], export_utils.STATUS_GENERATED)
        tex_path = os.path.join(self.work_dir, "res.tex")
        self.assertTrue(os.path.isfile(tex_path))
        with open(tex_path, "r", encoding="utf-8") as f:
            tex = f.read()

        self.assertIn("ctexart", tex)
        self.assertIn("\\documentclass", tex)
        # 章节标题保留，中文自动标签已关闭
        self.assertIn("\\section{问题重述}", tex)
        self.assertIn("\\subsection{1.1 背景}", tex)
        self.assertNotIn("ux95ee", tex)
        # 行内 / 独立公式
        self.assertIn("y = ax + b", tex)
        self.assertIn("\\sum_{i=1}^{n}", tex)
        self.assertIn("\\[", tex)
        # 图片路径本地化，且被 graphicx 引用
        self.assertIn("\\includegraphics", tex)
        self.assertIn("fig1.png", tex)
        self.assertIn("fig2.png", tex)
        self.assertNotIn("/static/", tex)
        # 表格
        self.assertIn("longtable", tex)
        self.assertIn("1200", tex)

    def test_missing_markdown_returns_failed(self):
        empty_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty_dir, True)

        result = export_utils.markdown_to_tex("no-md", empty_dir)

        self.assertEqual(result["status"], export_utils.STATUS_FAILED)
        self.assertIn("res.md", result["error"])

    def test_missing_template_falls_back_to_default(self):
        with mock.patch.object(
            settings, "LATEX_TEMPLATE", "/nonexistent/official-template.tex"
        ):
            result = export_utils.markdown_to_tex(self.task_id, self.work_dir)

        self.assertEqual(result["status"], export_utils.STATUS_GENERATED)
        with open(os.path.join(self.work_dir, "res.tex"), "r", encoding="utf-8") as f:
            self.assertIn("ctexart", f.read())


class TestExportDocuments(unittest.TestCase):
    def setUp(self):
        self.task_id = "20261215-131500-testcase"
        self.work_dir = _prepare_work_dir(self.task_id)
        self.addCleanup(shutil.rmtree, self.work_dir, True)

    def test_default_export_keeps_md_and_docx(self):
        with mock.patch.object(settings, "EXPORT_FORMATS", "md,docx"):
            result = export_utils.export_documents(self.task_id, self.work_dir)

        statuses = {item["format"]: item["status"] for item in result["artifacts"]}
        self.assertEqual(statuses, {"md": "generated", "docx": "generated"})
        self.assertTrue(os.path.isfile(os.path.join(self.work_dir, "res.docx")))
        self.assertFalse(os.path.isfile(os.path.join(self.work_dir, "res.tex")))
        self.assertIsNone(result["tex"])

    def test_tex_only_export_writes_exports_json(self):
        with mock.patch.object(settings, "EXPORT_FORMATS", "tex"):
            result = export_utils.export_documents(self.task_id, self.work_dir)

        self.assertEqual([a["format"] for a in result["artifacts"]], ["tex"])
        self.assertEqual(result["artifacts"][0]["status"], "generated")
        self.assertEqual(result["tex"]["filename"], "res.tex")
        self.assertIn(f"/static/{self.task_id}/res.tex", result["tex"]["url"])

        with open(os.path.join(self.work_dir, "exports.json"), "r", encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["formats"], ["tex"])
        self.assertEqual(saved["tex"]["status"], "generated")

    def test_pdf_skipped_without_engine(self):
        with (
            mock.patch.object(settings, "EXPORT_FORMATS", "pdf"),
            mock.patch.object(export_utils.shutil, "which", return_value=None),
        ):
            result = export_utils.export_documents(self.task_id, self.work_dir)

        statuses = {item["format"]: item["status"] for item in result["artifacts"]}
        self.assertEqual(statuses["tex"], "generated")
        self.assertEqual(statuses["pdf"], "skipped")
        pdf = next(a for a in result["artifacts"] if a["format"] == "pdf")
        self.assertIn("xelatex", pdf["error"])
        self.assertIn("texlive-xetex", pdf["error"])
        self.assertTrue(any("xelatex" in w for w in result["warnings"]))

    def test_pdf_failed_when_tex_missing(self):
        empty_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty_dir, True)
        with mock.patch.object(settings, "EXPORT_FORMATS", "pdf"):
            result = export_utils.export_documents("no-md", empty_dir)

        statuses = {item["format"]: item["status"] for item in result["artifacts"]}
        self.assertEqual(statuses["tex"], "failed")
        self.assertEqual(statuses["pdf"], "failed")

    def test_export_plan_lists_formats_and_urls(self):
        with mock.patch.object(settings, "EXPORT_FORMATS", "md,docx,tex"):
            plan = export_utils.export_plan(self.task_id)

        self.assertEqual(plan["formats"], ["md", "docx", "tex"])
        urls = {item["format"]: item["url"] for item in plan["artifacts"]}
        self.assertEqual(urls["tex"], f"/static/{self.task_id}/res.tex")


class TestExportsPlan(unittest.TestCase):
    def test_export_plan_lists_formats_and_urls(self):
        with mock.patch.object(settings, "EXPORT_FORMATS", "md,docx,tex"):
            plan = export_utils.export_plan("task-1")

        self.assertEqual(plan["formats"], ["md", "docx", "tex"])
        urls = {item["format"]: item["url"] for item in plan["artifacts"]}
        self.assertEqual(urls["tex"], "/static/task-1/res.tex")


def _has_xelatex() -> bool:
    if not shutil.which("xelatex"):
        return False
    kpsewhich = shutil.which("kpsewhich")
    if not kpsewhich:
        return False
    try:
        proc = subprocess.run(
            [kpsewhich, "ctexart.cls"], capture_output=True, text=True, timeout=30
        )
    except Exception:
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())


@unittest.skipUnless(_has_xelatex(), "未安装 xelatex 或 ctexart.cls，跳过 PDF 编译用例")
class TestPdfCompile(unittest.TestCase):
    def test_compile_tex_to_pdf(self):
        task_id = "20261215-133000-testcase"
        work_dir = _prepare_work_dir(task_id)
        self.addCleanup(shutil.rmtree, work_dir, True)

        result = export_utils.tex_to_pdf(
            task_id, work_dir, export_utils.markdown_to_tex(task_id, work_dir)
        )

        self.assertEqual(result["status"], export_utils.STATUS_GENERATED)
        self.assertTrue(os.path.isfile(os.path.join(work_dir, "res.pdf")))


if __name__ == "__main__":
    unittest.main()
