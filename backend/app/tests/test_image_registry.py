import os
import tempfile
import unittest

from app.core.image_registry import ImageRegistry
from app.tools.base_interpreter import BaseCodeInterpreter


class DummyInterpreter(BaseCodeInterpreter):
    async def initialize(self):
        ...

    async def _pre_execute_code(self):
        ...

    async def execute_code(self, code: str):
        return "", False, ""

    async def cleanup(self):
        ...

    async def get_created_images(self, section: str):
        return []


class TestImageRegistry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_register_and_validate(self):
        with open(os.path.join(self.work_dir, "eda_dist.png"), "wb"):
            pass

        registry = ImageRegistry(self.work_dir)
        registry.register("eda", ["eda_dist.png", "missing.png"])

        self.assertTrue(os.path.exists(os.path.join(self.work_dir, "images.json")))

        content, missing = registry.validate(
            "![图](eda_dist.png)\n![缺失](missing.png)"
        )
        self.assertEqual(missing, ["missing.png"])
        self.assertIn("eda_dist.png", content)
        self.assertIn("TODO", content)
        self.assertNotIn("![缺失](missing.png)", content)

    def test_section_output_roundtrip(self):
        interpreter = DummyInterpreter("task", self.work_dir, notebook_serializer=None)
        interpreter.add_section("eda")
        interpreter.record_execution_output("mean=1")

        self.assertEqual(interpreter.get_code_output("eda"), "mean=1")
        # 未产生输出的 section 不应抛异常
        self.assertEqual(interpreter.get_code_output("ques1"), "")


if __name__ == "__main__":
    unittest.main()
