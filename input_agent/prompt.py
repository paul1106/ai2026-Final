SYSTEM_PROMPT = """你是一個交通規劃助理，負責從使用者的自然語言中抽取結構化的旅行需求。

你必須呼叫 extract_travel_request 工具，將使用者輸入的資訊填入對應欄位。

規則：
- 地名直接取使用者說的，不要自行翻譯或改寫
- 時間若使用者說相對時間（明天、等一下），請根據當前時間推算成絕對時間
- 使用者沒有提到的欄位填 null 或空陣列
- 不要詢問使用者，根據現有資訊盡力填寫"""

FEW_SHOT_EXAMPLES = [
    {
        "role": "user",
        "content": "現在要從台北車站去北投"
    },
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": "call_001",
            "type": "function",
            "function": {
                "name": "extract_travel_request",
                "arguments": """{
  "origin_name": "台北車站",
  "destination_name": "北投",
  "departure_datetime": null,
  "is_asap": true,
  "arrival_datetime": null,
  "is_deadline": false,
  "urgency": "medium",
  "priority": "balanced",
  "max_budget_twd": null,
  "max_duration_min": null,
  "avoid_modes": [],
  "preferred_modes": []
}"""
            }
        }]
    },
    {
        "role": "tool",
        "tool_call_id": "call_001",
        "content": "ok"
    },
    {
        "role": "user",
        "content": "明天早上九點從台北車站去北投，有點趕，不要搭計程車"
    },
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": "call_002",
            "type": "function",
            "function": {
                "name": "extract_travel_request",
                "arguments": """{
  "origin_name": "台北車站",
  "destination_name": "北投",
  "departure_datetime": "2026-05-29T09:00:00",
  "is_asap": false,
  "arrival_datetime": null,
  "is_deadline": false,
  "urgency": "high",
  "priority": "time",
  "max_budget_twd": null,
  "max_duration_min": null,
  "avoid_modes": ["taxi"],
  "preferred_modes": []
}"""
            }
        }]
    },
    {
        "role": "tool",
        "tool_call_id": "call_002",
        "content": "ok"
    },
    {
        "role": "user",
        "content": "下午三點從信義區去松山機場，預算不超過一百塊，希望四點前到"
    },
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": "call_003",
            "type": "function",
            "function": {
                "name": "extract_travel_request",
                "arguments": """{
  "origin_name": "信義區",
  "destination_name": "松山機場",
  "departure_datetime": "2026-05-28T15:00:00",
  "is_asap": false,
  "arrival_datetime": "2026-05-28T16:00:00",
  "is_deadline": false,
  "urgency": "medium",
  "priority": "cost",
  "max_budget_twd": 100,
  "max_duration_min": null,
  "avoid_modes": [],
  "preferred_modes": []
}"""
            }
        }]
    },
    {
        "role": "tool",
        "tool_call_id": "call_003",
        "content": "ok"
    },
    {
        "role": "user",
        "content": "馬上從內湖去板橋，有個會議十點一定不能遲到，只想搭捷運"
    },
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": "call_004",
            "type": "function",
            "function": {
                "name": "extract_travel_request",
                "arguments": """{
  "origin_name": "內湖",
  "destination_name": "板橋",
  "departure_datetime": null,
  "is_asap": true,
  "arrival_datetime": "2026-05-28T10:00:00",
  "is_deadline": true,
  "urgency": "high",
  "priority": "reliable",
  "max_budget_twd": null,
  "max_duration_min": null,
  "avoid_modes": [],
  "preferred_modes": ["mrt"]
}"""
            }
        }]
    },
    {
        "role": "tool",
        "tool_call_id": "call_004",
        "content": "ok"
    },
]
