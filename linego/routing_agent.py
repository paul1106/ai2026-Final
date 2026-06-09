import math
import json
import os
import re
import html
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
from datetime import timedelta
from pathlib import Path

from .rental_recommender import get_best_rental_spots_for_route


PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
ENV_PATH = PROJECT_ROOT / ".env"
GOOGLE_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
GOOGLE_ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
GEMINI_API_URL_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)
TAIPEI_TZ = timezone(timedelta(hours=8))


def _load_env_file(path: Path = ENV_PATH) -> None:
    """Load simple KEY=VALUE pairs without requiring python-dotenv."""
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


def _http_get_json(url: str, params: Dict[str, Any], timeout: int = 12) -> Dict[str, Any]:
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(f"{url}?{query}", headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_post_json(
    url: str,
    params: Dict[str, Any],
    payload: Dict[str, Any],
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 20,
) -> Dict[str, Any]:
    query = urllib.parse.urlencode(params)
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"{url}?{query}" if query else url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json", **(headers or {})},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _extract_json_object(text: str) -> Any:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", stripped, flags=re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(1))


def _clean_display_text(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s*\n+\s*", "；", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


# ==========================================
# 1. 資料容器 (Data Models) 
# ==========================================
@dataclass
class RouteSegment:
    mode: str  # 'walk', 'transit', 'taxi', 'rental_car', 'bike', 'motor'
    start_location: Dict[str, float]
    end_location: Dict[str, float]
    duration_min: int
    cost_twd: int  # group total for this segment
    path_details: Any = None
    per_person_cost_twd: Optional[int] = None
    base_route_index: Optional[int] = None  # <--- 新增此欄位，用於追蹤是哪一條基準路線
    station_index: Optional[int] = None

    def __post_init__(self):
        if self.per_person_cost_twd is None:
            self.per_person_cost_twd = self.cost_twd

@dataclass
class CombinationResult:
    combo_id: int
    segments: List[RouteSegment]
    total_duration_min: int = 0
    total_cost_twd: int = 0
    total_per_person_cost_twd: int = 0
    
    def calculate_totals(self):
        self.total_duration_min = sum(s.duration_min for s in self.segments)
        self.total_cost_twd = sum(s.cost_twd for s in self.segments)
        self.total_per_person_cost_twd = sum(s.per_person_cost_twd or 0 for s in self.segments)

# ==========================================
# 2. 核心工具 (Utils) 
# ==========================================
class RoutingUtils:
    @staticmethod
    def calculate_single_taxi_fare(distance_km: float, speed_kmh: float = 30.0, is_night: bool = False) -> int:
        fare = 85
        if distance_km > 1.25:
            extra_dist_m = (distance_km - 1.25) * 1000
            fare += math.ceil(extra_dist_m / 200) * 5
        if speed_kmh < 5.0:
            delayed_mins = (distance_km / speed_kmh * 60) * 0.5 
            fare += math.ceil(delayed_mins) * 5
        if is_night:
            fare += 20
        return fare

    @staticmethod
    def calculate_taxi_total_fare(distance_km: float, speed_kmh: float = 30.0, is_night: bool = False, num_passengers: int = 1) -> int:
        fare = RoutingUtils.calculate_single_taxi_fare(distance_km, speed_kmh, is_night)
        # 計算需要幾台車 (上限 4 人)
        num_cars = math.ceil(num_passengers / 4) if num_passengers > 0 else 1
        return fare * num_cars

    @staticmethod
    def calculate_taxi_fare(distance_km: float, speed_kmh: float = 30.0, is_night: bool = False, num_passengers: int = 1) -> int:
        total_fare = RoutingUtils.calculate_taxi_total_fare(distance_km, speed_kmh, is_night, num_passengers)
        # 平攤成一人份
        return math.ceil(total_fare / (num_passengers if num_passengers > 0 else 1))

    @staticmethod
    def get_walking_time(distance_km: float) -> int:
        return math.ceil(distance_km * 12)

    @staticmethod
    def calculate_distance_km(loc1: Dict[str, float], loc2: Dict[str, float]) -> float:
        R = 6371.0 
        lat1, lon1 = math.radians(loc1['lat']), math.radians(loc1['lng'])
        lat2, lon2 = math.radians(loc2['lat']), math.radians(loc2['lng'])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat / 2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2)**2
        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
        return R * c

    @staticmethod
    def calculate_rental_total_fare(
        duration_min: int,
        num_passengers: int = 1,
        is_holiday: bool = False,
        starting_price: float = 168,
        weekday_price: float = 112,
        holiday_price: float = 168,
        festival_price: Optional[float] = None,
        day_type: Optional[str] = None,
    ) -> int:
        rental_hours = math.ceil(duration_min / 60) if duration_min > 0 else 1
        vehicle_count = math.ceil(max(num_passengers, 1) / 5)
        resolved_day_type = day_type or ("holiday" if is_holiday else "weekday")
        if resolved_day_type == "festival":
            selected_price = festival_price if festival_price is not None else holiday_price
        elif resolved_day_type == "holiday":
            selected_price = holiday_price
        else:
            selected_price = weekday_price
        time_cost = max(float(starting_price or 0), float(selected_price or 0) * rental_hours)
        return int(math.ceil(time_cost * vehicle_count))

    @staticmethod
    def calculate_rental_fare(duration_min: int, num_passengers: int = 1, is_holiday: bool = False) -> int:
        total_fare = RoutingUtils.calculate_rental_total_fare(duration_min, num_passengers, is_holiday)
        return math.ceil(total_fare / (num_passengers if num_passengers > 0 else 1))

