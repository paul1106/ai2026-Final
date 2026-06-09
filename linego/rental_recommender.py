from __future__ import annotations

import csv
import math
import re
from pathlib import Path
from typing import Any


PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
DATASET_DIR = PROJECT_ROOT / "datasets"
PARKING_CSV = DATASET_DIR / "rental_parking_lot.csv"
CAR_CSV = DATASET_DIR / "rental_car_series.csv"


def _resolve_csv(path: Path, filename: str) -> Path:
    candidates = [
        path,
        DATASET_DIR / filename,
        PROJECT_ROOT / filename,
        PROJECT_ROOT / "data" / filename,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    searched = ", ".join(str(candidate) for candidate in candidates)
    raise FileNotFoundError(f"找不到 {filename}，已搜尋：{searched}")


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.upper() == "NULL":
        return ""
    return text


def _to_float(value: Any, default: float | None = None) -> float | None:
    text = _clean(value)
    if not text:
        return default
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _to_int(value: Any, default: int = 0) -> int:
    number = _to_float(value)
    if number is None:
        return default
    return int(number)


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(_normalize_text(item) for item in value)
    if isinstance(value, dict):
        return " ".join(_normalize_text(item) for item in value.values())
    return str(value)


def _pick(payload: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in payload:
            return payload[key]
    return default


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def load_parking_lots(path: Path | None = None) -> list[dict[str, Any]]:
    csv_path = _resolve_csv(path or PARKING_CSV, "rental_parking_lot.csv")
    lots: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        for row in reader:
            enabled = _to_int(row.get("enabled"))
            lat = _to_float(row.get("latitude"))
            lng = _to_float(row.get("longitude"))
            spaces = _to_int(row.get("totalSpaceCount"))
            if enabled != 1 or lat is None or lng is None or spaces <= 0:
                continue

            lot = {
                "id": _to_int(row.get("id")),
                "name": _clean(row.get("parkingLotName")),
                "address": _clean(row.get("address")),
                "city": _clean(row.get("city")) or None,
                "area": _clean(row.get("area")) or None,
                "latitude": lat,
                "longitude": lng,
                "total_space_count": spaces,
                "limited_return": bool(_to_int(row.get("limitedReturn"))),
                "radius_range": _to_float(row.get("radiusRange"), 0.0) or 0.0,
                "parking_lot_heat": _to_float(row.get("parkingLotHeat"), 2.0) or 2.0,
            }
            lots.append(lot)
    return lots


def load_cars(path: Path | None = None) -> list[dict[str, Any]]:
    csv_path = _resolve_csv(path or CAR_CSV, "rental_car_series.csv")
    cars: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        for row in reader:
            if _to_int(row.get("enabled")) != 1:
                continue
            seats = _to_int(row.get("seats"))
            if seats <= 0:
                continue
            cars.append(
                {
                    "carName": _clean(row.get("carName")),
                    "carBrand": _clean(row.get("carBrand")),
                    "carSize": _clean(row.get("carSize")),
                    "seats": seats,
                    "startingPrice": _to_float(row.get("startingPrice"), 0.0) or 0.0,
                    "weekdayPrice": _to_float(row.get("weekdayPrice"), 0.0) or 0.0,
                    "holidayPrice": _to_float(row.get("holidayPrice"), 0.0) or 0.0,
                    "festivalPrice": _to_float(row.get("festivalPrice"), None),
                    "rentLevel": _to_float(row.get("rentLevel"), 0.0) or 0.0,
                }
            )
    return cars


def _price_target(expected_price: str | None) -> tuple[float | None, str]:
    text = _normalize_text(expected_price)
    if not text:
        return None, "price not specified"
    if any(word in text for word in ["便宜", "低", "省", "經濟", "cheap", "budget"]):
        return 160, "low price"
    if any(word in text for word in ["高", "貴", "豪華", "不限", "premium", "luxury"]):
        return 300, "premium price acceptable"
    return 220, "medium price"


def _select_cars(cars: list[dict[str, Any]], request: dict[str, Any]) -> list[dict[str, Any]]:
    people = max(_to_int(request.get("people"), 1), 1)
    target_price, _ = _price_target(request.get("expected_price"))
    car_type_text = _normalize_text(request.get("car_type")).lower()
    required_seats = min(people, 5)
    candidates = [car for car in cars if car["seats"] >= required_seats]
    if not candidates:
        return []

    max_rent_level = max(max(car["rentLevel"] for car in candidates), 1.0)
    ranked = []
    for car in candidates:
        if "高" in car_type_text or "premium" in car_type_text:
            type_score = car["rentLevel"] / max_rent_level
        elif "普通" in car_type_text or "normal" in car_type_text:
            type_score = 1 - (car["rentLevel"] / max_rent_level)
        else:
            type_score = 0.5

        price = car["weekdayPrice"] or car["startingPrice"]
        if target_price:
            price_score = 1 / (1 + abs(price - target_price) / 100)
        else:
            price_score = 0.5
        ranked.append((0.55 * type_score + 0.45 * price_score, car))

    ranked.sort(key=lambda item: item[0], reverse=True)
    fields = [
        "carName",
        "carBrand",
        "carSize",
        "seats",
        "startingPrice",
        "weekdayPrice",
        "holidayPrice",
        "festivalPrice",
        "rentLevel",
    ]
    return [{field: car[field] for field in fields} for _, car in ranked]


def _resolve_location(
    location: Any,
    parking_lots: list[dict[str, Any]],
) -> tuple[float, float, str, str]:
    if isinstance(location, dict):
        lat = _to_float(_pick(location, "lat", "latitude"))
        lng = _to_float(_pick(location, "lng", "lon", "longitude"))
        if lat is not None and lng is not None:
            return lat, lng, "coordinates", "used input coordinates"
        location = location.get("name") or location.get("address") or ""

    if isinstance(location, (list, tuple)) and len(location) >= 2:
        lat = _to_float(location[0])
        lng = _to_float(location[1])
        if lat is not None and lng is not None:
            return lat, lng, "coordinates", "used input coordinates"

    text = _normalize_text(location).strip()
    coord_match = re.search(r"(-?\d+(?:\.\d+)?)\s*[,，]\s*(-?\d+(?:\.\d+)?)", text)
    if coord_match:
        first, second = float(coord_match.group(1)), float(coord_match.group(2))
        if abs(first) > 90:
            return second, first, "coordinates", "parsed coordinates from text"
        return first, second, "coordinates", "parsed coordinates from text"

    if not parking_lots:
        raise ValueError("沒有可用的租車停車場資料")

    if not text:
        center_lat = sum(lot["latitude"] for lot in parking_lots) / len(parking_lots)
        center_lng = sum(lot["longitude"] for lot in parking_lots) / len(parking_lots)
        return center_lat, center_lng, "fallback", "location missing; used parking data center"

    query_chars = set(text.lower())

    def text_score(lot: dict[str, Any]) -> tuple[float, int]:
        target = f"{lot['name']} {lot['address']} {lot.get('city') or ''} {lot.get('area') or ''}".lower()
        if text.lower() in target:
            score = 1.0
        elif target:
            score = len(query_chars & set(target)) / max(len(query_chars), 1)
        else:
            score = 0.0
        return score, lot["total_space_count"]

    best = max(parking_lots, key=text_score)
    label = f"{best['name']} {best['address']}".strip()
    return best["latitude"], best["longitude"], "text_match", f"local text matched '{text}' to '{label}'"


def _score_lots(
    parking_lots: list[dict[str, Any]],
    lat: float,
    lng: float,
    request: dict[str, Any],
    purpose: str,
) -> list[dict[str, Any]]:
    max_space = max(max(lot["total_space_count"] for lot in parking_lots), 1)
    avoid = _normalize_text(request.get("avoid_transport"))
    preferences = (
        _normalize_text(request.get("preferences"))
        + " "
        + _normalize_text(request.get("other_requirements"))
    )
    walk_sensitive = "走路" in avoid or "少走" in preferences or "近" in preferences
    distance_weight = 0.72 if walk_sensitive else 0.58
    return_weight = 0.2 if purpose == "return" else 0.08

    scored = []
    for lot in parking_lots:
        distance_km = haversine_km(lat, lng, lot["latitude"], lot["longitude"])
        distance_score = 1 / (1 + distance_km)
        space_score = lot["total_space_count"] / max_space
        return_score = 1 - (0.18 if lot["limited_return"] else 0)
        heat_score = 1 / (1 + lot["parking_lot_heat"])
        score = (
            distance_weight * distance_score
            + 0.18 * space_score
            + return_weight * return_score
            + 0.08 * heat_score
        )
        item = dict(lot)
        item["distance_km"] = distance_km
        item["score"] = score
        scored.append(item)

    scored.sort(key=lambda lot: (-lot["score"], lot["distance_km"]))
    return scored


def _lot_to_result(lot: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(lot["id"]),
        "name": lot["name"],
        "address": lot["address"],
        "city": lot.get("city"),
        "area": lot.get("area"),
        "latitude": round(float(lot["latitude"]), 6),
        "longitude": round(float(lot["longitude"]), 6),
        "distance_km": round(float(lot["distance_km"]), 2),
        "total_space_count": int(lot["total_space_count"]),
        "limited_return": bool(lot["limited_return"]),
        "score": round(float(lot["score"]), 4),
    }


def _build_lot_recommendations(
    lots: list[dict[str, Any]],
    request: dict[str, Any],
    price_note: str,
    purpose: str,
    top_n: int,
) -> list[dict[str, Any]]:
    purpose_label = "取車" if purpose == "pickup" else "還車"
    people = max(_to_int(request.get("people"), 1), 1)
    recommendations = []
    for rank, lot in enumerate(lots[:top_n], start=1):
        item = _lot_to_result(lot)
        item["rank"] = rank
        item["why"] = [
            f"{purpose_label}點距離約 {lot['distance_km']:.2f} km",
            f"可用車位數參考：{int(lot['total_space_count'])}",
            f"符合 {people} 人需求；價格偏好：{price_note}",
        ]
        if purpose == "return":
            item["why"].append("還車限制較少" if not lot["limited_return"] else "此站可能有還車限制")
        recommendations.append(item)
    return recommendations


_MODE_LABELS = {
    "mrt": "捷運",
    "bus": "公車",
    "bike": "共享單車",
    "shared_car": "LINE GO 租車",
    "rental_car": "LINE GO 租車",
    "taxi": "計程車",
    "walk": "走路",
    "motor": "機車",
    "transit": "大眾運輸",
}


def _mode_labels(modes: Any) -> list[str]:
    if not isinstance(modes, list):
        return []
    return [_MODE_LABELS.get(str(mode), str(mode)) for mode in modes]


def _build_expected_price(preferences: dict[str, Any]) -> str | None:
    budget = preferences.get("max_budget_twd")
    priority = preferences.get("priority")
    if budget is not None:
        text = f"預算不超過 {budget} 元"
        if priority == "cost":
            text += "，希望便宜一點"
        return text
    if priority == "cost":
        return "希望便宜一點"
    if priority == "time":
        return "不限預算，優先節省時間"
    return None


def _adapt_input_agent_request(input_agent_request: dict[str, Any]) -> dict[str, Any]:
    preferences = input_agent_request.get("preferences") or {}
    departure = input_agent_request.get("departure_time") or {}
    dt_text = departure.get("datetime")
    date_text = None
    time_text = None
    if dt_text:
        date_text = str(dt_text)[:10]
        time_text = str(dt_text)[11:16] if len(str(dt_text)) >= 16 else None

    other_preferences = preferences.get("other_preferences") or []
    avoid_labels = _mode_labels(preferences.get("avoid_modes"))
    preferred_labels = _mode_labels(preferences.get("preferred_modes"))
    num_passengers = preferences.get("num_passengers") or 1
    car_type = "普通車"
    if num_passengers and int(num_passengers) > 5:
        car_type = "多人座"
    if any("舒適" in text or "高級" in text for text in other_preferences):
        car_type = "高級車"

    preference_text_parts = []
    if preferences.get("priority"):
        preference_text_parts.append(f"優先考量 {preferences['priority']}")
    if preferences.get("urgency"):
        preference_text_parts.append(f"緊急程度 {preferences['urgency']}")
    if preferred_labels:
        preference_text_parts.append("偏好：" + "、".join(preferred_labels))
    preference_text_parts.extend(str(item) for item in other_preferences)

    return {
        "date": date_text,
        "time": time_text,
        "people": num_passengers,
        "car_type": car_type,
        "expected_price": _build_expected_price(preferences),
        "origin": input_agent_request.get("origin"),
        "destination": input_agent_request.get("destination"),
        "preferences": "；".join(preference_text_parts),
        "avoid_transport": avoid_labels,
        "other_requirements": "；".join(str(item) for item in other_preferences),
    }


def recommend(
    payload: dict[str, Any],
    top_n: int = 3,
    use_google_maps: bool = False,
    use_gemini: bool = False,
    google_maps_api_key: str | None = None,
    gemini_api_key: str | None = None,
    gemini_model: str | None = None,
    print_map_api_response: bool = False,
) -> dict[str, Any]:
    del google_maps_api_key, gemini_api_key, gemini_model, print_map_api_response

    top_n = max(int(top_n or 1), 1)
    avoid = _normalize_text(payload.get("avoid_transport"))
    if "租車" in avoid:
        return {
            "status": "cannot_recommend",
            "reason": "使用者明確表示不想使用租車，因此不推薦租車位置。",
        }

    parking_lots = load_parking_lots()
    cars = load_cars()
    origin_lat, origin_lng, origin_mode, origin_note = _resolve_location(
        payload.get("origin"), parking_lots
    )
    dest_lat, dest_lng, dest_mode, dest_note = _resolve_location(
        payload.get("destination"), parking_lots
    )

    candidate_count = max(top_n * 2, 5)
    pickup = _score_lots(parking_lots, origin_lat, origin_lng, payload, "pickup")[:candidate_count]
    returns = _score_lots(parking_lots, dest_lat, dest_lng, payload, "return")[:candidate_count]
    _, price_note = _price_target(payload.get("expected_price"))

    return {
        "status": "ok",
        "request_summary": {
            "date": payload.get("date"),
            "time": payload.get("time"),
            "people": max(_to_int(payload.get("people"), 1), 1),
            "car_type": payload.get("car_type"),
            "expected_price": payload.get("expected_price"),
            "origin_resolution": {"mode": origin_mode, "note": origin_note},
            "destination_resolution": {"mode": dest_mode, "note": dest_note},
        },
        "recommended_pickup_lots": _build_lot_recommendations(
            pickup, payload, price_note, "pickup", top_n
        ),
        "recommended_return_lots": _build_lot_recommendations(
            returns, payload, price_note, "return", top_n
        ),
        "recommended_car_series": _select_cars(cars, payload),
        "api_usage": {
            "google_maps": False,
            "gemini": False,
            "gemini_model": None,
            "gemini_note": "local CSV ranking used",
            "requested_google_maps": bool(use_google_maps),
            "requested_gemini": bool(use_gemini),
        },
        "data_note": "目前使用本地 CSV 以距離、車位數、還車限制、熱度與使用者偏好做排序。",
    }


def get_best_rental_spots_for_route(
    input_agent_request: dict[str, Any],
    top_n: int = 3,
    use_google_maps: bool = False,
    use_gemini: bool = False,
    google_maps_api_key: str | None = None,
    gemini_api_key: str | None = None,
    gemini_model: str | None = None,
    print_map_api_response: bool = False,
) -> dict[str, Any]:
    payload = _adapt_input_agent_request(input_agent_request)
    return recommend(
        payload,
        top_n=top_n,
        use_google_maps=use_google_maps,
        use_gemini=use_gemini,
        google_maps_api_key=google_maps_api_key,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
        print_map_api_response=print_map_api_response,
    )
