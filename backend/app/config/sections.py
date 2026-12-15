"""论文章节顺序的唯一读取入口。

章节顺序写在 app/config/md_template.toml 的 ``section_order`` 里，核心流程
（core/flows.py、models/user_output.py）一律通过本模块派生，不再各自硬编码顺序。
``"ques{n}"`` 占位符按题目数量展开为 ques1..quesN。
"""

import os
import tomllib

MD_TEMPLATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "md_template.toml")

# 题目章节占位符，按 ques_count 展开
QUESTION_PLACEHOLDER = "ques{n}"


def load_section_order() -> list[str]:
    """读取配置源中的章节顺序（含 ques{n} 占位符）"""
    with open(MD_TEMPLATE_PATH, "rb") as f:
        order = tomllib.load(f).get("section_order")
    if not order:
        raise ValueError(f"{MD_TEMPLATE_PATH} 缺少 section_order 配置")
    return list(order)


def is_question_section(key: str) -> bool:
    """是否为问题章节（ques1、ques2...），ques_count 是元数据不算章节"""
    return key.startswith("ques") and key != "ques_count"


def question_keys(ques_count: int) -> list[str]:
    """问题章节的键：问题1..问题N"""
    return [f"ques{i}" for i in range(1, ques_count + 1)]


def expand_section_order(ques_count: int) -> list[str]:
    """按题目数量展开章节顺序，得到最终的论文成稿顺序"""
    keys: list[str] = []
    for key in load_section_order():
        if key == QUESTION_PLACEHOLDER:
            keys.extend(question_keys(ques_count))
        else:
            keys.append(key)
    return keys
