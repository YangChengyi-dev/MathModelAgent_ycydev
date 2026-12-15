import unittest

from app.schemas.enums import CompTemplate
from app.utils.common_utils import get_config_template, split_footnotes


class TestCommonUtils(unittest.TestCase):
    def test_split_footnotes(self):
        text = "Example[^1]\n\n[^1]: Footnote content"
        main, notes = split_footnotes(text)
        self.assertEqual(main, "Example")
        self.assertEqual(notes, [("1", "Footnote content")])


class TestGetConfigTemplate(unittest.TestCase):
    def test_china_template_loaded(self):
        template = get_config_template(CompTemplate.CHINA)
        self.assertIsInstance(template, dict)
        self.assertIn("firstPage", template)

    def test_unsupported_template_falls_back_to_china(self):
        # 未支持模板不再返回 None，而是显式回退 CHINA
        self.assertEqual(
            get_config_template(CompTemplate.AMERICAN),
            get_config_template(CompTemplate.CHINA),
        )


if __name__ == "__main__":
    unittest.main()
