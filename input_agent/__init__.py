from .agent import parse
from .validator import validate
from .form import run_form


def get_travel_request(mode: str = "llm", user_input: str | None = None) -> dict:
    """統一入口。

    mode="llm"  : 自然語言輸入，需要 vLLM server 運行中
    mode="form" : 逐欄 CLI 表單，不需要 vLLM

    回傳值：符合 input_agent JSON schema 的 dict
    """
    if mode == "llm":
        if user_input is None:
            user_input = input("輸入旅行需求：").strip()
        return parse(user_input)
    elif mode == "form":
        return run_form()
    else:
        raise ValueError(f"mode 必須是 'llm' 或 'form'，收到：{mode!r}")
