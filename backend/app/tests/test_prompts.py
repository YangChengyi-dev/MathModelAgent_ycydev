import unittest

from app.core.prompts import get_writer_prompt
from app.schemas.enums import FormatOutPut


class TestWriterPrompt(unittest.TestCase):
    def test_uses_enum_value_instead_of_enum_repr(self):
        prompt = get_writer_prompt(FormatOutPut.LaTeX)
        self.assertIn("LaTeX", prompt)
        self.assertNotIn("FormatOutPut.LaTeX", prompt)
        self.assertIn("LaTeX 源码", prompt)

    def test_markdown_format_description(self):
        prompt = get_writer_prompt(FormatOutPut.Markdown)
        self.assertNotIn("FormatOutPut.Markdown", prompt)
        self.assertIn("Markdown 文本格式", prompt)

    def test_plain_string_and_unknown_value_fallback(self):
        self.assertNotIn("FormatOutPut", get_writer_prompt("LaTeX"))
        # 未知取值回退 Markdown，且不会把枚举 repr 写进提示词
        prompt = get_writer_prompt("unknown")
        self.assertNotIn("FormatOutPut", prompt)
        self.assertIn("Markdown 文本格式", prompt)


if __name__ == "__main__":
    unittest.main()
