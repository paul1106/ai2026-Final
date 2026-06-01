import json
import datetime
from openai import OpenAI
from .schema import EXTRACT_TOOL
from .prompt import SYSTEM_PROMPT, FEW_SHOT_EXAMPLES

CLIENT = OpenAI(
    base_url="http://localhost:8000/v1",
    api_key="token"
)
MODEL = "Qwen/Qwen3.5-9B"


def _build_time_period(dt_str: str | None) -> str:
    if dt_str is None:
        now = datetime.datetime.now()
    else:
        now = datetime.datetime.fromisoformat(dt_str)

    hour = now.hour
    if 7 <= hour < 9:
        return "morning_rush"
    elif 9 <= hour < 17:
        return "afternoon"
    elif 17 <= hour < 20:
        return "evening_rush"
    else:
        return "night"


def _to_output(args: dict, raw_input: str) -> dict:
    return {
        "origin": {
            "name": args["origin_name"],
            "lat": None,
            "lng": None,
        },
        "destination": {
            "name": args["destination_name"],
            "lat": None,
            "lng": None,
        },
        "departure_time": {
            "datetime": args.get("departure_datetime"),
            "is_asap": args["is_asap"],
        },
        "arrival_time": {
            "datetime": args.get("arrival_datetime"),
            "is_deadline": args["is_deadline"],
        },
        "preferences": {
            "urgency": args["urgency"],
            "priority": args["priority"],
            "max_budget_twd": args.get("max_budget_twd"),
            "max_duration_min": args.get("max_duration_min"),
            "avoid_modes": args["avoid_modes"],
            "preferred_modes": args["preferred_modes"],
            "num_passengers": args.get("num_passengers"),
            "other_preferences": args.get("other_preferences", []),
        },
        "context": {
            "time_period": _build_time_period(args.get("departure_datetime")),
            "raw_input": raw_input,
        },
    }


def parse(user_input: str) -> dict:
    messages = (
        [{"role": "system", "content": SYSTEM_PROMPT}]
        + FEW_SHOT_EXAMPLES
        + [{"role": "user", "content": user_input}]
    )

    response = CLIENT.chat.completions.create(
        model=MODEL,
        messages=messages,
        tools=[EXTRACT_TOOL],
        tool_choice={"type": "function", "function": {"name": "extract_travel_request"}},
        temperature=0.0,
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )

    tool_call = response.choices[0].message.tool_calls[0]
    args = json.loads(tool_call.function.arguments)
    return _to_output(args, user_input)


if __name__ == "__main__":
    tests = [
        "現在要從台北車站去北投",
        "明天早上九點從台北車站去北投，有點趕，不要搭計程車",
        "下午三點從信義區去松山機場，預算不超過一百塊，希望四點前到",
        "馬上從內湖去板橋，有個會議十點一定不能遲到，只想搭捷運",
    ]

    for text in tests:
        print(f"輸入：{text}")
        result = parse(text)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print("-" * 60)
