from datetime import datetime

VALID_URGENCY = {"low", "medium", "high"}
VALID_PRIORITY = {"time", "cost", "balanced", "reliable"}
VALID_MODES = {"mrt", "bus", "bike", "shared_car", "taxi"}
VALID_TIME_PERIOD = {"morning_rush", "afternoon", "evening_rush", "night"}


def _check_iso8601(value: str) -> bool:
    try:
        datetime.fromisoformat(value)
        return True
    except ValueError:
        return False


def validate(output: dict) -> list[str]:
    """回傳錯誤訊息列表，空列表代表驗證通過。"""
    errors = []

    # origin
    origin = output.get("origin", {})
    if not isinstance(origin.get("name"), str) or not origin["name"]:
        errors.append("origin.name 必須是非空字串")

    # destination
    dest = output.get("destination", {})
    if not isinstance(dest.get("name"), str) or not dest["name"]:
        errors.append("destination.name 必須是非空字串")

    # departure_time
    dep = output.get("departure_time", {})
    if dep.get("datetime") is not None and not _check_iso8601(dep["datetime"]):
        errors.append("departure_time.datetime 格式錯誤，需為 ISO 8601")
    if not isinstance(dep.get("is_asap"), bool):
        errors.append("departure_time.is_asap 必須是 boolean")

    # arrival_time
    arr = output.get("arrival_time", {})
    if arr.get("datetime") is not None and not _check_iso8601(arr["datetime"]):
        errors.append("arrival_time.datetime 格式錯誤，需為 ISO 8601")
    if not isinstance(arr.get("is_deadline"), bool):
        errors.append("arrival_time.is_deadline 必須是 boolean")

    # preferences
    pref = output.get("preferences", {})
    if pref.get("urgency") not in VALID_URGENCY:
        errors.append(f"preferences.urgency 必須是 {VALID_URGENCY}")
    if pref.get("priority") not in VALID_PRIORITY:
        errors.append(f"preferences.priority 必須是 {VALID_PRIORITY}")
    if pref.get("max_budget_twd") is not None and not isinstance(pref["max_budget_twd"], int):
        errors.append("preferences.max_budget_twd 必須是整數或 null")
    if pref.get("max_duration_min") is not None and not isinstance(pref["max_duration_min"], int):
        errors.append("preferences.max_duration_min 必須是整數或 null")

    invalid_avoid = set(pref.get("avoid_modes", [])) - VALID_MODES
    if invalid_avoid:
        errors.append(f"preferences.avoid_modes 含無效運具：{invalid_avoid}")

    invalid_preferred = set(pref.get("preferred_modes", [])) - VALID_MODES
    if invalid_preferred:
        errors.append(f"preferences.preferred_modes 含無效運具：{invalid_preferred}")

    if pref.get("num_passengers") is not None and (
        not isinstance(pref["num_passengers"], int) or pref["num_passengers"] < 1
    ):
        errors.append("preferences.num_passengers 必須是正整數或 null")

    if not isinstance(pref.get("other_preferences", []), list):
        errors.append("preferences.other_preferences 必須是陣列")
    elif not all(isinstance(x, str) for x in pref.get("other_preferences", [])):
        errors.append("preferences.other_preferences 每個元素必須是字串")

    # context
    ctx = output.get("context", {})
    if ctx.get("time_period") not in VALID_TIME_PERIOD:
        errors.append(f"context.time_period 必須是 {VALID_TIME_PERIOD}")
    if ctx.get("raw_input") is not None and not isinstance(ctx.get("raw_input"), str):
        errors.append("context.raw_input 必須是字串或 null")

    return errors
