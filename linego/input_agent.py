"""Input agent for turning natural language travel requests into routing JSON.

The module is intentionally stdlib-only. It uses Gemini when GEMINI_API_KEY is
available, and falls back to a small deterministic parser so local smoke tests
can still run without network access.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
ENV_PATH = PROJECT_ROOT / ".env"
TAIPEI_TZ = timezone(timedelta(hours=8))
GEMINI_API_URL_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

VALID_URGENCY = {"low", "medium", "high"}
VALID_PRIORITY = {"time", "cost", "balanced", "reliable"}
VALID_MODES = {"mrt", "bus", "bike", "shared_car", "rental_car", "taxi", "walk", "motor", "transit"}
VALID_TIME_PERIOD = {"morning_rush", "afternoon", "evening_rush", "night"}

MODE_LABELS = {
    "mrt": "捷運",
    "bus": "公車",
    "bike": "YouBike / 騎車",
    "shared_car": "LINE GO 租車",
    "rental_car": "LINE GO 租車",
    "taxi": "計程車",
    "walk": "步行",
    "motor": "機車",
    "transit": "大眾運輸",
}

CHINESE_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "兩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


def _load_env_file(path: Path = ENV_PATH) -> None:
    if not path.exists():
        return
    with path.open("r", encoding="utf-8") as file:
        for raw_line in file:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def _http_post_json(
    url: str,
    params: dict[str, Any],
    payload: dict[str, Any],
    timeout: int = 18,
) -> dict[str, Any]:
    query = urllib.parse.urlencode(params)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{url}?{query}" if query else url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _now_taipei() -> datetime:
    return datetime.now(TAIPEI_TZ)


def _to_local_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TAIPEI_TZ)
    return dt.astimezone(TAIPEI_TZ).replace(tzinfo=None).isoformat(timespec="seconds")


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TAIPEI_TZ)
    return dt.astimezone(TAIPEI_TZ)


def _build_time_period(dt_str: str | None) -> str:
    dt = _parse_iso_datetime(dt_str) or _now_taipei()
    hour = dt.hour
    if 7 <= hour < 9:
        return "morning_rush"
    if 9 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 20:
        return "evening_rush"
    return "night"


def _extract_json_object(text: str) -> Any:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\})", stripped, flags=re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(1))


def _normalize_space(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _none_if_blank(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().lower() in {"", "null", "none", "unknown", "未知"}:
        return None
    return value


def _as_int(value: Any) -> int | None:
    value = _none_if_blank(value)
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            return int(stripped)
        return _zh_number_to_int(stripped)
    return None


def _dedupe_modes(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    result: list[str] = []
    for value in values:
        mode = str(value).strip()
        if mode in VALID_MODES and mode not in result:
            result.append(mode)
    return result


def _zh_number_to_int(text: str) -> int | None:
    text = text.strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)

    total = 0
    section = 0
    number = 0
    unit_map = {"十": 10, "百": 100, "千": 1000}
    used = False
    for char in text:
        if char in CHINESE_DIGITS:
            number = CHINESE_DIGITS[char]
            used = True
        elif char in unit_map:
            used = True
            unit = unit_map[char]
            section += (number or 1) * unit
            number = 0
        else:
            return None
    total = section + number
    return total if used else None


def _text_number_pattern() -> str:
    return r"(?:\d+|[零〇一二兩三四五六七八九十百千]+)"


def _extract_number(match_text: str) -> int | None:
    return _as_int(re.sub(r"[^\d零〇一二兩三四五六七八九十百千]", "", match_text))


def _extract_places(text: str) -> tuple[str, str]:
    patterns = [
        r"從\s*(?P<origin>.+?)(?:出發)?\s*(?:到|去|前往)\s*(?P<dest>.+?)(?=$|[，,。；;])",
        r"(?P<origin>.+?)\s*(?:到|去|前往)\s*(?P<dest>.+?)(?=$|[，,。；;])",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        origin = _clean_place(match.group("origin"), is_origin=True)
        dest = _clean_place(match.group("dest"), is_origin=False)
        if origin and dest:
            return origin, dest
    return "", ""


def _clean_place(value: str, is_origin: bool) -> str:
    text = _normalize_space(value)
    text = re.sub(r"^(我想|我要|請幫我|幫我|帶[^，,。；;]*?，|帶[^，,。；;]*?、)", "", text)
    text = re.sub(r"^(現在|馬上|立刻|今天|今晚|明天|後天|週[一二三四五六日天]|星期[一二三四五六日天])", "", text)
    text = re.sub(r"^(早上|上午|中午|下午|傍晚|晚上|一早|大概|約|差不多)", "", text)
    text = re.sub(rf"^{_text_number_pattern()}[點時](半|\d{{1,2}}分?)?", "", text)
    text = text.strip(" ，,。；;")
    if not is_origin:
        text = re.split(
            r"(?:看|開會|吃飯|散步|玩|參加|搭車|複診|，|,|。|；|;)",
            text,
            maxsplit=1,
        )[0].strip()
    return text


def _weekday_delta(text: str, today: datetime) -> int | None:
    match = re.search(r"(?:週|星期)([一二三四五六日天])", text)
    if not match:
        return None
    weekday_map = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
    target = weekday_map[match.group(1)]
    delta = (target - today.weekday()) % 7
    return delta


def _extract_hour_minute(text: str) -> tuple[int | None, int]:
    minute = 0
    hour: int | None = None

    numeric = re.search(r"(?P<h>\d{1,2})[:：](?P<m>\d{2})", text)
    if numeric:
        hour = int(numeric.group("h"))
        minute = int(numeric.group("m"))
    else:
        match = re.search(rf"(?P<h>{_text_number_pattern()})\s*(?:點|時)(?P<half>半)?", text)
        if match:
            hour = _as_int(match.group("h"))
            minute = 30 if match.group("half") else 0

    if hour is None:
        if "一早" in text or "早上" in text or "上午" in text:
            hour = 8
        elif "中午" in text:
            hour = 12
        elif "下午" in text:
            hour = 15
        elif "傍晚" in text:
            hour = 18
        elif "晚上" in text or "今晚" in text:
            hour = 21

    if hour is None:
        return None, 0

    if re.search(r"(下午|傍晚|晚上|今晚)", text) and 1 <= hour < 12:
        hour += 12
    if re.search(r"(凌晨)", text) and hour == 12:
        hour = 0
    return min(hour, 23), min(minute, 59)


def _extract_datetime(text: str, base: datetime | None = None) -> str | None:
    now = base or _now_taipei()
    date = now.date()

    if "後天" in text:
        date = (now + timedelta(days=2)).date()
    elif "明天" in text:
        date = (now + timedelta(days=1)).date()
    elif "今天" in text or "今晚" in text:
        date = now.date()
    else:
        delta = _weekday_delta(text, now)
        if delta is not None:
            date = (now + timedelta(days=delta)).date()

    explicit_date = re.search(r"(?P<month>\d{1,2})[/-](?P<day>\d{1,2})", text)
    if explicit_date:
        year = now.year
        month = int(explicit_date.group("month"))
        day = int(explicit_date.group("day"))
        try:
            date = datetime(year, month, day, tzinfo=TAIPEI_TZ).date()
        except ValueError:
            pass

    hour, minute = _extract_hour_minute(text)
    has_date_word = bool(re.search(r"(今天|今晚|明天|後天|週[一二三四五六日天]|星期[一二三四五六日天]|\d{1,2}[/-]\d{1,2})", text))
    if hour is None and not has_date_word:
        return None
    if hour is None:
        hour = 9
    return _to_local_iso(datetime(date.year, date.month, date.day, hour, minute, tzinfo=TAIPEI_TZ))


def _departure_context(text: str) -> str:
    if "從" in text:
        before_from = text.split("從", 1)[0]
        if re.search(r"(現在|馬上|立刻|今天|今晚|明天|後天|週[一二三四五六日天]|星期[一二三四五六日天]|早上|上午|中午|下午|傍晚|晚上|一早|\d{1,2}[:：]\d{2}|[零〇一二兩三四五六七八九十百千]+點|\d+點)", before_from):
            return before_from
        return ""
    return re.split(r"(?:希望|不能遲到|前到|以前到|之前到|散場|回程)", text, maxsplit=1)[0]


def _extract_arrival_time(text: str, departure_datetime: str | None) -> tuple[str | None, bool]:
    deadline = bool(re.search(r"(前到|以前到|之前到|不能遲到|一定要到|準時)", text))
    if not deadline:
        return None, False

    match = re.search(rf"({_text_number_pattern()}(?:[:：]\d{{2}})?\s*(?:點|時)?(?:半)?)(?:前|以前|之前).*?(?:到|抵達)", text)
    target_text = match.group(1) if match else text
    base = _parse_iso_datetime(departure_datetime) or _now_taipei()
    arrival = _extract_datetime(target_text, base=base)
    if arrival is None:
        hour, minute = _extract_hour_minute(target_text)
        if hour is not None:
            arrival = _to_local_iso(base.replace(hour=hour, minute=minute, second=0, microsecond=0))
    else:
        arrival_dt = _parse_iso_datetime(arrival)
        if departure_datetime and arrival_dt and base.hour >= 12 and arrival_dt.hour < 12:
            arrival = _to_local_iso(arrival_dt + timedelta(hours=12))
    return arrival, True


def _extract_passengers(text: str) -> int:
    pattern = _text_number_pattern()
    for regex in [
        rf"(?:共|總共)?(?P<n>{pattern})\s*個人",
        rf"(?P<n>{pattern})\s*人",
    ]:
        match = re.search(regex, text)
        if match:
            parsed = _as_int(match.group("n"))
            if parsed and parsed > 0:
                return parsed

    match = re.search(rf"我跟(?P<n>{pattern})個(?:朋友|同學|家人)", text)
    if match:
        parsed = _as_int(match.group("n"))
        if parsed:
            return parsed + 1

    match = re.search(rf"帶(?P<n>{pattern})個(?:國小)?(?:小孩|孩子|朋友|家人)", text)
    if match:
        parsed = _as_int(match.group("n"))
        if parsed:
            return parsed + 1

    return 1


def _extract_budget(text: str) -> int | None:
    pattern = _text_number_pattern()
    match = re.search(rf"(?:預算|不超過).*?(?P<n>{pattern})\s*(?:元|塊)?", text)
    if not match:
        match = re.search(rf"(?P<n>{pattern})\s*(?:元|塊)?\s*(?:以內|內)", text)
    if not match:
        return None
    return _as_int(match.group("n"))


def _extract_duration(text: str) -> int | None:
    pattern = _text_number_pattern()
    match = re.search(rf"(?P<n>{pattern})\s*個?半?小時(?:內|以內|到)?", text)
    if match:
        hours = _as_int(match.group("n"))
        if hours:
            return hours * 60 + (30 if "半小時" in match.group(0) else 0)
    match = re.search(rf"(?P<n>{pattern})\s*分鐘(?:內|以內)?", text)
    if match:
        return _as_int(match.group("n"))
    return None


def _infer_urgency(text: str) -> str:
    if re.search(r"(不趕|隨便|慢慢|不急)", text):
        return "low"
    if re.search(r"(馬上|立刻|越快越好|最快|(?<!不)趕|不能遲到|一定要到|急)", text):
        return "high"
    return "medium"


def _infer_priority(text: str) -> str:
    if re.search(r"(不能遲到|一定要到|準時|可靠|不要轉車太多|轉車太多)", text):
        return "reliable"
    if re.search(r"(省錢|便宜|越省越好|預算|不超過|以內)", text):
        return "cost"
    if re.search(r"(不趕|隨便|不急)", text):
        return "balanced"
    if re.search(r"(越快越好|最快|(?<!不)趕|時間最短|快一點)", text):
        return "time"
    return "balanced"


def _extract_modes(text: str) -> tuple[list[str], list[str]]:
    avoid: list[str] = []
    preferred: list[str] = []

    negative_patterns = {
        "taxi": r"(不要|不想|不搭|避免|不能).{0,4}(計程車|小黃|叫車|taxi)",
        "mrt": r"(不要|不想|不搭|避免|不能).{0,4}(捷運|mrt)",
        "bus": r"(不要|不想|不搭|避免|不能).{0,4}(公車|巴士|bus)",
        "bike": r"(不要|不想|不騎|避免|不能|不方便).{0,4}(騎車|腳踏車|YouBike|youbike|單車|自行車|bike)",
        "shared_car": r"(不要|不想|避免|不能).{0,4}(共享汽車|租車|自駕|開車)",
        "walk": r"(不要|不想|不走|避免|不能).{0,6}(走路|步行|走太多路)",
        "motor": r"(不要|不想|不騎|避免|不能).{0,4}(機車|摩托|摩托車|motor|scooter)",
        "transit": r"(不要|不想|不搭|避免|不能).{0,4}(大眾運輸|公共運輸)",
    }
    positive_patterns = {
        "taxi": r"(想搭|搭|坐|叫|優先).{0,4}(計程車|小黃|叫車|taxi)",
        "mrt": r"(只想|想搭|搭|坐|優先).{0,4}(捷運|mrt)",
        "bus": r"(想搭|搭|坐|優先).{0,4}(公車|巴士|bus)",
        "bike": r"(想騎|騎|優先).{0,4}(腳踏車|YouBike|youbike|單車|自行車|bike)",
        "shared_car": r"(想租|租|自駕|共享汽車|開車)",
        "walk": r"(只想|只要|純|想|願意|可以|優先|比較|考慮).{0,8}(走路|步行|散步)|(?:走路|步行).{0,3}(和|或|跟|以及)",
        "motor": r"(想騎|騎|優先|想用|可以).{0,4}(機車|摩托|摩托車|motor|scooter)",
        "transit": r"(想搭|搭|坐|優先).{0,4}(大眾運輸|公共運輸)",
    }

    for mode, pattern in negative_patterns.items():
        if re.search(pattern, text, flags=re.IGNORECASE):
            avoid.append(mode)
    for mode, pattern in positive_patterns.items():
        if mode not in avoid and re.search(pattern, text, flags=re.IGNORECASE):
            preferred.append(mode)

    only_mode_patterns = {
        "walk": r"(只想|只要|只有|只|純|全程|一路|完全).{0,6}(走路|步行)|(?:走路|步行).{0,6}(全程|一路)",
        "bike": r"(只想|只要|只有|只|純).{0,4}(騎車|腳踏車|YouBike|youbike|單車|自行車|bike)",
        "motor": r"(只想|只要|只有|只|純).{0,4}(機車|摩托|摩托車|motor|scooter)",
        "shared_car": r"(只想|只要|只有|只|純).{0,4}(共享汽車|租車|自駕|開車)",
        "taxi": r"(只想|只要|只有|只|純).{0,4}(計程車|小黃|叫車|taxi)",
        "mrt": r"(只想|只要|只有|只|純).{0,4}(捷運|mrt)",
        "bus": r"(只想|只要|只有|只|純).{0,4}(公車|巴士|bus)",
    }
    exclusive_modes = ["taxi", "mrt", "bus", "bike", "shared_car", "walk", "motor"]
    for mode, pattern in only_mode_patterns.items():
        if re.search(pattern, text, flags=re.IGNORECASE):
            preferred = [mode]
            avoid_candidates = [item for item in exclusive_modes if item != mode]
            if mode == "shared_car":
                avoid_candidates = [item for item in avoid_candidates if item != "walk"]
            avoid.extend(avoid_candidates)
            if mode not in {"mrt", "bus"}:
                avoid.append("transit")
            break

    return _dedupe_modes(avoid), _dedupe_modes(preferred)


def _extract_other_preferences(text: str) -> list[str]:
    candidates = [
        ("少走路", r"(少走路|不想走太多路|不要走太多路)"),
        ("不要轉車太多次", r"(不要轉車太多|轉車太多|少轉車)"),
        ("需要無障礙設施", r"(輪椅|無障礙)"),
        ("有大件行李", r"(大行李|行李|行李箱)"),
        ("希望舒適", r"(舒適|不想站著|孕婦|懷孕)"),
        ("帶小孩", r"(小孩|孩子|國小)"),
        ("帶寵物", r"(寵物|狗|貓)"),
    ]
    result: list[str] = []
    for label, pattern in candidates:
        if re.search(pattern, text) and label not in result:
            result.append(label)
    return result


def _default_request(raw_input: str | None = None) -> dict[str, Any]:
    return {
        "origin": {"name": "", "lat": None, "lng": None},
        "destination": {"name": "", "lat": None, "lng": None},
        "departure_time": {"datetime": None, "is_asap": True},
        "arrival_time": {"datetime": None, "is_deadline": False},
        "preferences": {
            "num_passengers": 1,
            "priority": "balanced",
            "urgency": "medium",
            "max_budget_twd": None,
            "max_duration_min": None,
            "avoid_modes": [],
            "preferred_modes": [],
            "other_preferences": [],
        },
        "context": {
            "time_period": _build_time_period(None),
            "raw_input": raw_input,
            "parsing_source": "unknown",
            "warnings": [],
        },
    }


def _normalize_request(
    data: dict[str, Any],
    raw_input: str | None,
    source: str,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    result = _default_request(raw_input)

    origin = data.get("origin") if isinstance(data.get("origin"), dict) else {}
    destination = data.get("destination") if isinstance(data.get("destination"), dict) else {}
    departure = data.get("departure_time") if isinstance(data.get("departure_time"), dict) else {}
    arrival = data.get("arrival_time") if isinstance(data.get("arrival_time"), dict) else {}
    preferences = data.get("preferences") if isinstance(data.get("preferences"), dict) else {}

    result["origin"]["name"] = _normalize_space(origin.get("name") or data.get("origin_name"))
    result["destination"]["name"] = _normalize_space(destination.get("name") or data.get("destination_name"))
    result["origin"]["lat"] = _none_if_blank(origin.get("lat"))
    result["origin"]["lng"] = _none_if_blank(origin.get("lng"))
    result["destination"]["lat"] = _none_if_blank(destination.get("lat"))
    result["destination"]["lng"] = _none_if_blank(destination.get("lng"))

    dep_dt = _none_if_blank(departure.get("datetime") or data.get("departure_datetime"))
    dep_dt = _to_local_iso(_parse_iso_datetime(dep_dt)) if dep_dt else None
    dep_asap = departure.get("is_asap", data.get("is_asap"))
    result["departure_time"] = {
        "datetime": dep_dt,
        "is_asap": bool(dep_asap) if isinstance(dep_asap, bool) else dep_dt is None,
    }

    arr_dt = _none_if_blank(arrival.get("datetime") or data.get("arrival_datetime"))
    arr_dt = _to_local_iso(_parse_iso_datetime(arr_dt)) if arr_dt else None
    is_deadline = arrival.get("is_deadline", data.get("is_deadline"))
    result["arrival_time"] = {
        "datetime": arr_dt,
        "is_deadline": bool(is_deadline) if isinstance(is_deadline, bool) else arr_dt is not None,
    }

    urgency = preferences.get("urgency", data.get("urgency"))
    priority = preferences.get("priority", data.get("priority"))
    result["preferences"]["urgency"] = urgency if urgency in VALID_URGENCY else _infer_urgency(raw_input or "")
    result["preferences"]["priority"] = priority if priority in VALID_PRIORITY else _infer_priority(raw_input or "")

    budget = _as_int(preferences.get("max_budget_twd", data.get("max_budget_twd")))
    duration = _as_int(preferences.get("max_duration_min", data.get("max_duration_min")))
    passengers = _as_int(preferences.get("num_passengers", data.get("num_passengers")))
    result["preferences"]["max_budget_twd"] = budget if budget and budget > 0 else None
    result["preferences"]["max_duration_min"] = duration if duration and duration > 0 else None
    result["preferences"]["num_passengers"] = passengers if passengers and passengers > 0 else 1

    avoid_modes = _dedupe_modes(preferences.get("avoid_modes", data.get("avoid_modes", [])))
    preferred_modes = _dedupe_modes(preferences.get("preferred_modes", data.get("preferred_modes", [])))
    if raw_input and re.search(
        r"(全程|一路|只想|只要|只有|只|純|完全).{0,6}(走路|步行)|(?:走路|步行).{0,6}(全程|一路)",
        raw_input,
    ):
        avoid_modes, preferred_modes = _extract_modes(raw_input)
    result["preferences"]["avoid_modes"] = avoid_modes
    result["preferences"]["preferred_modes"] = [mode for mode in preferred_modes if mode not in avoid_modes]

    other = preferences.get("other_preferences", data.get("other_preferences", []))
    if isinstance(other, str):
        other_preferences = [other]
    elif isinstance(other, list):
        other_preferences = [_normalize_space(item) for item in other if _normalize_space(item)]
    else:
        other_preferences = []
    result["preferences"]["other_preferences"] = other_preferences

    result["context"] = {
        "time_period": _build_time_period(dep_dt),
        "raw_input": raw_input,
        "parsing_source": source,
        "warnings": warnings or [],
    }
    return result


def validate(output: dict[str, Any]) -> list[str]:
    errors: list[str] = []

    origin = output.get("origin", {})
    if not isinstance(origin, dict) or not _normalize_space(origin.get("name")):
        errors.append("origin.name 必須是非空字串")

    destination = output.get("destination", {})
    if not isinstance(destination, dict) or not _normalize_space(destination.get("name")):
        errors.append("destination.name 必須是非空字串")

    departure = output.get("departure_time", {})
    if not isinstance(departure, dict):
        errors.append("departure_time 必須是物件")
    else:
        if departure.get("datetime") is not None and _parse_iso_datetime(departure.get("datetime")) is None:
            errors.append("departure_time.datetime 必須是 ISO 8601 格式或 null")
        if not isinstance(departure.get("is_asap"), bool):
            errors.append("departure_time.is_asap 必須是 boolean")

    arrival = output.get("arrival_time", {})
    if isinstance(arrival, dict):
        if arrival.get("datetime") is not None and _parse_iso_datetime(arrival.get("datetime")) is None:
            errors.append("arrival_time.datetime 必須是 ISO 8601 格式或 null")
        if not isinstance(arrival.get("is_deadline"), bool):
            errors.append("arrival_time.is_deadline 必須是 boolean")

    preferences = output.get("preferences", {})
    if not isinstance(preferences, dict):
        errors.append("preferences 必須是物件")
    else:
        if preferences.get("urgency") not in VALID_URGENCY:
            errors.append(f"preferences.urgency 必須是 {sorted(VALID_URGENCY)}")
        if preferences.get("priority") not in VALID_PRIORITY:
            errors.append(f"preferences.priority 必須是 {sorted(VALID_PRIORITY)}")
        for key in ("max_budget_twd", "max_duration_min"):
            value = preferences.get(key)
            if value is not None and (not isinstance(value, int) or value <= 0):
                errors.append(f"preferences.{key} 必須是正整數或 null")
        passengers = preferences.get("num_passengers")
        if not isinstance(passengers, int) or passengers < 1:
            errors.append("preferences.num_passengers 必須是大於 0 的整數")
        for key in ("avoid_modes", "preferred_modes"):
            values = preferences.get(key, [])
            if not isinstance(values, list):
                errors.append(f"preferences.{key} 必須是 list")
                continue
            invalid = set(values) - VALID_MODES
            if invalid:
                errors.append(f"preferences.{key} 有不支援的模式：{sorted(invalid)}")
        other = preferences.get("other_preferences", [])
        if not isinstance(other, list) or not all(isinstance(item, str) for item in other):
            errors.append("preferences.other_preferences 必須是 list[str]")

    context = output.get("context", {})
    if isinstance(context, dict):
        time_period = context.get("time_period")
        if time_period is not None and time_period not in VALID_TIME_PERIOD:
            errors.append(f"context.time_period 必須是 {sorted(VALID_TIME_PERIOD)}")

    return errors


def parse_with_rules(user_input: str, warning: str | None = None) -> dict[str, Any]:
    origin, destination = _extract_places(user_input)
    dep_context = _departure_context(user_input)
    departure_datetime = None if re.search(r"(現在|馬上|立刻)", user_input) else _extract_datetime(dep_context)
    is_asap = departure_datetime is None
    arrival_datetime, is_deadline = _extract_arrival_time(user_input, departure_datetime)
    avoid_modes, preferred_modes = _extract_modes(user_input)

    data = {
        "origin_name": origin,
        "destination_name": destination,
        "departure_datetime": departure_datetime,
        "is_asap": is_asap,
        "arrival_datetime": arrival_datetime,
        "is_deadline": is_deadline,
        "urgency": _infer_urgency(user_input),
        "priority": _infer_priority(user_input),
        "max_budget_twd": _extract_budget(user_input),
        "max_duration_min": _extract_duration(user_input),
        "avoid_modes": avoid_modes,
        "preferred_modes": preferred_modes,
        "num_passengers": _extract_passengers(user_input),
        "other_preferences": _extract_other_preferences(user_input),
    }
    warnings = [warning] if warning else []
    return _normalize_request(data, user_input, source="rule", warnings=warnings)


def _gemini_prompt(user_input: str) -> str:
    now = _to_local_iso(_now_taipei())
    return f"""
