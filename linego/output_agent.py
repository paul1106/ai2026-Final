import json
import math
import os
import argparse
import re

def get_mode_flow_text(segments):
    """ 將 segments 中的交通工具模式串接成直觀的流程字串 """
    mode_mapping = {
        "transit": "大眾運輸",
        "taxi": "計程車",
        "rental_car": "LINE GO 租車",
        "walk": "步行",
        "bike": "自行車",
        "motor": "機車",
    }
    flow = []
    for seg in segments:
        mode_eng = seg.get("mode", "walk")
        mode_zh = mode_mapping.get(mode_eng, mode_eng)
        if not flow or flow[-1] != mode_zh:
            flow.append(mode_zh)
    non_walk_flow = [item for item in flow if item != "步行"]
    if non_walk_flow:
        compact = []
        for item in non_walk_flow:
            if not compact or compact[-1] != item:
                compact.append(item)
        return " ➔ ".join(compact)
    return "步行"

def _mode_is_avoided(route_mode, avoid_modes):
    avoid_set = set(avoid_modes)
    if route_mode == "rental_car" and ("shared_car" in avoid_set or "rental_car" in avoid_set):
        return True
    if route_mode == "transit" and {"transit", "mrt", "bus", "train", "hsr"} & avoid_set:
        return True
    return route_mode in avoid_set

def _preferred_score(route_modes, preferred_modes):
    if not preferred_modes:
        return 0.0

    route_mode_set = set(route_modes)
    non_walk_modes = [mode for mode in route_modes if mode != "walk"]
    matched = 0
    for mode in preferred_modes:
        if mode == "walk":
            if route_modes and not non_walk_modes:
                matched += 1
        elif mode in route_mode_set:
            matched += 1
        elif mode in {"mrt", "bus", "transit"} and "transit" in route_mode_set:
            matched += 1
        elif mode in {"shared_car", "rental_car"} and "rental_car" in route_mode_set:
            matched += 1
    return matched / len(preferred_modes)

def _request_text(preferences_dict=None, raw_input=None):
    parts = [str(raw_input or "")]
    if preferences_dict:
        other_preferences = preferences_dict.get("other_preferences", [])
        if isinstance(other_preferences, list):
            parts.extend(str(item) for item in other_preferences)
        elif other_preferences:
            parts.append(str(other_preferences))
    return " ".join(parts).lower()

def _prefers_slower(text):
    if re.search(r"(不要|不想|不能|避免|別).{0,5}(慢|太慢)", text):
        return False
    return bool(re.search(r"(越慢越好|最慢|又慢|(?:我要|我想要|想要|要|希望).{0,4}慢)", text))

def _prefers_expensive(text):
    if re.search(r"(不要|不想|不能|避免|別|太).{0,5}(貴|高價)", text):
        return False
    if re.search(r"(不在乎價格|不限預算|預算不限|價格不重要|不怕貴|貴也可以)", text):
        return False
    return bool(re.search(r"(越貴越好|最貴|又貴|(?:我要|我想要|想要|要|希望).{0,4}(貴|高價))", text))

def _score_directions(preferences_dict, raw_input=None):
    text = _request_text(preferences_dict, raw_input)
    directions = {
        "time": "lower",
        "cost": "lower",
        "walk": "lower",
        "transfer": "lower",
        "risk": "higher",
        "preferred": "higher",
    }
    if _prefers_slower(text):
        directions["time"] = "higher"
    if _prefers_expensive(text):
        directions["cost"] = "higher"
    return directions

def _intent_flags(preferences_dict, raw_input=None):
    text = _request_text(preferences_dict, raw_input)
    return {
        "prefers_slower": _prefers_slower(text),
        "prefers_expensive": _prefers_expensive(text),
    }

def _scaled_score(value, min_value, max_value, direction="lower"):
    if max_value == min_value:
        return 1.0
    if direction == "higher":
        return (value - min_value) / (max_value - min_value)
    return (max_value - value) / (max_value - min_value)