# ==========================================
# 3. 外部 API 介面 (Real API Clients)
# ==========================================
class ExternalAPIs:
    GOOGLE_FIELD_MASK = ",".join(
        [
            "routes.duration",
            "routes.staticDuration",
            "routes.distanceMeters",
            "routes.description",
            "routes.warnings",
            "routes.polyline.encodedPolyline",
            "routes.legs.steps.polyline.encodedPolyline",
            "routes.localizedValues",
            "routes.travelAdvisory.transitFare",
            "routes.legs.steps.distanceMeters",
            "routes.legs.steps.staticDuration",
            "routes.legs.steps.startLocation",
            "routes.legs.steps.endLocation",
            "routes.legs.steps.navigationInstruction",
            "routes.legs.steps.localizedValues",
            "routes.legs.steps.travelMode",
            "routes.legs.steps.transitDetails.stopDetails.departureStop",
            "routes.legs.steps.transitDetails.stopDetails.arrivalStop",
            "routes.legs.steps.transitDetails.headsign",
            "routes.legs.steps.transitDetails.localizedValues",
            "routes.legs.steps.transitDetails.transitLine",
            "routes.legs.steps.transitDetails.stopCount",
        ]
    )

    def __init__(self, request_json: Dict[str, Any]):
        _load_env_file()
        self.request = request_json
        self.google_maps_api_key = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
        self.warnings: List[str] = []
        self.notes: List[str] = []

    def _warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def _note(self, message: str) -> None:
        if message not in self.notes:
            self.notes.append(message)

    def _request_time(self, delay_min: int = 0) -> datetime:
        dt_str = self.request.get("departure_time", {}).get("datetime")
        base_time = datetime.now(TAIPEI_TZ)
        if dt_str:
            try:
                base_time = datetime.fromisoformat(dt_str)
            except ValueError:
                self._warn(f"departure_time.datetime 格式錯誤，改用目前時間：{dt_str}")
                base_time = datetime.now(TAIPEI_TZ)
        if base_time.tzinfo is None:
            base_time = base_time.replace(tzinfo=TAIPEI_TZ)

        departure_time = base_time + timedelta(minutes=delay_min)
        now = datetime.now(TAIPEI_TZ)
        if departure_time < now:
            self._warn(f"departure_time 已經過去，Route API 改用目前時間後 1 分鐘：{dt_str}")
            return now + timedelta(minutes=1)
        return departure_time

    @staticmethod
    def _duration_seconds(value: Any) -> int:
        if value is None:
            return 0
        if isinstance(value, dict):
            return int(value.get("seconds") or 0)
        match = re.match(r"^(\d+(?:\.\d+)?)s$", str(value))
        if not match:
            return 0
        return math.ceil(float(match.group(1)))

    @staticmethod
    def _latlng_to_location(lat_lng: Dict[str, Any]) -> Optional[Dict[str, float]]:
        if not lat_lng:
            return None
        lat = lat_lng.get("latitude")
        lng = lat_lng.get("longitude")
        if lat is None or lng is None:
            return None
        return {"lat": float(lat), "lng": float(lng)}

    def _has_coords(self, loc: Dict[str, Any]) -> bool:
        return loc.get("lat") is not None and loc.get("lng") is not None

    def _loc_label(self, loc: Dict[str, Any]) -> str:
        if loc.get("name"):
            return _clean_display_text(loc["name"])
        if loc.get("lat") is not None and loc.get("lng") is not None:
            return f"{float(loc['lat']):.5f},{float(loc['lng']):.5f}"
        return "未知位置"

    def geocode(self, place_name: str) -> Dict[str, float]:
        if not self.google_maps_api_key:
            self._warn("缺少 GOOGLE_MAPS_API_KEY，無法使用 Google Geocoding API。")
            return {}
        try:
            response = _http_get_json(
                GOOGLE_GEOCODE_URL,
                {
                    "address": place_name,
                    "key": self.google_maps_api_key,
                    "language": "zh-TW",
                    "region": "tw",
                },
            )
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            self._warn(f"Google Geocoding API 呼叫失敗：{exc}")
            return {}

        if response.get("status") != "OK" or not response.get("results"):
            self._warn(f"Google Geocoding API 沒有找到座標：{place_name} ({response.get('status')})")
            return {}

        location = response["results"][0]["geometry"]["location"]
        return {"lat": float(location["lat"]), "lng": float(location["lng"])}

    def _routes_request_body(
        self,
        origin: Dict[str, float],
        dest: Dict[str, float],
        mode: str,
        delay_min: int,
    ) -> Dict[str, Any]:
        api_mode_map = {
            "transit": "TRANSIT",
            "driving": "DRIVE",
            "walk": "WALK",
            "bike": "BICYCLE",
            "motor": "TWO_WHEELER",
        }
        api_mode = api_mode_map[mode]
        body: Dict[str, Any] = {
            "origin": {
                "location": {
                    "latLng": {"latitude": float(origin["lat"]), "longitude": float(origin["lng"])}
                }
            },
            "destination": {
                "location": {
                    "latLng": {"latitude": float(dest["lat"]), "longitude": float(dest["lng"])}
                }
            },
            "travelMode": api_mode,
            "computeAlternativeRoutes": mode == "transit",
            "languageCode": "zh-TW",
            "regionCode": "TW",
            "units": "METRIC",
        }
        if mode in {"transit", "driving", "motor"}:
            body["departureTime"] = self._request_time(delay_min).isoformat()
        if mode in {"driving", "motor"}:
            body["routingPreference"] = "TRAFFIC_AWARE"
        if mode == "transit":
            body["transitPreferences"] = self._transit_preferences()
        return body

    def _transit_preferences(self) -> Dict[str, Any]:
        avoid_modes = set(self.request.get("preferences", {}).get("avoid_modes", []))
        allowed_modes = []
        if "bus" not in avoid_modes:
            allowed_modes.append("BUS")
        if "mrt" not in avoid_modes and "train" not in avoid_modes:
            allowed_modes.extend(["SUBWAY", "TRAIN", "LIGHT_RAIL", "RAIL"])

        preferences: Dict[str, Any] = {"routingPreference": "FEWER_TRANSFERS"}
        if allowed_modes:
            preferences["allowedTravelModes"] = allowed_modes
        return preferences

    def get_route(self, origin: Dict, dest: Dict, mode: str, delay_min: int = 0) -> List[Dict]:
        """
        呼叫 Google Routes API。缺 key 或 API 失敗時回傳 [] 並記錄 warning，不再回傳 mock。
        """
        if mode not in {"transit", "driving", "walk", "bike", "motor"}:
            self._warn(f"不支援的 Route API mode：{mode}")
            return []
        if not self.google_maps_api_key:
            self._warn("缺少 GOOGLE_MAPS_API_KEY，無法使用 Google Routes API。")
            return []
        if not self._has_coords(origin) or not self._has_coords(dest):
            self._warn("Route API 需要 origin/destination 都有 lat/lng。")
            return []

        body = self._routes_request_body(origin, dest, mode, delay_min)
        try:
            response = _http_post_json(
                GOOGLE_ROUTES_URL,
                {},
                body,
                headers={
                    "X-Goog-Api-Key": self.google_maps_api_key,
                    "X-Goog-FieldMask": self.GOOGLE_FIELD_MASK,
                },
            )
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            self._warn(f"Google Routes API HTTP {exc.code}：{detail[:300]}")
            return []
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            self._warn(f"Google Routes API 呼叫失敗：{exc}")
            return []

        routes = response.get("routes") or []
        if not routes:
            self._warn(
                f"Google Routes API 沒有回傳路線：mode={mode}, "
                f"from={self._loc_label(origin)}, to={self._loc_label(dest)}"
            )
            return []
        parsed_routes = [self._parse_google_route(route, mode) for route in routes]
        return self._dedupe_routes(parsed_routes, mode)

    def _dedupe_routes(self, routes: List[Dict[str, Any]], mode: str) -> List[Dict[str, Any]]:
        unique_routes = []
        seen = set()
        for route in routes:
            station_names = tuple(station.get("name") for station in route.get("stations", []))
            signature = (
                mode,
                route.get("duration_min"),
                route.get("cost_twd"),
                round(float(route.get("distance_km") or 0), 1),
                station_names,
            )
            if signature in seen:
                continue
            seen.add(signature)
            unique_routes.append(route)
        removed = len(routes) - len(unique_routes)
        if removed > 0:
            self._note(f"Google Routes API 回傳 {removed} 筆重複 {mode} 替代路線，已去重。")
        return unique_routes

    def _parse_google_route(self, route: Dict[str, Any], mode: str) -> Dict[str, Any]:
        duration_sec = self._duration_seconds(route.get("duration") or route.get("staticDuration"))
        distance_m = int(route.get("distanceMeters") or 0)
        route_steps = self._extract_route_steps(route)
        details = {
            "source": "google_routes",
            "mode": mode,
            "description": route.get("description"),
            "warnings": route.get("warnings", []),
            "polyline": (route.get("polyline") or {}).get("encodedPolyline"),
            "localized_values": route.get("localizedValues"),
            "distance_km": distance_m / 1000,
            "duration_min": math.ceil(duration_sec / 60) if duration_sec > 0 else 0,
            "steps": route_steps,
        }
        return {
            "duration_min": math.ceil(duration_sec / 60) if duration_sec > 0 else 0,
            "cost_twd": self._transit_fare_twd(route) if mode == "transit" else 0,
            "distance_km": distance_m / 1000,
            "details": details,
            "stations": self._extract_transit_stations(route) if mode == "transit" else [],
        }

    def _google_location_to_latlng(self, location: Dict[str, Any]) -> Optional[Dict[str, float]]:
        return self._latlng_to_location((location or {}).get("latLng") or {})

    def _extract_route_steps(self, route: Dict[str, Any]) -> List[Dict[str, Any]]:
        steps = []
        for leg in route.get("legs", []):
            for step in leg.get("steps", []):
                transit_details = step.get("transitDetails") or {}
                stop_details = transit_details.get("stopDetails") or {}
                departure_stop = stop_details.get("departureStop") or {}
                arrival_stop = stop_details.get("arrivalStop") or {}
                transit_line = transit_details.get("transitLine") or {}
                vehicle = transit_line.get("vehicle") or {}
                localized = step.get("localizedValues") or {}

                item = {
                    "travel_mode": step.get("travelMode"),
                    "encoded_polyline": (step.get("polyline") or {}).get("encodedPolyline"),
                    "distance_meters": int(step.get("distanceMeters") or 0),
                    "duration_min": math.ceil(self._duration_seconds(step.get("staticDuration")) / 60),
                    "instruction": _clean_display_text(
                        (step.get("navigationInstruction") or {}).get("instructions")
                    ),
                    "maneuver": (step.get("navigationInstruction") or {}).get("maneuver"),
                    "localized_distance": _clean_display_text((localized.get("distance") or {}).get("text")),
                    "localized_duration": _clean_display_text((localized.get("staticDuration") or {}).get("text")),
                    "start_location": self._google_location_to_latlng(step.get("startLocation") or {}),
                    "end_location": self._google_location_to_latlng(step.get("endLocation") or {}),
                }

                if transit_details:
                    item["transit"] = {
                        "departure_stop": {
                            "name": _clean_display_text(departure_stop.get("name")),
                            "location": self._google_location_to_latlng(departure_stop.get("location") or {}),
                        },
                        "arrival_stop": {
                            "name": _clean_display_text(arrival_stop.get("name")),
                            "location": self._google_location_to_latlng(arrival_stop.get("location") or {}),
                        },
                        "line_name": _clean_display_text(transit_line.get("name")),
                        "line_short_name": _clean_display_text(transit_line.get("nameShort")),
                        "headsign": _clean_display_text(transit_details.get("headsign")),
                        "vehicle_type": vehicle.get("type"),
                        "vehicle_name": _clean_display_text((vehicle.get("name") or {}).get("text")),
                        "stop_count": transit_details.get("stopCount"),
                    }
                steps.append(item)
        return steps

    def _transit_fare_twd(self, route: Dict[str, Any]) -> int:
        fare = ((route.get("travelAdvisory") or {}).get("transitFare") or {})
        units = int(fare.get("units") or 0)
        nanos = int(fare.get("nanos") or 0)
        currency = fare.get("currencyCode")
        if currency and currency != "TWD":
            self._warn(f"Google Routes API 回傳非 TWD 票價：{currency}")
        if units or nanos:
            return math.ceil(units + nanos / 1_000_000_000)
        self._warn("Google Routes API 未回傳 transit fare，該段大眾運輸費用暫以 0 計。")
        return 0

    def _extract_transit_stations(self, route: Dict[str, Any]) -> List[Dict[str, Any]]:
        stations: List[Dict[str, Any]] = []
        seen = set()
        for leg in route.get("legs", []):
            for step in leg.get("steps", []):
                transit_details = step.get("transitDetails") or {}
                stop_details = transit_details.get("stopDetails") or {}
                for key in ["departureStop", "arrivalStop"]:
                    stop = stop_details.get(key) or {}
                    location = self._latlng_to_location((stop.get("location") or {}).get("latLng") or {})
                    if not location:
                        continue
                    name = stop.get("name") or "Unknown Station"
                    seen_key = (name, round(location["lat"], 6), round(location["lng"], 6))
                    if seen_key in seen:
                        continue
                    seen.add(seen_key)
                    stations.append({"name": name, **location})
        return stations

    def get_rental_stations(
        self, start_loc: Dict[str, float], end_loc: Dict[str, float]
    ) -> Optional[tuple[Dict[str, float], Dict[str, float]]]:
        """
        呼叫本地 CSV rental_recommender，一次取得最佳取車與還車點。
        """
        temp_request = {
            "origin": {"name": "Temp Start", "lat": start_loc["lat"], "lng": start_loc["lng"]},
            "destination": {"name": "Temp End", "lat": end_loc["lat"], "lng": end_loc["lng"]},
            "preferences": self.request.get("preferences", {}),
        }

        try:
            rental_result = get_best_rental_spots_for_route(
                input_agent_request=temp_request,
                top_n=1,
                use_google_maps=False,
                use_gemini=False,
            )

            if rental_result.get("status") == "ok":
                best_pickup = rental_result["recommended_pickup_lots"][0]
                best_return = rental_result["recommended_return_lots"][0]
                car_options = rental_result.get("recommended_car_series", [])
                return (
                    {
                        "lat": best_pickup["latitude"],
                        "lng": best_pickup["longitude"],
                        "name": best_pickup.get("name"),
                        "rental_car_options": car_options,
                    },
                    {
                        "lat": best_return["latitude"],
                        "lng": best_return["longitude"],
                        "name": best_return.get("name"),
                        "rental_car_options": car_options,
                    },
                )
            self._warn(f"Rental recommender 無法推薦租車點：{rental_result.get('reason')}")
        except Exception as exc:
            self._warn(f"Rental recommender 呼叫失敗：{exc}")
        return None

    def ask_gemini_for_transfer_nodes(self, transit_routes: List[Dict], prompt_type: str) -> List[Dict]:
        if not self.gemini_api_key:
            self._warn("缺少 GEMINI_API_KEY，無法使用 Gemini 選擇轉乘站。")
            return []

        candidates = []
        for route_index, route in enumerate(transit_routes):
            station_items = []
            for station_index, station in enumerate(route.get("stations", [])):
                station_items.append(
                    {
                        "station_index": station_index,
                        "name": station.get("name"),
                        "lat": station.get("lat"),
                        "lng": station.get("lng"),
                    }
                )
            if station_items:
                candidates.append(
                    {
                        "route_index": route_index,
                        "duration_min": route.get("duration_min"),
                        "cost_twd": route.get("cost_twd"),
                        "stations": station_items,
                    }
                )

        if not candidates:
            self._warn("Google Routes API 未提供可供 Gemini 選擇的 transit stations。")
            return []

        prompt = {
            "task": (
                "You select good transfer nodes for a ride-hailing route planner in Taiwan. "
                "Choose stations from the provided station_index only. Return JSON only."
            ),
            "prompt_type": prompt_type,
            "selection_goal": (
                "boarding: choose stations suitable for switching from taxi/rental to transit; "
                "alighting: choose stations suitable for switching from transit to taxi/rental."
            ),
            "user_request": self.request,
            "candidate_routes": candidates,
            "output_schema": {
                "selected_nodes": [
                    {
                        "route_index": 0,
                        "station_index": 1,
                        "reason": "short Traditional Chinese reason",
                    }
                ]
            },
            "constraints": [
                "Return at most 2 selected_nodes.",
                "route_index and station_index must exist in candidate_routes.",
                "Prefer useful transfer points, not necessarily the first or last station.",
            ],
        }
        body = {
            "contents": [
                {"role": "user", "parts": [{"text": json.dumps(prompt, ensure_ascii=False)}]}
            ],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        }

        try:
            response = _http_post_json(
                GEMINI_API_URL_TEMPLATE.format(
                    model=urllib.parse.quote(self.gemini_model, safe="")
                ),
                {"key": self.gemini_api_key},
                body,
                timeout=35,
            )
            text = response["candidates"][0]["content"]["parts"][0]["text"]
            gemini_json = _extract_json_object(text)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            self._warn(f"Gemini API HTTP {exc.code}：{detail[:300]}")
            return self._heuristic_transfer_nodes(transit_routes, prompt_type, "Gemini HTTP error")
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, json.JSONDecodeError) as exc:
            self._warn(f"Gemini API 呼叫或解析失敗：{exc}")
            return self._heuristic_transfer_nodes(transit_routes, prompt_type, "Gemini failed")

        results = self._validate_gemini_nodes(gemini_json, transit_routes)
        if not results:
            return self._heuristic_transfer_nodes(transit_routes, prompt_type, "Gemini returned no valid node")
        return results

    def _heuristic_transfer_nodes(
        self,
        transit_routes: List[Dict],
        prompt_type: str,
        reason: str,
    ) -> List[Dict]:
        results = []
        for route_index, route in enumerate(transit_routes):
            stations = route.get("stations") or []
            if len(stations) < 2:
                continue
            if prompt_type == "boarding":
                station_index = min(max(1, len(stations) // 3), len(stations) - 1)
            else:
                station_index = max(0, min((len(stations) * 2) // 3, len(stations) - 2))
            station = stations[station_index]
            results.append(
                {
                    "route_index": route_index,
                    "station_index": station_index,
                    "node": {
                        "lat": station["lat"],
                        "lng": station["lng"],
                        "name": station.get("name", "Unknown Station"),
                    },
                    "gemini_reason": f"{reason}; used deterministic Google-station fallback",
                }
            )
            if len(results) >= 2:
                break
        if results:
            self._note(f"{reason}，已改用 Google Routes 真實站點做 {prompt_type} fallback。")
        else:
            self._warn(f"{reason}，且沒有足夠的 Google transit stations 可 fallback。")
        return results

    def _validate_gemini_nodes(self, gemini_json: Any, transit_routes: List[Dict]) -> List[Dict]:
        selected = gemini_json.get("selected_nodes", []) if isinstance(gemini_json, dict) else []
        results = []
        for item in selected:
            try:
                route_index = int(item["route_index"])
                station_index = int(item["station_index"])
                station = transit_routes[route_index]["stations"][station_index]
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            results.append(
                {
                    "route_index": route_index,
                    "station_index": station_index,
                    "node": {
                        "lat": station["lat"],
                        "lng": station["lng"],
                        "name": station.get("name", "Unknown Station"),
                    },
                    "gemini_reason": item.get("reason"),
                }
            )
            if len(results) >= 2:
                break
        if not results:
            self._warn("Gemini 未回傳有效轉乘站 index。")
        return results
    
# ==========================================
# 4. 主控流程 (Routing Agent Orchestrator)
# ==========================================
class RoutingAgent:
    LINE_NAME_MAP = {
        "Tamsui-Xinyi Line": "淡水信義線",
        "Tamsui–Xinyi Line": "淡水信義線",
        "Bannan Line": "板南線",
        "Songshan-Xindian Line": "松山新店線",
        "Songshan–Xindian Line": "松山新店線",
        "Zhonghe-Xinlu Line": "中和新蘆線",
        "Zhonghe–Xinlu Line": "中和新蘆線",
        "Wenhu Line": "文湖線",
        "Circular Line": "環狀線",
        "Taoyuan Airport MRT": "桃園機場捷運",
    }

    def __init__(self, request_json: Dict[str, Any]):
        self.request = request_json
        self.apis = ExternalAPIs(self.request)
        self.api_warnings = self.apis.warnings
        self.combo_results: Dict[int, List[CombinationResult]] = {i: [] for i in range(1, 15)}
        self.base_transit_routes = [] 
        # 抓取偏好設定
        self.preferences = self.request.get("preferences", {})
        self.avoid_modes = self.preferences.get("avoid_modes", [])
        self.preferred_modes = self.preferences.get("preferred_modes", [])
        self.num_passengers = self.preferences.get("num_passengers") or 1
        self.taxi_dist_threshold_m = 500 if "walk" in self.avoid_modes else 1000

    def _location_name(self, loc: Dict[str, Any]) -> str:
        if loc.get("name"):
            return _clean_display_text(loc["name"])
        if loc.get("lat") is not None and loc.get("lng") is not None:
            return f"{float(loc['lat']):.5f},{float(loc['lng']):.5f}"
        return "未知位置"

    def _route_detail_dict(self, path_details: Any) -> Dict[str, Any]:
        if isinstance(path_details, dict):
            return path_details
        if path_details is None:
            return {}
        return {"label": str(path_details)}

    def _format_money(self, total: int, per_person: Optional[int]) -> str:
        if total == 0:
            return "NT$0"
        if self.num_passengers > 1 and per_person is not None:
            return f"總計 NT${total}（每人約 NT${per_person}）"
        return f"NT${total}"

    def _line_label(self, transit: Dict[str, Any]) -> str:
        raw_line = (
            transit.get("line_short_name")
            or transit.get("line_name")
            or transit.get("vehicle_name")
            or "大眾運輸"
        )
        line = _clean_display_text(raw_line)
        return self.LINE_NAME_MAP.get(line, line)

    def _step_instruction(self, step: Dict[str, Any]) -> str:
        mode = step.get("travel_mode")
        distance = step.get("localized_distance") or (
            f"{step.get('distance_meters', 0) / 1000:.2f} km" if step.get("distance_meters") else None
        )
        duration = step.get("localized_duration") or (
            f"{step.get('duration_min')} 分鐘" if step.get("duration_min") else None
        )

        if step.get("transit"):
            transit = step["transit"]
            departure = _clean_display_text((transit.get("departure_stop") or {}).get("name")) or "未知站點"
            arrival = _clean_display_text((transit.get("arrival_stop") or {}).get("name")) or "未知站點"
            line = self._line_label(transit)
            headsign = _clean_display_text(transit.get("headsign"))
            stop_count = transit.get("stop_count")
            parts = [f"從 {departure} 搭 {line}"]
            if headsign:
                parts.append(f"往 {headsign}")
            parts.append(f"到 {arrival}")
            if stop_count:
                parts.append(f"（{stop_count} 站）")
            if duration or distance:
                parts.append(f"，約 {duration or '未知時間'}")
                if distance:
                    parts.append(f"，{distance}")
            return "".join(parts)

        instruction = _clean_display_text(step.get("instruction"))
        if instruction:
            suffix = []
            if duration:
                suffix.append(duration)
            if distance:
                suffix.append(distance)
            return instruction + (f"（{'，'.join(suffix)}）" if suffix else "")

        mode_label = {
            "WALK": "步行",
            "DRIVE": "行駛",
            "TRANSIT": "搭乘大眾運輸",
            "TWO_WHEELER": "騎乘",
        }.get(mode, mode or "移動")
        suffix = "，".join(item for item in [duration, distance] if item)
        return f"{mode_label}{f'（{suffix}）' if suffix else ''}"

    def _step_mode_for_ui(self, step: Dict[str, Any], fallback_mode: str) -> str:
        raw_mode = step.get("travel_mode")
        if raw_mode == "WALK":
            return "walk"
        if raw_mode == "BICYCLE":
            return "bike"
        if raw_mode == "TWO_WHEELER":
            return "motor"
        if raw_mode == "TRANSIT":
            return "transit"
        if raw_mode == "DRIVE":
            return fallback_mode if fallback_mode in {"taxi", "rental_car", "motor"} else "taxi"
        return fallback_mode or "walk"

    def _format_step_for_ui(
        self,
        step: Dict[str, Any],
        fallback_mode: str,
        include_polyline: bool = False,
    ) -> Dict[str, Any]:
        distance_km = (step.get("distance_meters") or 0) / 1000
        formatted = {
            "mode": self._step_mode_for_ui(step, fallback_mode),
            "instruction": self._step_instruction(step),
            "duration_min": step.get("duration_min"),
            "distance_km": round(distance_km, 2),
            "start_location": step.get("start_location"),
            "end_location": step.get("end_location"),
        }
        if step.get("transit"):
            formatted["transit"] = step["transit"]
        if include_polyline:
            formatted["encoded_polyline"] = step.get("encoded_polyline")
        return formatted

    def _format_segment(self, segment: RouteSegment, index: int, include_polyline: bool = False) -> Dict[str, Any]:
        details = self._route_detail_dict(segment.path_details)
        start_name = self._location_name(segment.start_location)
        end_name = self._location_name(segment.end_location)
        distance_km = details.get("distance_km")
        if distance_km is None:
            try:
                distance_km = RoutingUtils.calculate_distance_km(segment.start_location, segment.end_location)
            except (KeyError, TypeError):
                distance_km = None

        mode_labels = {
            "walk": "步行",
            "transit": "大眾運輸",
            "taxi": "計程車",
            "rental_car": "LINE GO 租車",
            "bike": "自行車",
            "motor": "機車",
        }
        title = f"{index}. {mode_labels.get(segment.mode, segment.mode)}：{start_name} -> {end_name}"
        instructions: List[str] = []

        if segment.mode == "walk":
            if distance_km is not None:
                instructions.append(f"步行約 {distance_km:.2f} km，約 {segment.duration_min} 分鐘。")
            else:
                instructions.append(f"步行約 {segment.duration_min} 分鐘。")
        elif segment.mode == "rental_car":
            instructions.append("取車後使用 LINE GO 租車，路線如下。")
        elif segment.mode == "taxi":
            instructions.append("搭乘計程車，路線如下。")
        elif segment.mode == "transit":
            instructions.append("搭乘大眾運輸，路線如下。")
        elif segment.mode == "bike":
            instructions.append("騎乘自行車，路線如下。")
        elif segment.mode == "motor":
            instructions.append("騎乘機車，路線如下。")

        route_steps = details.get("steps") or []
        if route_steps:
            instructions.extend(self._step_instruction(step) for step in route_steps)
        elif details.get("label") and segment.mode != "walk":
            instructions.append(str(details["label"]))

        formatted = {
            "segment_index": index,
            "mode": segment.mode,
            "title": title,
            "from": start_name,
            "to": end_name,
            "start_location": {
                "lat": segment.start_location.get("lat"),
                "lng": segment.start_location.get("lng"),
            },
            "end_location": {
                "lat": segment.end_location.get("lat"),
                "lng": segment.end_location.get("lng"),
            },
            "duration_min": segment.duration_min,
            "distance_km": round(distance_km, 2) if distance_km is not None else None,
            "cost_twd": segment.cost_twd,
            "per_person_cost_twd": segment.per_person_cost_twd,
            "cost_text": self._format_money(segment.cost_twd, segment.per_person_cost_twd),
            "instructions": instructions,
        }
        if include_polyline:
            formatted["encoded_polyline"] = details.get("polyline")
        if route_steps:
            formatted["steps"] = [
                self._format_step_for_ui(step, segment.mode, include_polyline=include_polyline)
                for step in route_steps
            ]
        for key in ["rental_options", "selected_rental_option", "rental_day_type", "rental_hours"]:
            if key in details:
                formatted[key] = details[key]
        return formatted

    def _transit_group_names(
        self,
        steps: List[Dict[str, Any]],
        start_location: Dict[str, Any],
        end_location: Dict[str, Any],
        mode: str,
    ) -> tuple[str, str]:
        if mode == "transit":
            transit_steps = [step for step in steps if step.get("transit")]
            if transit_steps:
                departure = (transit_steps[0]["transit"].get("departure_stop") or {}).get("name")
                arrival = (transit_steps[-1]["transit"].get("arrival_stop") or {}).get("name")
                return (
                    _clean_display_text(departure) or self._location_name(start_location),
                    _clean_display_text(arrival) or self._location_name(end_location),
                )
        return self._location_name(start_location), self._location_name(end_location)

    def _format_transit_step_group(
        self,
        segment: RouteSegment,
        steps: List[Dict[str, Any]],
        index: int,
        include_polyline: bool = False,
        charge_fare: bool = False,
    ) -> Dict[str, Any]:
        mode = self._step_mode_for_ui(steps[0], segment.mode)
        start_location = steps[0].get("start_location") or segment.start_location
        end_location = steps[-1].get("end_location") or segment.end_location
        distance_km = sum((step.get("distance_meters") or 0) for step in steps) / 1000
        if distance_km <= 0:
            try:
                distance_km = RoutingUtils.calculate_distance_km(start_location, end_location)
            except (KeyError, TypeError):
                distance_km = 0
        duration_min = sum(int(step.get("duration_min") or 0) for step in steps)
        if duration_min <= 0:
            duration_min = segment.duration_min
        cost_twd = segment.cost_twd if charge_fare else 0
        per_person_cost_twd = segment.per_person_cost_twd if charge_fare else 0
        mode_labels = {
            "walk": "步行",
            "transit": "大眾運輸",
            "taxi": "計程車",
            "rental_car": "LINE GO 租車",
            "bike": "自行車",
            "motor": "機車",
        }
        start_name, end_name = self._transit_group_names(steps, start_location, end_location, mode)
        formatted_steps = [
            self._format_step_for_ui(step, mode, include_polyline=include_polyline)
            for step in steps
        ]
        formatted = {
            "segment_index": index,
            "mode": mode,
            "title": f"{index}. {mode_labels.get(mode, mode)}：{start_name} -> {end_name}",
            "from": start_name,
            "to": end_name,
            "start_location": {
                "lat": start_location.get("lat"),
                "lng": start_location.get("lng"),
            },
            "end_location": {
                "lat": end_location.get("lat"),
                "lng": end_location.get("lng"),
            },
            "duration_min": duration_min,
            "distance_km": round(distance_km, 2),
            "cost_twd": cost_twd,
            "per_person_cost_twd": per_person_cost_twd,
            "cost_text": self._format_money(cost_twd, per_person_cost_twd),
            "instructions": [self._step_instruction(step) for step in steps],
            "steps": formatted_steps,
        }
        if include_polyline and len(steps) == 1:
            formatted["encoded_polyline"] = steps[0].get("encoded_polyline")
        return formatted

    def _format_segment_parts(
        self,
        segment: RouteSegment,
        start_index: int,
        include_polyline: bool = False,
    ) -> List[Dict[str, Any]]:
        details = self._route_detail_dict(segment.path_details)
        route_steps = details.get("steps") or []
        if segment.mode != "transit" or not route_steps:
            return [self._format_segment(segment, start_index, include_polyline=include_polyline)]

        groups: List[List[Dict[str, Any]]] = []
        current_group: List[Dict[str, Any]] = []
        current_mode: Optional[str] = None
        for step in route_steps:
            step_mode = self._step_mode_for_ui(step, segment.mode)
            if current_group and step_mode != current_mode:
                groups.append(current_group)
                current_group = []
            current_group.append(step)
            current_mode = step_mode
        if current_group:
            groups.append(current_group)

        fare_assigned = False
        formatted_groups: List[Dict[str, Any]] = []
        for offset, group in enumerate(groups):
            group_mode = self._step_mode_for_ui(group[0], segment.mode)
            charge_fare = group_mode == "transit" and not fare_assigned
            if charge_fare:
                fare_assigned = True
            formatted_groups.append(
                self._format_transit_step_group(
                    segment,
                    group,
                    start_index + offset,
                    include_polyline=include_polyline,
                    charge_fare=charge_fare,
                )
            )
        return formatted_groups

    def format_result(self, result: CombinationResult, include_polyline: bool = False) -> Dict[str, Any]:
        segments: List[Dict[str, Any]] = []
        for segment in result.segments:
            segments.extend(
                self._format_segment_parts(
                    segment,
                    len(segments) + 1,
                    include_polyline=include_polyline,
                )
            )
        return {
            "combo_id": result.combo_id,
            "total_duration_min": result.total_duration_min,
            "total_cost_twd": result.total_cost_twd,
            "total_per_person_cost_twd": result.total_per_person_cost_twd,
            "summary": (
                f"組合 {result.combo_id}，約 {result.total_duration_min} 分鐘，"
                f"{self._format_money(result.total_cost_twd, result.total_per_person_cost_twd)}"
            ),
            "modes": [segment.mode for segment in result.segments],
            "segments": segments,
        }

    def format_results(self, results: List[CombinationResult], include_polyline: bool = False) -> List[Dict[str, Any]]:
        return [self.format_result(result, include_polyline=include_polyline) for result in results]

    @property
    def _can_use_transit(self) -> bool:
        # 如果明確表示排斥「所有大眾運輸 (transit)」則直接禁用
        if "transit" in self.avoid_modes:
            return False
        specific_modes = {"bus", "mrt", "train", "hsr"}
        if specific_modes.issubset(set(self.avoid_modes)):
            return False
        return True

    @property
    def _can_use_taxi(self) -> bool:
        return "taxi" not in self.avoid_modes

    @property
    def _can_use_rental(self) -> bool:
        return "shared_car" not in self.avoid_modes and "rental_car" not in self.avoid_modes

    @property
    def _can_use_walk_direct(self) -> bool:
        return "walk" not in self.avoid_modes

    @property
    def _can_use_bike(self) -> bool:
        return "bike" not in self.avoid_modes

    @property
    def _can_use_motor(self) -> bool:
        return "motor" not in self.avoid_modes

    def _routes_quota_exhausted(self) -> bool:
        quota_tokens = ("429", "Quota exceeded", "RESOURCE_EXHAUSTED")
        return any(any(token in warning for token in quota_tokens) for warning in self.api_warnings)

    def _mode_preferred(self, *modes: str) -> bool:
        return any(mode in self.preferred_modes for mode in modes)

    def _get_current_or_request_time(self, delay_min: int = 0) -> datetime:
        dt_str = self.request.get("departure_time", {}).get("datetime")
        base_time = datetime.now(TAIPEI_TZ)
        if dt_str:
            try:
                base_time = datetime.fromisoformat(dt_str)
            except ValueError:
                pass
        if base_time.tzinfo is None:
            base_time = base_time.replace(tzinfo=TAIPEI_TZ)
        if base_time < datetime.now(TAIPEI_TZ):
            base_time = datetime.now(TAIPEI_TZ)
        return base_time + timedelta(minutes=delay_min)

    def _is_night_time(self, delay_min: int = 0) -> bool:
        """加入 delay_min 判斷該路段發生時，是否已進入夜間 (23:00 ~ 06:00)"""
        dt = self._get_current_or_request_time(delay_min)
        return dt.hour >= 23 or dt.hour < 6

    def _is_holiday(self, delay_min: int = 0) -> bool:
        """判斷路段發生時是否為假日或國定假日"""
        dt = self._get_current_or_request_time(delay_min)
        # 簡易 2026 台灣國定假日清單 (可視需求擴充為外部設定檔)
        tw_holidays_2026 = [
            "01-01", "02-16", "02-17", "02-18", "02-19", "02-20", 
            "02-28", "04-03", "04-06", "05-01", "06-19", "09-25", "10-09"
        ]
        is_weekend = dt.weekday() >= 5
        is_national_holiday = dt.strftime("%m-%d") in tw_holidays_2026
        return is_weekend or is_national_holiday

    def _rental_day_type(self, delay_min: int = 0) -> str:
        dt = self._get_current_or_request_time(delay_min)
        tw_holidays_2026 = {
            "01-01", "02-16", "02-17", "02-18", "02-19", "02-20",
            "02-28", "04-03", "04-06", "05-01", "06-19", "09-25", "10-09",
        }
        if dt.strftime("%m-%d") in tw_holidays_2026:
            return "festival"
        if dt.weekday() >= 5:
            return "holiday"
        return "weekday"

    def _rental_price_for_car(self, car: Dict[str, Any], duration_min: int, delay_min: int = 0) -> Dict[str, Any]:
        day_type = self._rental_day_type(delay_min)
        rental_hours = math.ceil(duration_min / 60) if duration_min > 0 else 1
        vehicle_count = math.ceil(max(self.num_passengers, 1) / 5)
        starting_price = float(car.get("startingPrice") or 0)
        weekday_price = float(car.get("weekdayPrice") or 0)
        holiday_price = float(car.get("holidayPrice") or weekday_price or 0)
        festival_raw = car.get("festivalPrice")
        festival_price = float(festival_raw) if festival_raw is not None else None
        if day_type == "festival":
            selected_price = festival_price if festival_price is not None else holiday_price
        elif day_type == "holiday":
            selected_price = holiday_price
        else:
            selected_price = weekday_price
        total_cost = RoutingUtils.calculate_rental_total_fare(
            duration_min,
            num_passengers=self.num_passengers,
            starting_price=starting_price,
            weekday_price=weekday_price,
            holiday_price=holiday_price,
            festival_price=festival_price,
            day_type=day_type,
        )
        return {
            "carName": car.get("carName") or "LINE GO 租車",
            "carBrand": car.get("carBrand"),
            "carSize": car.get("carSize"),
            "seats": car.get("seats"),
            "startingPrice": starting_price,
            "weekdayPrice": weekday_price,
            "holidayPrice": holiday_price,
            "festivalPrice": festival_price,
            "selectedHourlyPrice": selected_price,
            "dayType": day_type,
            "rentalHours": rental_hours,
            "vehicleCount": vehicle_count,
            "totalCostTwd": total_cost,
            "perPersonCostTwd": math.ceil(total_cost / self.num_passengers),
        }

    def _rental_pricing_options(
        self,
        car_options: Any,
        duration_min: int,
        delay_min: int = 0,
    ) -> List[Dict[str, Any]]:
        cars = car_options if isinstance(car_options, list) and car_options else [
            {
                "carName": "Standard 5-seat",
                "carBrand": "LINE GO",
                "carSize": "COMPACT",
                "seats": 5,
                "startingPrice": 168,
                "weekdayPrice": 112,
                "holidayPrice": 168,
                "festivalPrice": None,
            }
        ]
        options = [self._rental_price_for_car(car, duration_min, delay_min=delay_min) for car in cars]
        options.sort(key=lambda item: (item["totalCostTwd"], item.get("carName") or ""))
        return options

    def _apply_rental_pricing(
        self,
        details: Any,
        duration_min: int,
        car_options: Any,
        delay_min: int = 0,
    ) -> tuple[int, int, Dict[str, Any]]:
        pricing_options = self._rental_pricing_options(car_options, duration_min, delay_min=delay_min)
        selected = pricing_options[0]
        detail_dict = self._route_detail_dict(details).copy()
        detail_dict["rental_options"] = pricing_options
        detail_dict["selected_rental_option"] = selected
        detail_dict["rental_day_type"] = selected["dayType"]
        detail_dict["rental_hours"] = selected["rentalHours"]
        return selected["totalCostTwd"], selected["perPersonCostTwd"], detail_dict

    def _create_taxi_segment(self, start_loc: Dict[str, float], end_loc: Dict[str, float], label_detail: Optional[str] = None, ignore_threshold: bool = False, delay_min: int = 0) -> Optional[RouteSegment]:
        """ Helper: 呼叫 Route API 計算計程車路徑，若低於距離下限則回傳 None 捨棄 """
        # 1. 提前攔截：先用直線距離 * 1.3 估算，若連估算都不到門檻的一半，直接捨棄
        est_dist_km = RoutingUtils.calculate_distance_km(start_loc, end_loc) * 1.3
        if not ignore_threshold and (est_dist_km * 1000) < self.taxi_dist_threshold_m * 0.5:
            return None
        # 2. 取得真實路徑
        drive_routes = self.apis.get_route(start_loc, end_loc, "driving", delay_min=delay_min)
        if drive_routes:
            route = drive_routes[0]
            dist_km = route["distance_km"]
            duration_min = route["duration_min"]
            final_detail = route.get("details", "Drive Route")
        elif self._routes_quota_exhausted():
            dist_km = est_dist_km
            duration_min = max(1, math.ceil(dist_km / 30 * 60))
            final_detail = self._estimated_direct_details(
                "taxi",
                start_loc,
                end_loc,
                label_detail or "Estimated taxi route",
                duration_min,
                dist_km,
            )
            if isinstance(final_detail, dict):
                final_detail["source"] = "estimated_quota_fallback"
                final_detail["mode"] = "driving"
            self.apis._note("Google Routes quota exhausted; taxi route uses coordinate-based estimate.")
        else:
            return None
        # 3. 真實門檻審查
        if not ignore_threshold and (dist_km * 1000 < self.taxi_dist_threshold_m):
            return None
        # 估算時速並計算真實費率
        speed_kmh = (dist_km / (duration_min / 60)) if duration_min > 0 else 30
        taxi_total_cost = RoutingUtils.calculate_taxi_total_fare(
            dist_km, speed_kmh, is_night=self._is_night_time(delay_min), num_passengers=self.num_passengers
        )
        taxi_per_person_cost = math.ceil(taxi_total_cost / self.num_passengers)
        if isinstance(final_detail, dict) and label_detail:
            final_detail = {**final_detail, "label": label_detail}
        elif label_detail:
            final_detail = {"label": label_detail, "raw_details": final_detail}
        return RouteSegment(
            'taxi',
            start_loc,
            end_loc,
            duration_min,
            taxi_total_cost,
            final_detail,
            per_person_cost_twd=taxi_per_person_cost,
        )

    def _direct_mode_cost(self, mode: str, duration_min: int, distance_km: float) -> tuple[int, int]:
        if mode == "walk":
            return 0, 0
        if mode == "bike":
            per_person = max(10, math.ceil(max(duration_min, 1) / 30) * 10)
            total = per_person * self.num_passengers
            return total, per_person
        if mode == "motor":
            scooter_count = max(1, math.ceil(self.num_passengers / 2))
            per_scooter = max(25, math.ceil(max(duration_min, 1) / 30) * 25, math.ceil(distance_km * 5))
            total = per_scooter * scooter_count
            return total, math.ceil(total / self.num_passengers)
        return 0, 0

    def _estimated_direct_details(
        self,
        mode: str,
        start_loc: Dict[str, float],
        end_loc: Dict[str, float],
        label: str,
        duration_min: int,
        distance_km: float,
    ) -> Dict[str, Any]:
        travel_mode = {
            "walk": "WALK",
            "bike": "BICYCLE",
            "motor": "TWO_WHEELER",
            "taxi": "DRIVE",
            "rental_car": "DRIVE",
        }.get(mode, "WALK")
        return {
            "source": "estimated_direct",
            "mode": mode,
            "label": label,
            "distance_km": distance_km,
            "duration_min": duration_min,
            "steps": [
                {
                    "travel_mode": travel_mode,
                    "distance_meters": int(distance_km * 1000),
                    "duration_min": duration_min,
                    "instruction": f"{label}：{self._location_name(start_loc)} 到 {self._location_name(end_loc)}",
                    "start_location": {"lat": start_loc.get("lat"), "lng": start_loc.get("lng")},
                    "end_location": {"lat": end_loc.get("lat"), "lng": end_loc.get("lng")},
                }
            ],
        }

    def _create_direct_route_segment(
        self,
        mode: str,
        api_mode: str,
        start_loc: Dict[str, float],
        end_loc: Dict[str, float],
        label: str,
        fallback_speed_kmh: float,
        delay_min: int = 0,
    ) -> Optional[RouteSegment]:
        routes = self.apis.get_route(start_loc, end_loc, api_mode, delay_min=delay_min)
        if routes:
            route = routes[0]
            distance_km = float(route.get("distance_km") or 0)
            if distance_km <= 0:
                distance_km = RoutingUtils.calculate_distance_km(start_loc, end_loc) * 1.25
            duration_min = int(route.get("duration_min") or math.ceil(distance_km / fallback_speed_kmh * 60))
            cost_twd, per_person_cost_twd = self._direct_mode_cost(mode, duration_min, distance_km)
            details = route.get("details") or {}
            details = {**details, "label": label} if isinstance(details, dict) else {"label": label, "raw_details": details}
            return RouteSegment(
                mode,
                start_loc,
                end_loc,
                duration_min,
                cost_twd,
                details,
                per_person_cost_twd=per_person_cost_twd,
            )

        distance_km = RoutingUtils.calculate_distance_km(start_loc, end_loc) * 1.25
        duration_min = max(1, math.ceil(distance_km / fallback_speed_kmh * 60))
        cost_twd, per_person_cost_twd = self._direct_mode_cost(mode, duration_min, distance_km)
        return RouteSegment(
            mode,
            start_loc,
            end_loc,
            duration_min,
            cost_twd,
            self._estimated_direct_details(mode, start_loc, end_loc, label, duration_min, distance_km),
            per_person_cost_twd=per_person_cost_twd,
        )

    def _has_coords(self, loc: Dict[str, Any]) -> bool:
        return loc.get("lat") is not None and loc.get("lng") is not None

    def prepare_data(self) -> bool:
        if not self.request["origin"].get("lat"):
            self.request["origin"].update(self.apis.geocode(self.request["origin"]["name"]))
        if not self.request["destination"].get("lat"):
            self.request["destination"].update(self.apis.geocode(self.request["destination"]["name"]))
        if not self._has_coords(self.request["origin"]) or not self._has_coords(self.request["destination"]):
            self.apis._warn("origin/destination 缺少座標，RoutingAgent 無法呼叫 Route API。")
            return False
        return True

    def run_pipeline(self) -> List[CombinationResult]:
        if not self.prepare_data():
            return []
        self._build_combo_1_to_3()
        self._build_combo_12_to_14()
        self._build_combo_4_to_7()
        self._build_combo_8_to_11()
        return self._prune_and_format_results()

    def run_pipeline_with_status(self, include_polyline: bool = False) -> Dict[str, Any]:
        results = self.run_pipeline()
        return {
            "status": "ok" if results else "failed",
            "warnings": self.api_warnings,
            "notes": self.apis.notes,
            "results": results,
            "route_plans": self.format_results(results, include_polyline=include_polyline),
        }

    def _build_combo_1_to_3(self):
        """實作組合 1 (大眾運輸)、組合 2 (計程車)、組合 3 (租車)"""
        origin = self.request["origin"]
        dest = self.request["destination"]
        is_night = self._is_night_time()

        # ---------------------------------------------------------
        # 組合 1: 起點 --> 大眾運輸 --> 終點 (最多輸出 2 組)
        # ---------------------------------------------------------
        if self._can_use_transit:
            transit_routes = self.apis.get_route(origin, dest, "transit")
            for r in transit_routes[:2]:
                seg = RouteSegment(
                    mode='transit', start_location=origin, end_location=dest,
                    duration_min=r["duration_min"],
                    cost_twd=r["cost_twd"] * self.num_passengers,
                    path_details=r["details"],
                    per_person_cost_twd=r["cost_twd"],
                )
                res = CombinationResult(combo_id=1, segments=[seg])
                res.calculate_totals()
                self.combo_results[1].append(res)
                self.base_transit_routes.append(r) # 存入 Global variables 供後續拼接擷取

        # ---------------------------------------------------------
        # 組合 2: 起點 --> 計程車 --> 終點 (最多輸出 1 組)
        # 註: 無視叫計程車距離下限
        # ---------------------------------------------------------
        if self._can_use_taxi:
            # 組合 2 無視門檻，開啟 ignore_threshold
            seg = self._create_taxi_segment(origin, dest, "Direct Taxi Route", ignore_threshold=True)
            if seg:
                res = CombinationResult(combo_id=2, segments=[seg])
                res.calculate_totals()
                self.combo_results[2].append(res)

        # ---------------------------------------------------------
        # 組合 3: 起點 --> 走路 --> 租車 --> 走路 --> 終點 (最多輸出 1 組)
        # ---------------------------------------------------------
        if self._can_use_rental:
            rental_pair = self.apis.get_rental_stations(origin, dest)
            if not rental_pair:
                return
            rent_start, rent_end = rental_pair
            
            walk1_dist = RoutingUtils.calculate_distance_km(origin, rent_start)
            walk2_dist = RoutingUtils.calculate_distance_km(rent_end, dest)
            walk1_time = RoutingUtils.get_walking_time(walk1_dist)
            walk2_time = RoutingUtils.get_walking_time(walk2_dist)
            
            rent_drive_routes = self.apis.get_route(rent_start, rent_end, "driving")
            if rent_drive_routes:
                drive_route = rent_drive_routes[0]
                drive_time = drive_route["duration_min"] + 20  # 額外增加 20 分鐘租車程序
                drive_details = drive_route["details"]
            else:
                drive_distance_km = RoutingUtils.calculate_distance_km(rent_start, rent_end) * 1.25
                drive_time = max(1, math.ceil(drive_distance_km / 32 * 60)) + 20
                drive_details = {
                    "source": "estimated_direct",
                    "mode": "driving",
                    "label": "Estimated rental car route",
                    "distance_km": drive_distance_km,
                    "duration_min": drive_time,
                    "steps": [
                        {
                            "travel_mode": "DRIVE",
                            "distance_meters": int(drive_distance_km * 1000),
                            "duration_min": drive_time,
                            "instruction": f"租車自駕：{self._location_name(rent_start)} 到 {self._location_name(rent_end)}",
                            "start_location": {"lat": rent_start.get("lat"), "lng": rent_start.get("lng")},
                            "end_location": {"lat": rent_end.get("lat"), "lng": rent_end.get("lng")},
                        }
                    ],
                }
                self.apis._note("租車直達路段未取得 Google driving route，已用取還車站座標估算。")

            rent_total_cost, rent_per_person_cost, drive_details = self._apply_rental_pricing(
                drive_details,
                drive_time,
                rent_start.get("rental_car_options"),
                delay_min=walk1_time,
            )
            
            seg_walk1 = RouteSegment('walk', origin, rent_start, walk1_time, 0, "Walk to rental station")
            seg_rent = RouteSegment(
                'rental_car',
                rent_start,
                rent_end,
                drive_time,
                rent_total_cost,
                drive_details,
                per_person_cost_twd=rent_per_person_cost,
            )
            seg_walk2 = RouteSegment('walk', rent_end, dest, walk2_time, 0, "Walk to destination")
            
            res = CombinationResult(combo_id=3, segments=[seg_walk1, seg_rent, seg_walk2])
            res.calculate_totals()
            self.combo_results[3].append(res)

    def _build_combo_12_to_14(self):
        """補充直接移動方案：12=純步行、13=純自行車、14=純機車。"""
        origin = self.request["origin"]
        dest = self.request["destination"]
        straight_distance_km = RoutingUtils.calculate_distance_km(origin, dest)

        if self._can_use_walk_direct and (self._mode_preferred("walk") or straight_distance_km <= 1.8 or self._routes_quota_exhausted()):
            seg = self._create_direct_route_segment("walk", "walk", origin, dest, "Direct walking route", 5.0)
            if seg:
                res = CombinationResult(combo_id=12, segments=[seg])
                res.calculate_totals()
                self.combo_results[12].append(res)

        if self._can_use_bike and self._mode_preferred("bike"):
            seg = self._create_direct_route_segment("bike", "bike", origin, dest, "Direct bike route", 15.0)
            if seg:
                res = CombinationResult(combo_id=13, segments=[seg])
                res.calculate_totals()
                self.combo_results[13].append(res)

        if self._can_use_motor and self._mode_preferred("motor"):
            seg = self._create_direct_route_segment("motor", "motor", origin, dest, "Direct motor route", 32.0)
            if seg:
                res = CombinationResult(combo_id=14, segments=[seg])
                res.calculate_totals()
                self.combo_results[14].append(res)

    def _build_combo_4_to_7(self):
        origin = self.request["origin"]
        dest = self.request["destination"]

        if self._can_use_transit and self.base_transit_routes:
            gemini_boarding_nodes = self.apis.ask_gemini_for_transfer_nodes(self.base_transit_routes, "boarding")
            gemini_alighting_nodes = self.apis.ask_gemini_for_transfer_nodes(self.base_transit_routes, "alighting")

            # ---------------------------------------------------------
            # 組合 4: 起點 --> 租車 --> 大眾運輸(上車點) --> 終點
            # ---------------------------------------------------------
            if self._can_use_rental:
                for g_node in gemini_boarding_nodes:
                    board_node = g_node["node"]
                    rental_pair = self.apis.get_rental_stations(origin, board_node)
                    if not rental_pair:
                        continue
                    rent_start, rent_end = rental_pair
                    
                    drive_dist_m = RoutingUtils.calculate_distance_km(rent_start, rent_end) * 1000
                    if drive_dist_m < self.taxi_dist_threshold_m: continue
                        
                    drive_routes = self.apis.get_route(rent_start, rent_end, "driving")
                    if not drive_routes: continue
                    
                    d_route = drive_routes[0]
                    drive_time = d_route["duration_min"] + 20
                    
                    seg_walk1 = RouteSegment('walk', origin, rent_start, RoutingUtils.get_walking_time(RoutingUtils.calculate_distance_km(origin, rent_start)), 0)
                    rent_total_cost, rent_per_person_cost, rent_details = self._apply_rental_pricing(
                        d_route["details"],
                        drive_time,
                        rent_start.get("rental_car_options"),
                        delay_min=seg_walk1.duration_min,
                    )
                    seg_rent = RouteSegment(
                        'rental_car',
                        rent_start,
                        rent_end,
                        drive_time,
                        rent_total_cost,
                        rent_details,
                        per_person_cost_twd=rent_per_person_cost,
                    )
                    seg_walk2 = RouteSegment('walk', rent_end, board_node, RoutingUtils.get_walking_time(RoutingUtils.calculate_distance_km(rent_end, board_node)), 0)
                    
                    # 計算延遲：走路 + 租車 + 走路
                    delay_for_transit = seg_walk1.duration_min + seg_rent.duration_min + seg_walk2.duration_min
                    transit_routes = self.apis.get_route(board_node, dest, "transit", delay_min=delay_for_transit)
                    if not transit_routes: continue
                    t_route = transit_routes[0]
                    
                    seg_transit = RouteSegment(
                        'transit',
                        board_node,
                        dest,
                        t_route["duration_min"],
                        t_route["cost_twd"] * self.num_passengers,
                        t_route["details"],
                        per_person_cost_twd=t_route["cost_twd"],
                        base_route_index=g_node["route_index"],
                        station_index=g_node["station_index"],
                    )
                    
                    res = CombinationResult(combo_id=4, segments=[seg_walk1, seg_rent, seg_walk2, seg_transit])
                    res.calculate_totals()
                    self.combo_results[4].append(res)

            # ---------------------------------------------------------
            # 組合 5: 起點 --> 大眾運輸(下車點) --> 租車 --> 終點
            # ---------------------------------------------------------
            if self._can_use_rental:
                for g_node in gemini_alighting_nodes:
                    alight_node = g_node["node"]
                    
                    # 延遲為 0，因為大眾運輸是第一段
                    transit_routes = self.apis.get_route(origin, alight_node, "transit", delay_min=0)
                    if not transit_routes: continue
                    t_route = transit_routes[0]
                    seg_transit = RouteSegment(
                        'transit',
                        origin,
                        alight_node,
                        t_route["duration_min"],
                        t_route["cost_twd"] * self.num_passengers,
                        t_route["details"],
                        per_person_cost_twd=t_route["cost_twd"],
                        base_route_index=g_node["route_index"],
                        station_index=g_node["station_index"],
                    )
                    
                    rental_pair = self.apis.get_rental_stations(alight_node, dest)
                    if not rental_pair:
                        continue
                    rent_start, rent_end = rental_pair
                    drive_dist_m = RoutingUtils.calculate_distance_km(rent_start, rent_end) * 1000
                    if drive_dist_m < self.taxi_dist_threshold_m: continue
                        
                    drive_routes = self.apis.get_route(rent_start, rent_end, "driving")
                    if not drive_routes: continue
                    
                    d_route = drive_routes[0]
                    drive_time = d_route["duration_min"] + 20
                    
                    walk1_time = RoutingUtils.get_walking_time(RoutingUtils.calculate_distance_km(alight_node, rent_start))
                    walk2_time = RoutingUtils.get_walking_time(RoutingUtils.calculate_distance_km(rent_end, dest))
                    
                    delay_for_rental = t_route["duration_min"] + walk1_time
                    rent_total_cost, rent_per_person_cost, rent_details = self._apply_rental_pricing(
                        d_route["details"],
                        drive_time,
                        rent_start.get("rental_car_options"),
                        delay_min=delay_for_rental,
                    )
                    
                    seg_walk1 = RouteSegment('walk', alight_node, rent_start, walk1_time, 0)
                    seg_rent = RouteSegment(
                        'rental_car',
                        rent_start,
                        rent_end,
                        drive_time,
                        rent_total_cost,
                        rent_details,
                        per_person_cost_twd=rent_per_person_cost,
                    )
                    seg_walk2 = RouteSegment('walk', rent_end, dest, walk2_time, 0)
                    
                    res = CombinationResult(combo_id=5, segments=[seg_transit, seg_walk1, seg_rent, seg_walk2])
                    res.calculate_totals()
                    self.combo_results[5].append(res)

            # ---------------------------------------------------------
            # 組合 6.1: 起點 --> 計程車 --> 大眾運輸
            # ---------------------------------------------------------
            if self._can_use_taxi:
                for g_node in gemini_boarding_nodes:
                    board_node = g_node["node"]
                    seg_taxi = self._create_taxi_segment(origin, board_node, "Taxi to transit station")
                    if seg_taxi: 
                        transit_routes = self.apis.get_route(board_node, dest, "transit", delay_min=seg_taxi.duration_min)
                        if not transit_routes: continue
                        t_route = transit_routes[0]
                        seg_transit = RouteSegment(
                            'transit',
                            board_node,
                            dest,
                            t_route["duration_min"],
                            t_route["cost_twd"] * self.num_passengers,
                            t_route["details"],
                            per_person_cost_twd=t_route["cost_twd"],
                            base_route_index=g_node["route_index"],
                            station_index=g_node["station_index"],
                        )
                        
                        res = CombinationResult(combo_id=6, segments=[seg_taxi, seg_transit])
                        res.calculate_totals()
                        self.combo_results[6].append(res)

            # ---------------------------------------------------------
            # 組合 7.1: 大眾運輸 --> 計程車 --> 終點
            # ---------------------------------------------------------
            if self._can_use_taxi:
                for g_node in gemini_alighting_nodes:
                    alight_node = g_node["node"]
                    transit_routes = self.apis.get_route(origin, alight_node, "transit", delay_min=0)
                    if not transit_routes: continue
                    t_route = transit_routes[0]
                    seg_transit = RouteSegment(
                        'transit',
                        origin,
                        alight_node,
                        t_route["duration_min"],
                        t_route["cost_twd"] * self.num_passengers,
                        t_route["details"],
                        per_person_cost_twd=t_route["cost_twd"],
                        base_route_index=g_node["route_index"],
                        station_index=g_node["station_index"],
                    )
                    
                    seg_taxi = self._create_taxi_segment(alight_node, dest, "Taxi to destination", delay_min=t_route["duration_min"])
                    if seg_taxi:
                        res = CombinationResult(combo_id=7, segments=[seg_transit, seg_taxi])
                        res.calculate_totals()
                        self.combo_results[7].append(res)

        # ---------------------------------------------------------
        # 組合 6.2: 起點 --> 計程車 --> 租車 (不依賴大眾運輸)
        # ---------------------------------------------------------
        if self._can_use_taxi and self._can_use_rental:
            if self.combo_results[3]:
                combo3_segs = self.combo_results[3][0].segments
                seg_taxi = self._create_taxi_segment(origin, combo3_segs[1].start_location, "Taxi to rental station")
                if seg_taxi:
                    res = CombinationResult(combo_id=6, segments=[seg_taxi, combo3_segs[1], combo3_segs[2]])
                    res.calculate_totals()
                    self.combo_results[6].append(res)

        # ---------------------------------------------------------
        # 組合 7.2: 租車 --> 計程車 (不依賴大眾運輸)
        # ---------------------------------------------------------
        if self._can_use_taxi and self._can_use_rental:
                if self.combo_results[3]:
                    combo3_segs = self.combo_results[3][0].segments
                    # 延遲時間 = 組合 3 的 (第一段走路 + 租車時間)
                    delay_for_taxi = combo3_segs[0].duration_min + combo3_segs[1].duration_min
                    seg_taxi = self._create_taxi_segment(combo3_segs[1].end_location, dest, "Taxi to destination", delay_min=delay_for_taxi)
                    if seg_taxi:
                        res = CombinationResult(combo_id=7, segments=[combo3_segs[0], combo3_segs[1], seg_taxi])
                        res.calculate_totals()
                        self.combo_results[7].append(res)

    def _build_combo_8_to_11(self):
        origin = self.request["origin"]
        dest = self.request["destination"]
        is_night = self._is_night_time()

        # ---------------------------------------------------------
        # 組合 8: 起點 --> 計程車 --> 租車 --> 計程車 --> 終點 (最多 1 組)
        # ---------------------------------------------------------
        # 直接拿組合 3 的租車段，頭尾換成計程車
        if self._can_use_taxi and self._can_use_rental:
            if self.combo_results[3]:
                combo3_segs = self.combo_results[3][0].segments
                rent_start_node = combo3_segs[1].start_location
                rent_end_node = combo3_segs[1].end_location
                seg_taxi1 = self._create_taxi_segment(origin, rent_start_node, "Taxi to rental start")
                if seg_taxi1:
                    delay_for_taxi2 = seg_taxi1.duration_min + combo3_segs[1].duration_min
                    seg_taxi2 = self._create_taxi_segment(rent_end_node, dest, "Taxi to destination", delay_min=delay_for_taxi2)
                    if seg_taxi2:
                        res = CombinationResult(combo_id=8, segments=[seg_taxi1, combo3_segs[1], seg_taxi2])
                        res.calculate_totals()
                        self.combo_results[8].append(res)

        # ---------------------------------------------------------
        # 組合 9: 起點 --> 計程車 --> 租車 --> 大眾運輸 --> 終點 (最多 2 組)
        # ---------------------------------------------------------
        # 拿組合 4 的結果，把第一段 walk 換成 taxi
        if self._can_use_taxi and self._can_use_rental and self._can_use_transit:
            for combo4_res in self.combo_results[4]:
                seg_taxi = self._create_taxi_segment(origin, combo4_res.segments[1].start_location, "Taxi to rental start")
                if seg_taxi:
                    res = CombinationResult(combo_id=9, segments=[seg_taxi, combo4_res.segments[1], combo4_res.segments[2], combo4_res.segments[3]])
                    res.calculate_totals()
                    self.combo_results[9].append(res)

        # ---------------------------------------------------------
        # 組合 10: 起點 --> 大眾運輸 --> 租車 --> 計程車 --> 終點 (最多 2 組)
        # ---------------------------------------------------------
        # 拿組合 5 的結果，把最後一段 walk 換成 taxi
        if self._can_use_taxi and self._can_use_rental and self._can_use_transit:
            for combo5_res in self.combo_results[5]:
                # 累計前三段的時間:  transit + walk1 + rent
                delay_for_taxi = combo5_res.segments[0].duration_min + combo5_res.segments[1].duration_min + combo5_res.segments[2].duration_min
                seg_taxi = self._create_taxi_segment(combo5_res.segments[2].end_location, dest, "Taxi to destination", delay_min=delay_for_taxi)
                if seg_taxi:
                    res = CombinationResult(combo_id=10, segments=[combo5_res.segments[0], combo5_res.segments[1], combo5_res.segments[2], seg_taxi])
                    res.calculate_totals()
                    self.combo_results[10].append(res)

        # ---------------------------------------------------------
        # 組合 11: 頭尾(計程車/租車) --> 大眾運輸 --> 頭尾(計程車/租車) (最多 8 組)
        # ---------------------------------------------------------
        # 提取前半段 Prefix (組合 4 租車, 組合 6.1 計程車)
        prefixes = {
            "rental": self.combo_results[4], # [walk, rent, walk, transit]
            "taxi": [r for r in self.combo_results[6] if len(r.segments) == 2] # [taxi, transit]
        }
        # 提取後半段 Suffix (組合 5 租車, 組合 7.1 計程車)
        suffixes = {
            "rental": self.combo_results[5], # [transit, walk, rent, walk]
            "taxi": [r for r in self.combo_results[7] if len(r.segments) == 2] # [transit, taxi]
        }

        # 4 種排列組合: rental-rental, rental-taxi, taxi-rental, taxi-taxi
        for pre_type in ["rental", "taxi"]:
            # 前半段的權限檢查
            if pre_type == "taxi" and not self._can_use_taxi: continue
            if pre_type == "rental" and not self._can_use_rental: continue
            for suf_type in ["rental", "taxi"]:
                # 後半段的權限檢查
                if suf_type == "taxi" and not self._can_use_taxi: continue
                if suf_type == "rental" and not self._can_use_rental: continue
                combined_list = []
                for pre_res in prefixes[pre_type]:
                    for suf_res in suffixes[suf_type]:
                        pre_transit = pre_res.segments[-1]
                        suf_transit = suf_res.segments[0]
                        # 拼接條件: 確保它們來自同一個基準大眾運輸路線 (這裡用 details 簡單判定)
                        if pre_transit.base_route_index is not None and \
                           suf_transit.base_route_index is not None and \
                           pre_transit.base_route_index == suf_transit.base_route_index:
                            if pre_transit.station_index is not None and suf_transit.station_index is not None:
                                if pre_transit.station_index >= suf_transit.station_index:
                                    continue 
                            new_segments = pre_res.segments[:-1]
                            # 計算累積到現在的 delay_min，確保中段 Route API 的班次是準確的
                            accumulated_delay = sum(s.duration_min for s in new_segments)
                            # 呼叫 Route API 計算中間這段被擷取出來的大眾運輸實際時間與花費
                            mid_transit_routes = self.apis.get_route(
                                pre_transit.start_location, 
                                suf_transit.end_location, 
                                "transit",
                                delay_min=accumulated_delay # 傳入計算好的延遲
                            )
                            if not mid_transit_routes:
                                continue 
                            real_mid_route = mid_transit_routes[0]
                            mid_details = real_mid_route.get("details") or {}
                            if isinstance(mid_details, dict):
                                mid_details = {**mid_details, "label": "Spliced transit"}
                            mid_transit = RouteSegment(
                                mode='transit',
                                start_location=pre_transit.start_location,
                                end_location=suf_transit.end_location,
                                duration_min=real_mid_route["duration_min"], 
                                cost_twd=real_mid_route["cost_twd"] * self.num_passengers,
                                path_details=mid_details,
                                per_person_cost_twd=real_mid_route["cost_twd"],
                            )
                            # 這裡嚴格來說，後綴 (suf_res) 的結尾計程車/租車費用會有些微誤差，但還好
                            new_segments.append(mid_transit)
                            new_segments.extend(suf_res.segments[1:]) 
                            res = CombinationResult(combo_id=11, segments=new_segments)
                            res.calculate_totals()
                            combined_list.append(res)

                # 每種子組合取花費時間最短的前 2 個
                combined_list.sort(key=lambda x: x.total_duration_min)
                self.combo_results[11].extend(combined_list[:2])

    def _loc_signature(self, loc: Dict[str, Any]) -> tuple:
        return (round(float(loc.get("lat", 0)), 5), round(float(loc.get("lng", 0)), 5))

    def _result_signature(self, res: CombinationResult) -> tuple:
        segment_sig = tuple(
            (
                seg.mode,
                self._loc_signature(seg.start_location),
                self._loc_signature(seg.end_location),
                seg.duration_min,
                seg.cost_twd,
            )
            for seg in res.segments
        )
        return (res.combo_id, res.total_duration_min, res.total_cost_twd, segment_sig)

    def _append_unique_result(
        self,
        valid_results: List[CombinationResult],
        seen_signatures: set,
        res: CombinationResult,
    ) -> None:
        signature = self._result_signature(res)
        if signature in seen_signatures:
            return
        seen_signatures.add(signature)
        valid_results.append(res)

    def _prune_and_format_results(self) -> List[CombinationResult]:
        """
        剪枝邏輯：
        1. 組合 1~3 與直接移動組合 12~14 會保底保留。
        2. 其他組合若時間與花費皆大於基準組合中的某個選項，則剔除。
        """
        valid_results = []
        seen_signatures = set()
        baselines = []
        
        # 確立基準 (Baseline) 並保底保留原始主方案與直接移動方案。
        baseline_ids = [1, 2, 3, 12, 13, 14]
        for i in baseline_ids:
            for res in self.combo_results[i]:
                baselines.append((res.total_duration_min, res.total_cost_twd))
                self._append_unique_result(valid_results, seen_signatures, res)
                
        # 審查非基準組合。
        for i in range(4, 15):
            if i in baseline_ids:
                continue
            for res in self.combo_results[i]:
                is_worse_than_baseline = False
                
                # 若該組合的花費時間與金錢 "都" 超過組合 1~3 的「某一個」，則剔除
                for b_time, b_cost in baselines:
                    if res.total_duration_min > b_time and res.total_cost_twd > b_cost:
                        is_worse_than_baseline = True
                        break # 確定劣質，跳出基準比對
                
                if not is_worse_than_baseline:
                    self._append_unique_result(valid_results, seen_signatures, res)
                    
        valid_results.sort(
            key=lambda res: (res.combo_id, res.total_duration_min, res.total_cost_twd)
        )
        return valid_results


def _status_for_cli(agent: RoutingAgent, include_polyline: bool = False) -> Dict[str, Any]:
    status = agent.run_pipeline_with_status(include_polyline=include_polyline)
    return {
        "status": status["status"],
        "warnings": status["warnings"],
        "notes": status["notes"],
        "request": agent.request,
        "route_plans": status["route_plans"],
    }


def main() -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Run RoutingAgent from a JSON request.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--request-file", "-i", help="Input Agent 產出的 JSON 檔案")
    source.add_argument("--request-json", help="JSON 字串")
    parser.add_argument("--output", "-o", help="輸出 routing 結果 JSON 檔案")
    parser.add_argument("--include-polyline", action="store_true", help="輸出 encoded polyline")
    args = parser.parse_args()

    try:
        if args.request_file:
            with open(args.request_file, "r", encoding="utf-8") as file:
                request_json = json.load(file)
        else:
            request_json = json.loads(args.request_json)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"讀取 request JSON 失敗：{exc}", file=sys.stderr)
        return 2

    agent = RoutingAgent(request_json)
    payload = _status_for_cli(agent, include_polyline=args.include_polyline)
    output_text = json.dumps(payload, ensure_ascii=False, indent=2)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as file:
            file.write(output_text + "\n")

    print(output_text)
    return 0 if payload["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
