import json
import argparse
from agent import parse
from validator import validate
from form import run_form

# 預設測試案例（Agent 模式使用）
TEST_CASES = [
    # 基本
    "現在要從台北車站去北投",
    "明天早上九點從台北車站去北投，有點趕，不要搭計程車",
    "下午三點從信義區去松山機場，預算不超過一百塊，希望四點前到",
    "馬上從內湖去板橋，有個會議十點一定不能遲到，只想搭捷運",
    "從中山站去淡水，隨便，不趕時間",
    "現在從南港去西門，越快越好，錢不是問題",
    # 複雜：多人
    "我跟兩個朋友要從師大夜市去饒河街夜市，想省錢，不要騎車",
    "帶老婆小孩共四個人，明天上午十點從板橋出發去動物園，希望一個小時內到",
    # 複雜：多重條件
    "週五傍晚六點從新竹高鐵站去台北信義區，預算每人兩百元以內，不要超過一個半小時",
    "現在從松山機場去士林，有兩件大行李不方便騎車，最快的方式是什麼",
    # 複雜：模糊時間
    "今天晚上吃完飯大概九點從永康街去淡水老街看夜景，不趕時間，越省越好",
    "明天一早從基隆去台北101，希望十點前到可以開會",
    # 複雜：其他偏好
    "現在從台北車站去桃園機場，有兩件大行李，不方便騎車也不想走太多路",
    "帶輪椅的家人從大安站去榮總，需要無障礙設施，不要轉車太多次",
    "我懷孕了，從永和去台大醫院複診，希望舒適一點，不想站著搭車",
    "從信義區去林口，帶了一隻大狗，不能搭捷運，預算三百以內",
    "今晚從板橋去台北小巨蛋看演唱會，散場大概十一點再回板橋，越便宜越好，回程不介意等",
    "明天下午兩點帶三個國小小孩從台北車站去兒童新樂園，不要太複雜的路線，小孩容易累",
]


def print_result(result: dict, errors: list[str]):
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        print("❌ 格式驗證失敗：")
        for e in errors:
            print(f"   - {e}")
    else:
        print("✅ 格式驗證通過")


def run_manual():
    print("=== 手動模式 ===")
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

        result = parse(user_input)
        errors = validate(result)
        print()
        print_result(result, errors)
        print()


def run_agent(output_file: str | None = None):
    print("=== Agent 模式 ===")
    print(f"共 {len(TEST_CASES)} 個測試案例\n")

    passed = 0
    all_results = []

    for i, text in enumerate(TEST_CASES, 1):
        print(f"[{i}/{len(TEST_CASES)}] {text}")
        result = parse(text)
        errors = validate(result)
        print_result(result, errors)
        print()

        all_results.append({"input": text, "output": result, "valid": len(errors) == 0})
        if not errors:
            passed += 1

    print(f"結果：{passed}/{len(TEST_CASES)} 通過")

    if output_file:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(all_results, f, ensure_ascii=False, indent=2)
        print(f"已儲存至 {output_file}")


def main():
    parser = argparse.ArgumentParser(description="Input Agent 測試工具")
    parser.add_argument(
        "--mode",
        choices=["manual", "agent", "form"],
        default="manual",
        help="manual：自然語言輸入（需要 vLLM）；agent：自動測試；form：逐欄填寫（不需要 vLLM）"
    )
    parser.add_argument(
        "--output",
        default=None,
        help="agent 模式：將所有結果儲存成 JSON 檔，例如 --output results.json"
    )
    args = parser.parse_args()

    if args.mode == "manual":
        run_manual()
    elif args.mode == "agent":
        run_agent(output_file=args.output)
    else:
        result = run_form()
        errors = validate(result)
        print()
        print_result(result, errors)


if __name__ == "__main__":
    main()