你是叫車與交通規劃系統的 input agent。請把使用者自然語言轉成 JSON，且只輸出 JSON。

現在時間是 Asia/Taipei 的 {now}。如果使用者說「今天、明天、週五、早上九點」等相對時間，請轉成 Asia/Taipei 的 ISO 8601 local datetime，例如 2026-06-06T09:00:00。

輸出欄位必須完全符合：
{{
  "origin_name": string,
  "destination_name": string,
  "departure_datetime": string|null,
  "is_asap": boolean,
  "arrival_datetime": string|null,
  "is_deadline": boolean,
  "urgency": "low"|"medium"|"high",
  "priority": "time"|"cost"|"balanced"|"reliable",
  "max_budget_twd": integer|null,
  "max_duration_min": integer|null,
  "avoid_modes": array of "mrt"|"bus"|"bike"|"shared_car"|"taxi"|"walk"|"motor"|"transit",
  "preferred_modes": array of "mrt"|"bus"|"bike"|"shared_car"|"taxi"|"walk"|"motor"|"transit",
  "num_passengers": integer|null,
  "other_preferences": array of string
}}

規則：
- 起點和終點只填地名，不要加上「從、去、到」等字。
- 「現在、馬上、立刻」代表 departure_datetime=null 且 is_asap=true。
- 如果只有抵達期限，例如「四點前到」，放在 arrival_datetime，is_deadline=true。
- 如果使用者說「不要計程車」，avoid_modes 加 taxi；「只想搭捷運」則 preferred_modes 加 mrt。
- num_passengers 沒說就填 1。
- 不確定的欄位用 null 或合理預設，不要編造地址或座標。

