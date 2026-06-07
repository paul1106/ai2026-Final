import json
import math
import os
import argparse

def get_mode_flow_text(segments):
    """ 將 segments 中的交通工具模式串接成直觀的流程字串 """
    mode_mapping = {
        "transit": "大眾運輸",
        "taxi": "計程車",
        "rental_car": "共享汽車",
        "walk": "步行"
    }
    flow = []
    for seg in segments:
        mode_eng = seg.get("mode", "walk")
        mode_zh = mode_mapping.get(mode_eng, mode_eng)
        if not flow or flow[-1] != mode_zh:
            flow.append(mode_zh)
    return " ➔ ".join(flow)

def calculate_scores(route_plans, preferences_dict):
    """
    根據評分公式計算每一條路線的分數
    【優化】：引入 Constraint Pruning 硬過濾機制，若踩到 avoid 限制則直接淘汰。
    """
    avoid_modes = preferences_dict.get("avoid_modes", [])
    
    # --- 1. Pipeline 階段 3: Constraint Pruning (硬過濾) ---
    valid_plans = []
    for r in route_plans:
        should_prune = False
        r_modes = r["modes"]
        
        # 語意對齊過濾：如果使用者不想搭 mrt 或 bus，且這條路線包含大眾運輸(transit)
        if "transit" in r_modes and ("mrt" in avoid_modes or "bus" in avoid_modes):
            should_prune = True
        
        # 精準匹配過濾
        for mode in r_modes:
            if mode in avoid_modes:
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

    reranked_plans = []
    
    for i, r in enumerate(valid_plans):
        mode_flow = get_mode_flow_text(r["segments"])

        # 指標子分數計算
        time_score = 1.0 if max_dur == min_dur else (max_dur - r["total_duration_min"]) / (max_dur - min_dur)
        cost_score = 1.0 if max_cost == min_cost else (max_cost - r["total_cost_twd"]) / (max_cost - min_cost)
        walk_score = 1.0 if max_walk == min_walk else (max_walk - walk_durations[i]) / (max_walk - min_walk)
        transfer_score = 1.0 if max_trans == min_trans else (max_trans - transfers[i]) / (max_trans - min_trans)
            
        risk_score = 1.0
        if "rental_car" in r["modes"] or "taxi" in r["modes"]:
            risk_score = 0.8

        # 綜合效益分數 (此時池子裡都是乾淨的路線，偏好分皆為 1.0)
        utility_score = (
            0.30 * time_score +
            0.25 * cost_score +
            0.15 * walk_score +
            0.10 * transfer_score +
            0.10 * risk_score +
            0.10 * 1.0
        )
        
        plan_computed = r.copy()
        plan_computed["mode_flow"] = mode_flow
        plan_computed["computed_metrics"] = {
            "walk_duration_min": walk_durations[i],
            "transfer_count": transfers[i],
            "preference_score": 1.0,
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

def main():
    parser = argparse.ArgumentParser(description="Output Agent - Final Hard Filter Edition")
    parser.add_argument("--routing-result", type=str, default=".last_routing_result.json")
    parser.add_argument("--output", type=str, default=".last_output_agent_recommendation.json")
    args = parser.parse_args()

    if not os.path.exists(args.routing_result):
        print(f"錯誤：找不到輸入檔案 {args.routing_result}")
        return

    with open(args.routing_result, "r", encoding="utf-8") as f:
        routing_data = json.load(f)

    route_plans = routing_data["route_plans"]
    preferences_dict = routing_data["request"]["preferences"]

    print(f"成功載入 {len(route_plans)} 筆原始路線方案。開始進行硬性約束過濾與多元化重排...")

    reranked_plans = calculate_scores(route_plans, preferences_dict)
    recommendations = select_recommendations(reranked_plans)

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

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, indent=2, ensure_ascii=False)
    print(f"\n[系統提示] 推薦結果已導出至: {args.output}")

    best_combo_id = recommendations["綜合推薦方案"]["combo_id"]
    save_feedback(selected_combo_id=best_combo_id, rating=5)

if __name__ == "__main__":
    main()