def _weight_multipliers(preferences_dict, raw_input=None):
    text = _request_text(preferences_dict, raw_input)
    preferred_modes = preferences_dict.get("preferred_modes", [])
    other_preferences = preferences_dict.get("other_preferences", [])
    intent_flags = _intent_flags(preferences_dict, raw_input)
    prefers_slower = intent_flags["prefers_slower"]
    prefers_expensive = intent_flags["prefers_expensive"]
    multipliers = {
        "time": 1.0,
        "cost": 1.0,
        "walk": 1.0,
        "transfer": 1.0,
        "risk": 1.0,
        "preferred": 1.0 if preferred_modes else 0.0,
    }

    priority = preferences_dict.get("priority")
    urgency = preferences_dict.get("urgency")
    if priority == "time":
        multipliers["time"] *= 1.8
        multipliers["cost"] *= 0.75
    elif priority == "cost":
        multipliers["cost"] *= 1.8
        multipliers["time"] *= 0.85
    elif priority == "reliable":
        multipliers["risk"] *= 1.6
        multipliers["transfer"] *= 1.35

    if urgency == "high":
        multipliers["time"] *= 1.35
    elif urgency == "low" and not prefers_slower:
        multipliers["time"] *= 0.65
    if preferences_dict.get("max_budget_twd"):
        multipliers["cost"] *= 1.25
    if preferences_dict.get("max_duration_min"):
        multipliers["time"] *= 1.25

    if preferred_modes:
        multipliers["preferred"] *= 1.6
        if "walk" in preferred_modes:
            multipliers["preferred"] *= 1.4

    if any(item in other_preferences for item in ["少走路", "需要無障礙設施", "有大件行李", "帶小孩"]):
        multipliers["walk"] *= 2.2
    if "不要轉車太多次" in other_preferences:
        multipliers["transfer"] *= 1.8
    if any(item in other_preferences for item in ["希望舒適", "需要無障礙設施", "有大件行李", "帶小孩", "帶寵物"]):
        multipliers["risk"] *= 1.35

    if re.search(r"(越快越好|最快|時間最短|很趕|趕時間)", text):
        multipliers["time"] *= 2.0
    elif re.search(r"(快一些|快一點|盡快|比較快)", text):
        multipliers["time"] *= 1.5
    if prefers_slower:
        multipliers["time"] *= 3.2

    if re.search(r"(便宜|省錢|低成本|最省)", text):
        multipliers["cost"] *= 2.0
    if re.search(r"(不在乎價格|不限預算|預算不限|價格不重要)", text):
        multipliers["cost"] *= 0.25
        multipliers["time"] *= 1.2
    if re.search(r"(不怕貴|貴也可以)", text):
        multipliers["cost"] *= 0.45
    if prefers_expensive:
        multipliers["cost"] *= 3.0

    if prefers_slower and prefers_expensive:
        multipliers["walk"] *= 0.45
        multipliers["transfer"] *= 0.45
        multipliers["risk"] *= 0.45

    if re.search(r"(少走路|不要走太多路|不想走太多路)", text):
        multipliers["walk"] *= 3.0
    if re.search(r"(少轉乘|少轉車|不要轉車|不要轉乘)", text):
        multipliers["transfer"] *= 2.0
    if re.search(r"(全程|一路|只想|只要|只有|只|純|完全).{0,6}(走路|步行)|(?:走路|步行).{0,6}(全程|一路)", text):
        multipliers["preferred"] = max(multipliers["preferred"], 2.2)
        multipliers["walk"] *= 1.4

    return multipliers

def _normalized_weights(preferences_dict, raw_input=None):
    base_weights = {
        "time": 0.30,
        "cost": 0.25,
        "walk": 0.15,
        "transfer": 0.10,
        "risk": 0.10,
        "preferred": 0.10,
    }
    multipliers = _weight_multipliers(preferences_dict, raw_input)
    weighted = {
        key: max(0.0, base_weights[key] * multipliers[key])
        for key in base_weights
    }
    total = sum(weighted.values()) or 1.0
    return {key: value / total for key, value in weighted.items()}, multipliers

