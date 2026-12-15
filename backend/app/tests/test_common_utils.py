import os
import tempfile
import unittest
from unittest import mock

from app.config.setting import settings
from app.schemas.enums import CompTemplate
from app.utils.common_utils import (
    get_config_template,
    get_docx_reference_doc,
    split_footnotes,
)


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


class TestDocxReferenceDoc(unittest.TestCase):
    def test_empty_config_returns_none(self):
        with mock.patch.object(settings, "DOCX_REFERENCE_DOC", ""):
            self.assertIsNone(get_docx_reference_doc())

    def test_missing_file_falls_back(self):
        # 日志用的是 loguru，这里只校验回退结果
        with mock.patch.object(settings, "DOCX_REFERENCE_DOC", "/nope/template.docx"):
            self.assertIsNone(get_docx_reference_doc())

    def test_existing_file_returns_absolute_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "template.docx")
            with open(path, "wb"):
                pass
            with mock.patch.object(settings, "DOCX_REFERENCE_DOC", path):
                self.assertEqual(get_docx_reference_doc(), os.path.abspath(path))


if __name__ == "__main__":
    unittest.main()
