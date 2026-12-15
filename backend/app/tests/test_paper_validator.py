import json
import os
import tempfile
import unittest

from app.core.paper_validator import VALIDATION_FILE, check_paper


class TestPaperValidator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = self.tmp.name
        self.sections = ["firstPage", "eda"]

    def tearDown(self):
        self.tmp.cleanup()

    def _write_res(self, content: str):
        with open(os.path.join(self.work_dir, "res.md"), "w", encoding="utf-8") as f:
            f.write(content)

    def _validation(self) -> dict:
        with open(os.path.join(self.work_dir, VALIDATION_FILE), encoding="utf-8") as f:
            return json.load(f)

    def test_clean_paper_passes(self):
        with open(os.path.join(self.work_dir, "chart.png"), "wb"):
            pass
        self._write_res(
            "# 标题\n\n![图题](chart.png)\n\n"
            "公式 $x=1$\n\n| a | b |\n| - | - |\n| 1 | 2 |\n"
        )

        issues = check_paper(
            self.work_dir, self.sections, {"firstPage": "摘要", "eda": "分析"}
        )

        self.assertEqual(issues, [])
        self.assertTrue(self._validation()["passed"])

    def test_missing_image_reported(self):
        self._write_res("![缺失](missing.png)")
        issues = check_paper(
            self.work_dir, self.sections, {"firstPage": "摘要", "eda": "分析"}
        )
        self.assertTrue(any("图片引用不存在" in issue for issue in issues))

    def test_static_image_path_resolved(self):
        with open(os.path.join(self.work_dir, "chart.png"), "wb"):
            pass
        self._write_res("![图题](/static/task-1/chart.png)")
        issues = check_paper(
            self.work_dir, self.sections, {"firstPage": "摘要", "eda": "分析"}
        )
        self.assertEqual(issues, [])

    def test_missing_and_empty_sections_reported(self):
        self._write_res("正文")
        missing = check_paper(self.work_dir, self.sections, {"firstPage": "摘要"})
        self.assertTrue(any("章节缺失：eda" in issue for issue in missing))

        empty = check_paper(
            self.work_dir, self.sections, {"firstPage": "摘要", "eda": "   "}
        )
        self.assertTrue(any("章节内容为空：eda" in issue for issue in empty))
        self.assertFalse(self._validation()["passed"])

    def test_empty_math_and_table_reported(self):
        self._write_res("$$\n$$\n\n$ $\n\n\\( \\)\n\n| a | b |\n| - | - |\n")
        issues = check_paper(
            self.work_dir, self.sections, {"firstPage": "摘要", "eda": "分析"}
        )
        self.assertTrue(any("块级公式内容为空" in issue for issue in issues))
        self.assertGreaterEqual(
            len([i for i in issues if "行内公式内容为空" in i]), 2
        )
        self.assertTrue(any("表格没有数据行" in issue for issue in issues))

    def test_normal_math_not_reported(self):
        self._write_res("块级：\n$$\nX=\\mu\n$$\n行内：\\( \\sigma \\) 与 $x=1$")
        issues = check_paper(
            self.work_dir, self.sections, {"firstPage": "摘要", "eda": "分析"}
        )
        self.assertEqual([i for i in issues if "公式" in i], [])

    def test_empty_table_cells_reported(self):
        self._write_res("| a | b |\n| - | - |\n| | |\n")
        issues = check_paper(
            self.work_dir, self.sections, {"firstPage": "摘要", "eda": "分析"}
        )
        self.assertTrue(any("表格数据为空" in issue for issue in issues))

    def test_missing_res_does_not_raise(self):
        issues = check_paper(
            self.work_dir, self.sections, {"firstPage": "摘要", "eda": "分析"}
        )
        self.assertIn("成稿缺失：res.md 不存在", issues)


if __name__ == "__main__":
    unittest.main()