def calculate_scores(route_plans, preferences_dict, raw_input=None):
    """
    根據評分公式計算每一條路線的分數
    【優化】：引入 Constraint Pruning 硬過濾機制，若踩到 avoid 限制則直接淘汰。
    """
    avoid_modes = preferences_dict.get("avoid_modes", [])
    preferred_modes = preferences_dict.get("preferred_modes", [])
    
    # --- 1. Pipeline 階段 3: Constraint Pruning (硬過濾) ---
    valid_plans = []
    for r in route_plans:
        should_prune = False
        r_modes = r["modes"]
        
        # 精準匹配過濾
        for mode in r_modes:
            if _mode_is_avoided(mode, avoid_modes):
                should_prune = True
                
        if not should_prune:
            valid_plans.append(r)
            
    # 如果過濾後名單空了（防止極端情況），就保留原樣不進行硬過濾
    if not valid_plans:
        valid_plans = route_plans
        print("[系統提示] 由於過濾後無可用路線，暫時停用硬過濾限制。")

    # --- 2. 數據指標提取與縮放 ---
    durations = [r["total_duration_min"] for r in valid_plans]
    costs = [r["total_cost_twd"] for r in valid_plans]
    
    walk_durations = []
    for r in valid_plans:
        w_time = sum(seg["duration_min"] for seg in r["segments"] if seg["mode"] == "walk")
        walk_durations.append(w_time)
        
    transfers = []
    for r in valid_plans:
        main_segments = [seg for seg in r["segments"] if seg["mode"] != "walk"]
        transfer_count = max(0, len(main_segments) - 1)
        transfers.append(transfer_count)

    max_dur, min_dur = max(durations), min(durations)
    max_cost, min_cost = max(costs), min(costs)
    max_walk, min_walk = max(walk_durations), min(walk_durations)
    max_trans, min_trans = max(transfers), min(transfers)
    weights, multipliers = _normalized_weights(preferences_dict, raw_input)
    directions = _score_directions(preferences_dict, raw_input)
    intent_flags = _intent_flags(preferences_dict, raw_input)

    reranked_plans = []
    
    for i, r in enumerate(valid_plans):
        mode_flow = get_mode_flow_text(r["segments"])

        # 指標子分數計算
        time_score = _scaled_score(r["total_duration_min"], min_dur, max_dur, directions["time"])
        cost_score = _scaled_score(r["total_cost_twd"], min_cost, max_cost, directions["cost"])
        walk_score = _scaled_score(walk_durations[i], min_walk, max_walk, directions["walk"])
        transfer_score = _scaled_score(transfers[i], min_trans, max_trans, directions["transfer"])
        preferred_score = _preferred_score(r["modes"], preferred_modes)
            
        risk_score = 1.0
        if "rental_car" in r["modes"] or "taxi" in r["modes"] or "motor" in r["modes"]:
            risk_score = 0.8

        component_scores = {
            "time": time_score,
            "cost": cost_score,
            "walk": walk_score,
            "transfer": transfer_score,
            "risk": risk_score,
            "preferred": preferred_score,
        }

        utility_score = (
            weights["time"] * time_score +
            weights["cost"] * cost_score +
            weights["walk"] * walk_score +
            weights["transfer"] * transfer_score +
            weights["risk"] * risk_score +
            weights["preferred"] * preferred_score
        )
        
        plan_computed = r.copy()
        plan_computed["mode_flow"] = mode_flow
        plan_computed["computed_metrics"] = {
            "walk_duration_min": walk_durations[i],
            "transfer_count": transfers[i],
            "preference_score": preferred_score,
            "component_scores": {key: round(value, 4) for key, value in component_scores.items()},
            "intent_flags": intent_flags,
            "score_directions": directions,
            "weight_multipliers": {key: round(value, 4) for key, value in multipliers.items()},
            "weights": {key: round(value, 4) for key, value in weights.items()},
            "utility_score": round(utility_score, 4)
        }
        reranked_plans.append(plan_computed)
        
    return reranked_plans

def select_recommendations(reranked_plans):
    """ 自適應核心指標優先 + 交通工具維度多元化 """
    if not reranked_plans:
        return {}

    recommendations = {}
    best_utility = max(reranked_plans, key=lambda x: x["computed_metrics"]["utility_score"])
    recommendations["綜合推薦方案"] = best_utility

    absolute_fastest = min(reranked_plans, key=lambda x: x["total_duration_min"])
    recommendations["最快方案"] = absolute_fastest

    absolute_cheapest = min(reranked_plans, key=lambda x: x["total_cost_twd"])
    recommendations["最省錢方案"] = absolute_cheapest

    used_modes = set()
    for plan in [best_utility, absolute_fastest, absolute_cheapest]:
        main_modes = [m for m in plan["modes"] if m != "walk"]
        if main_modes:
            used_modes.add(main_modes[0])

    diverse_backup = None
    remaining_plans = [p for p in reranked_plans if p["combo_id"] != best_utility["combo_id"]]
    
    for plan in remaining_plans:
        plan_main_modes = [m for m in plan["modes"] if m != "walk"]
        if plan_main_modes and plan_main_modes[0] not in used_modes:
            diverse_backup = plan
            break
            
    if diverse_backup:
        recommendations["多元備選方案(不同工具)"] = diverse_backup
    else:
        recommendations["最少步行方案"] = min(reranked_plans, key=lambda x: x["computed_metrics"]["walk_duration_min"])

    return recommendations

