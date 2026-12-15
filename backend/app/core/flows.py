from app.config.sections import (
    expand_section_order,
    is_question_section,
    load_section_order,
)
from app.models.user_output import UserOutput
from app.tools.base_interpreter import BaseCodeInterpreter
from app.core.agents.modeler_agent import ModelerToCoder

# 写作阶段（不含代码手参与）各章节的写作要求，顺序由 md_template.toml 的 section_order 决定
WRITE_SECTION_SUFFIX: dict[str, str] = {
    "firstPage": "，撰写标题，摘要，关键词",
    "RepeatQues": "，撰写问题重述",
    "analysisQues": "，撰写问题分析",
    "modelAssumption": "，撰写模型假设",
    "symbol": "，撰写符号说明部分",
    "judge": "，撰写模型的评价部分",
}

# 不需要问题背景的章节
NO_BG_WRITE_SECTIONS = {"symbol", "judge"}


class Flows:
    def __init__(self, questions: dict[str, str | int]):
        self.flows: dict[str, dict] = {}
        self.questions: dict[str, str | int] = questions

    def set_flows(self, ques_count: int):
        self.flows = {key: {} for key in expand_section_order(ques_count)}

    def get_solution_flows(
        self, questions: dict[str, str | int], modeler_response: ModelerToCoder
    ):
        questions_quesx = {
            key: value
            for key, value in questions.items()
            if is_question_section(key)
        }
        ques_flow = {
            key: {
                "coder_prompt": f"""
                        参考建模手给出的解决方案{modeler_response.questions_solution[key]}
                        完成如下问题{value}
                    """,
            }
            for key, value in questions_quesx.items()
        }
        flows = {
            "eda": {
                # TODO ： 获取当前路径下的所有数据集
                "coder_prompt": f"""
                        参考建模手给出的解决方案{modeler_response.questions_solution["eda"]}
                        对当前目录下数据进行EDA分析(数据清洗,可视化),清洗后的数据保存当前目录下,**不需要复杂的模型**
                    """,
            },
            **ques_flow,
            "sensitivity_analysis": {
                "coder_prompt": f"""
                        参考建模手给出的解决方案{modeler_response.questions_solution["sensitivity_analysis"]}
                        完成敏感性分析
                    """,
            },
        }
        return flows

    def get_write_flows(
        self, user_output: UserOutput, config_template: dict, bg_ques_all: str
    ):
        model_build_solve = user_output.get_model_build_solve()
        flows: dict[str, str] = {}
        for key in load_section_order():
            suffix = WRITE_SECTION_SUFFIX.get(key)
            if suffix is None:
                continue
            prefix = "" if key in NO_BG_WRITE_SECTIONS else f"问题背景{bg_ques_all},"
            flows[key] = f"""{prefix}不需要编写代码,根据模型的求解的信息{model_build_solve}，按照如下模板撰写：{config_template[key]}{suffix}"""
        return flows

    def get_writer_prompt(
        self,
        key: str,
        coder_response: str,
        code_interpreter: BaseCodeInterpreter,
        config_template: dict,
    ) -> str:
        """根据不同的key生成对应的writer_prompt

        Args:
            key: 任务类型
            coder_response: 代码执行结果

        Returns:
            str: 生成的writer_prompt
        """
        code_output = code_interpreter.get_code_output(key)

        bgc = self.questions["background"]
        solution_section_keys = {
            "eda",
            *self.get_questions_quesx_keys(),
            "sensitivity_analysis",
        }
        if key not in solution_section_keys:
            raise ValueError(f"未知的任务类型: {key}")

        return f"""
                    问题背景{bgc},不需要编写代码,代码手得到的结果{coder_response},{code_output},按照如下模板撰写：{config_template[key]}
                """

    def get_questions_quesx_keys(self) -> list[str]:
        """获取问题1,2...的键"""
        return list(self.get_questions_quesx().keys())

    def get_questions_quesx(self) -> dict[str, str]:
        """获取问题1,2,3...的键值对"""
        # 获取所有以 "ques" 开头的键值对
        questions_quesx = {
            key: value
            for key, value in self.questions.items()
            if is_question_section(key)
        }
        return questions_quesx

    def get_seq(self, ques_count: int) -> dict[str, str]:
        return {key: "" for key in expand_section_order(ques_count)}