使用者輸入：
{user_input}
""".strip()


def parse_with_gemini(user_input: str, timeout: int = 18) -> dict[str, Any]:
    _load_env_file()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("缺少 GEMINI_API_KEY")

    model = (
        os.getenv("INPUT_AGENT_GEMINI_MODEL", "").strip()
        or os.getenv("GEMINI_MODEL", "").strip()
        or "gemini-2.5-flash"
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": _gemini_prompt(user_input)}]}],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
        },
    }
    response = _http_post_json(
        GEMINI_API_URL_TEMPLATE.format(model=urllib.parse.quote(model, safe="")),
        {"key": api_key},
        payload,
        timeout=timeout,
    )
    try:
        text = response["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Gemini 回傳格式不符合預期：{response}") from exc

    data = _extract_json_object(text)
    if not isinstance(data, dict):
        raise RuntimeError("Gemini 沒有回傳 JSON object")
    result = _normalize_request(data, user_input, source="gemini")
    errors = validate(result)
    if errors:
        raise RuntimeError("Gemini 結果驗證失敗：" + "; ".join(errors))
    return result


def run_form() -> dict[str, Any]:
    print("=== Input Agent 表單模式 ===")
    origin = input("起點：").strip()
    destination = input("終點：").strip()
    departure_raw = input("出發時間（YYYY-MM-DD HH:MM，空白代表現在）：").strip()
    passenger_raw = input("人數（空白代表 1）：").strip()
    priority = input("偏好 time/cost/balanced/reliable（空白 balanced）：").strip() or "balanced"
    budget_raw = input("預算上限 TWD（空白不限）：").strip()

    departure_datetime = None
    is_asap = True
    if departure_raw:
        try:
            dt = datetime.strptime(departure_raw, "%Y-%m-%d %H:%M").replace(tzinfo=TAIPEI_TZ)
            departure_datetime = _to_local_iso(dt)
            is_asap = False
        except ValueError:
            print("出發時間格式無法解析，先用現在。", file=sys.stderr)

    data = {
        "origin_name": origin,
        "destination_name": destination,
        "departure_datetime": departure_datetime,
        "is_asap": is_asap,
        "arrival_datetime": None,
        "is_deadline": False,
        "urgency": "medium",
        "priority": priority if priority in VALID_PRIORITY else "balanced",
        "max_budget_twd": _as_int(budget_raw),
        "max_duration_min": None,
        "avoid_modes": [],
        "preferred_modes": [],
        "num_passengers": _as_int(passenger_raw) or 1,
        "other_preferences": [],
    }
    return _normalize_request(data, raw_input=None, source="form")


def _force_rule_parser() -> bool:
    return os.getenv("INPUT_AGENT_FORCE_RULE", "").strip().lower() in {"1", "true", "yes", "on"}


def get_travel_request(mode: str = "llm", user_input: str | None = None) -> dict[str, Any]:
    mode = mode.lower()
    if mode == "form":
        return run_form()

    if user_input is None:
        user_input = input("請輸入你的行程需求：").strip()

    if mode in {"rule", "rules", "offline"} or _force_rule_parser():
        return parse_with_rules(user_input)
    if mode not in {"llm", "gemini", "auto"}:
        raise ValueError(f"不支援的 mode：{mode!r}")

    try:
        return parse_with_gemini(user_input)
    except (RuntimeError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return parse_with_rules(user_input, warning=f"Gemini 解析失敗，已改用規則解析：{exc}")


def parse(user_input: str) -> dict[str, Any]:
    return get_travel_request(mode="llm", user_input=user_input)


def _write_json(path: str | None, payload: dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if path:
        Path(path).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parse a travel request for RoutingAgent.")
    parser.add_argument("--text", "-t", default=None, help="自然語言行程需求；使用 '-' 代表從 stdin 讀取")
    parser.add_argument(
        "--mode",
        choices=["llm", "gemini", "auto", "rule", "rules", "offline", "form"],
        default="llm",
        help="llm/gemini 會優先使用 Gemini；rule/offline 只用本地規則；form 走互動表單",
    )
    parser.add_argument("--output", "-o", default=None, help="輸出 JSON 檔案路徑")
    parser.add_argument("--quiet", action="store_true", help="寫檔時不輸出額外訊息")
    args = parser.parse_args(argv)

    user_input = args.text
    if user_input == "-":
        user_input = sys.stdin.read().strip()
    if args.mode != "form" and not user_input:
        user_input = input("請輸入你的行程需求：").strip()

    result = get_travel_request(mode=args.mode, user_input=user_input)
    errors = validate(result)
    if errors:
        print("Input Agent 驗證失敗：", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        _write_json(args.output, result)
        return 2

    _write_json(args.output, result)
    if args.output and not args.quiet:
        print(f"已輸出 Input Agent request：{args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
