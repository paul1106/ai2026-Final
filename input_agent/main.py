import json
import argparse
from . import get_travel_request
from .validator import validate


def _print_result(result: dict, errors: list[str]):
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        print("❌ 格式驗證失敗：")
        for e in errors:
            print(f"   - {e}")
    else:
        print("✅ 格式驗證通過")


def run_manual():
    print("=== LLM 模式 ===")
    print("輸入旅行需求，按 Enter 送出（輸入 quit 離開）\n")
    while True:
        try:
            user_input = input("輸入：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n離開")
            break
        if user_input.lower() == "quit":
            break
        if not user_input:
            continue
        result = get_travel_request(mode="llm", user_input=user_input)
        errors = validate(result)
        print()
        _print_result(result, errors)
        print()


def main():
    parser = argparse.ArgumentParser(description="Input Agent")
    parser.add_argument(
        "--mode",
        choices=["llm", "form"],
        default="llm",
        help="llm：自然語言輸入（需要 vLLM）；form：逐欄填寫（不需要 vLLM）",
    )
    args = parser.parse_args()

    if args.mode == "llm":
        run_manual()
    else:
        result = get_travel_request(mode="form")
        errors = validate(result)
        print()
        _print_result(result, errors)


if __name__ == "__main__":
    main()
