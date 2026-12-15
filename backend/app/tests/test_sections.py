import unittest

from app.config.sections import (
    QUESTION_PLACEHOLDER,
    expand_section_order,
    is_question_section,
    load_section_order,
    question_keys,
)
from app.core.flows import Flows
from app.models.user_output import UserOutput
from app.schemas.enums import CompTemplate
from app.utils.common_utils import get_config_template


class TestSectionOrder(unittest.TestCase):
    def test_placeholder_expanded_by_question_count(self):
        self.assertEqual(
            expand_section_order(3),
            [
                "firstPage",
                "RepeatQues",
                "analysisQues",
                "modelAssumption",
                "symbol",
                "eda",
                "ques1",
                "ques2",
                "ques3",
                "sensitivity_analysis",
                "judge",
            ],
        )

    def test_zero_question_count_drops_question_sections(self):
        order = expand_section_order(0)
        self.assertEqual(order, [key for key in order if not is_question_section(key)])

    def test_question_keys(self):
        self.assertEqual(question_keys(2), ["ques1", "ques2"])

    def test_user_output_seq_derives_from_single_source(self):
        for ques_count in (1, 3, 6):
            self.assertEqual(
                UserOutput(work_dir=".", ques_count=ques_count).seq,
                expand_section_order(ques_count),
            )

    def test_flows_seq_derives_from_single_source(self):
        flows = Flows({"background": "bg"})
        self.assertEqual(
            list(flows.get_seq(2).keys()),
            expand_section_order(2),
        )
        flows.set_flows(2)
        self.assertEqual(list(flows.flows.keys()), expand_section_order(2))

    def test_every_section_has_template(self):
        template = get_config_template(CompTemplate.CHINA)
        # 配置源里的非问题章节都要有对应模板
        for key in load_section_order():
            if key == QUESTION_PLACEHOLDER:
                continue
            self.assertIn(key, template)
        # 问题章节的模板按 ques1..quesN 提供
        for key in question_keys(6):
            self.assertIn(key, template)

    def test_section_order_not_leaked_into_template(self):
        # /writer_seque 直接返回模板键，section_order 不能混进去
        self.assertNotIn("section_order", get_config_template(CompTemplate.CHINA))


if __name__ == "__main__":
    unittest.main()
