"""純 CLI 表單模式，不需要 vLLM，逐欄手動填寫。"""

import json
import datetime


MODE_LABELS = {
    "mrt": "捷運",
    "bus": "公車",
    "bike": "共享單車（YouBike）",
    "shared_car": "LINE GO 共享汽車",
    "taxi": "LINE GO 計程車",
}


def _ask(prompt: str) -> str:
    """讀一行輸入，Ctrl+C 視為離開。"""
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print("\n離開")
        raise SystemExit


def _choose(title: str, options: list[str], allow_skip: bool = False) -> str:
    """單選選單，回傳選到的值。最後一個選項永遠是「自行輸入」。"""
    print(f"\n{title}")
    for i, opt in enumerate(options, 1):
        print(f"  [{i}] {opt}")
    print(f"  [{len(options) + 1}] 自行輸入")
    if allow_skip:
        print(f"  [0] 略過（不填）")

    while True:
        raw = _ask("選擇：")
        if allow_skip and raw == "0":
            return ""
        if raw.isdigit():
            idx = int(raw)
            if 1 <= idx <= len(options):
                return options[idx - 1]
            if idx == len(options) + 1:
                return _ask("請輸入：")
        print("  請輸入有效的選項編號")


def _multiselect(title: str, options: list[str]) -> list[str]:
    """多選選單，以逗號分隔編號，直接 Enter 代表不選。"""
    print(f"\n{title}")
    for i, opt in enumerate(options, 1):
        label = MODE_LABELS.get(opt, opt)
        print(f"  [{i}] {label}")
    print("  直接 Enter：不選任何項目")

    while True:
        raw = _ask("選擇（可多選，逗號分隔，例如 1,3）：")
        if not raw:
            return []
        parts = [p.strip() for p in raw.split(",")]
        if all(p.isdigit() and 1 <= int(p) <= len(options) for p in parts):
            return [options[int(p) - 1] for p in parts]
        print("  請輸入有效的編號")


def _ask_datetime(prompt: str) -> tuple[str | None, bool]:
    """回傳 (ISO datetime 字串 or None, is_asap)。"""
    choice = _choose(prompt, ["現在 / 馬上出發", "指定時間"])
    if choice == "現在 / 馬上出發":
        return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), True
    if not choice:
        return None, False
    raw = _ask("請輸入時間（格式：YYYY-MM-DD HH:MM，例如 2026-06-01 09:00）：")
    try:
        dt = datetime.datetime.strptime(raw, "%Y-%m-%d %H:%M")
        return dt.strftime("%Y-%m-%dT%H:%M:%S"), False
    except ValueError:
        print("  格式錯誤，略過時間")
        return None, False


def _build_time_period(dt_str: str | None) -> str:
    now = datetime.datetime.fromisoformat(dt_str) if dt_str else datetime.datetime.now()
    h = now.hour
    if 7 <= h < 9:
        return "morning_rush"
    elif 9 <= h < 17:
        return "afternoon"
    elif 17 <= h < 20:
        return "evening_rush"
    else:
        return "night"


def run_form() -> dict:
    print("\n=== 表單模式（不需要 AI）===")
    print("逐步填寫旅行需求，直接 Enter 可略過非必填欄位\n")

    # 起點
    origin = _ask("起點地名：")
    while not origin:
        print("  起點為必填")
        origin = _ask("起點地名：")

    # 終點
    destination = _ask("終點地名：")
    while not destination:
        print("  終點為必填")
        destination = _ask("終點地名：")

    # 出發時間
    dep_dt, is_asap = _ask_datetime("出發時間")

    # 抵達時間
    print("\n預期抵達時間")
    arr_choice = _choose("是否有抵達時間需求？", ["不指定", "指定抵達時間"], allow_skip=False)
    arr_dt = None
    is_deadline = False
    if arr_choice == "指定抵達時間":
        raw = _ask("請輸入抵達時間（格式：YYYY-MM-DD HH:MM）：")
        try:
            dt = datetime.datetime.strptime(raw, "%Y-%m-%d %H:%M")
            arr_dt = dt.strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            print("  格式錯誤，略過")
        if arr_dt:
            dl = _choose("這個時間是？", ["希望到（偏好）", "一定要到（硬性限制）"])
            is_deadline = dl == "一定要到（硬性限制）"

    # 緊急程度
    urgency = _choose("緊急程度", ["low — 不趕時間", "medium — 普通", "high — 很趕"])
    urgency = urgency.split(" ")[0]

    # 優先考量
    priority = _choose(
        "最在意哪個維度？",
        ["time — 最快", "cost — 最省錢", "balanced — 均衡", "reliable — 最穩定"]
    )
    priority = priority.split(" ")[0]

    # 預算
    budget_choice = _choose("費用上限", ["不限制"], allow_skip=False)
    max_budget = None
    if budget_choice != "不限制":
        raw = budget_choice if budget_choice.isdigit() else _ask("請輸入金額（新台幣整數）：")
        max_budget = int(raw) if raw.isdigit() else None

    # 時間上限
    duration_choice = _choose("行程時間上限", ["不限制"], allow_skip=False)
    max_duration = None
    if duration_choice != "不限制":
        raw = duration_choice if duration_choice.isdigit() else _ask("請輸入分鐘數（整數）：")
        max_duration = int(raw) if raw.isdigit() else None

    # 避免運具
    all_modes = list(MODE_LABELS.keys())
    avoid_modes = _multiselect("不想搭哪些運具？", all_modes)

    # 偏好運具
    preferred_modes = _multiselect("特別想搭哪些運具？", all_modes)

    # 人數
    raw = _ask("\n旅行人數（含自己，直接 Enter 略過）：")
    num_passengers = int(raw) if raw.isdigit() and int(raw) >= 1 else None

    # 其他偏好
    print("\n其他偏好或限制（每行一條，直接 Enter 結束）")
    other_preferences = []
    while True:
        line = _ask(f"  [{len(other_preferences) + 1}] ")
        if not line:
            break
        other_preferences.append(line)

    result = {
        "origin": {"name": origin, "lat": None, "lng": None},
        "destination": {"name": destination, "lat": None, "lng": None},
        "departure_time": {"datetime": dep_dt, "is_asap": is_asap},
        "arrival_time": {"datetime": arr_dt, "is_deadline": is_deadline},
        "preferences": {
            "urgency": urgency,
            "priority": priority,
            "max_budget_twd": max_budget,
            "max_duration_min": max_duration,
            "avoid_modes": avoid_modes,
            "preferred_modes": preferred_modes,
            "num_passengers": num_passengers,
            "other_preferences": other_preferences,
        },
        "context": {
            "time_period": _build_time_period(dep_dt),
            "raw_input": None,
        },
    }

    return result