def save_feedback(selected_combo_id, rating, output_csv="user_feedback.csv"):
    file_exists = os.path.isfile(output_csv)
    with open(output_csv, mode="a", encoding="utf-8") as f:
        if not file_exists:
            f.write("selected_combo_id,rating\n")
        f.write(f"{selected_combo_id},{rating}\n")
    print(f"\n[Feedback] 使用者回饋已儲存至 {output_csv}")

def build_output_payload(routing_data):
    route_plans = routing_data["route_plans"]
    preferences_dict = routing_data["request"]["preferences"]
    raw_input = (routing_data["request"].get("context") or {}).get("raw_input")

    reranked_plans = calculate_scores(route_plans, preferences_dict, raw_input)
    recommendations = select_recommendations(reranked_plans)

    output_payload = {
        "status": "ok",
        "user_request_summary": routing_data["request"]["context"]["raw_input"],
        "recommendations": {
            tag: {
                "combo_id": p["combo_id"],
                "combo_meaning": p["mode_flow"],
                "summary": p["summary"],
                "total_duration_min": p["total_duration_min"],
                "total_cost_twd": p["total_cost_twd"],
                "metrics": p["computed_metrics"],
                "detailed_segments": p["segments"]
            } for tag, p in recommendations.items()
        }
    }
    return output_payload, recommendations

def main():
    parser = argparse.ArgumentParser(description="Run Output Agent recommendation scoring.")
    parser.add_argument("--routing-result", type=str, default=".last_routing_result.json")
    parser.add_argument("--output", type=str, default=".last_output_agent_recommendation.json")
    parser.add_argument("--feedback-output", type=str, default="user_feedback.csv")
    args = parser.parse_args()

    if not os.path.exists(args.routing_result):
        print(f"錯誤：找不到輸入檔案 {args.routing_result}")
        return

    with open(args.routing_result, "r", encoding="utf-8") as f:
        routing_data = json.load(f)

    print(f"成功載入 {len(routing_data['route_plans'])} 筆原始路線方案。開始進行硬性約束過濾與多元化重排...")

    output_payload, recommendations = build_output_payload(routing_data)

    print("\n" + "="*60)
    print(" OUTPUT AGENT")
    print("="*60)
    
    for tag, plan in recommendations.items():
        metrics = plan["computed_metrics"]
        print(f"【{tag}】")
        print(f"  -> 組合編號: 組合 {plan['combo_id']}")
        print(f"  -> 工具流程: {plan['mode_flow']}")
        print(f"  -> 路線摘要: {plan['summary']}")
        print(f"  -> 行程時間: {plan['total_duration_min']} 分鐘 | 總花費: NT${plan['total_cost_twd']}")
        print(f"  -> 步行時間: {metrics['walk_duration_min']} 分鐘 | 轉乘次數: {metrics['transfer_count']} 次")
        print(f"  -> 效益分數: {metrics['utility_score']}")
        print(f"  -> 📍 實際導航詳細路線：")
        for seg in plan["segments"]:
            print(f"     [段落] {seg['title']} ({seg['duration_min']}分鐘, {seg.get('distance_km', 0)}km)")
            for ins in seg.get("instructions", []):
                print(f"       * {ins}")
        print("-" * 50)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, indent=2, ensure_ascii=False)
    print(f"\n[系統提示] 推薦結果已導出至: {args.output}")

    best_combo_id = recommendations["綜合推薦方案"]["combo_id"]
    save_feedback(selected_combo_id=best_combo_id, rating=5, output_csv=args.feedback_output)

if __name__ == "__main__":
    main()
