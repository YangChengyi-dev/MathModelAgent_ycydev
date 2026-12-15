import os
import tempfile
import unittest

from app.core.agents.coder_agent import CoderAgent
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

    def test_caption_from_coder_used_and_fallback_to_filename(self):
        for name in ("feature_correlation.png", "eda_dist.png"):
            with open(os.path.join(self.work_dir, name), "wb"):
                pass

        registry = ImageRegistry(self.work_dir)
        registry.register(
            "eda",
            ["feature_correlation.png", "eda_dist.png"],
            {"feature_correlation.png": "特征相关性热力图", "eda_dist.png": "  "},
        )

        captions = {item["filename"]: item["caption"] for item in registry.images}
        # 代码手回传的图题优先
        self.assertEqual(captions["feature_correlation.png"], "特征相关性热力图")
        # 模型没给图题时回退文件名派生
        self.assertEqual(captions["eda_dist.png"], "eda dist")
        # Writer 的选图提示里带的是真实图题
        self.assertIn("特征相关性热力图", registry.to_prompt())

    def test_record_image_captions_tool_arguments(self):
        coder = CoderAgent(
            task_id="task", model=None, work_dir=self.work_dir, code_interpreter=None
        )

        registered = coder._record_image_captions(
            '{"captions": [{"filename": "a.png", "caption": "残差图"}, '
            '{"filename": "", "caption": "无文件名"}]}'
        )
        self.assertEqual(registered, 1)
        self.assertEqual(coder.image_captions, {"a.png": "残差图"})
        # 非法 JSON 不应抛异常
        self.assertEqual(coder._record_image_captions("not json"), 0)


if __name__ == "__main__":
    unittest.main()
