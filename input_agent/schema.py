EXTRACT_TOOL = {
    "type": "function",
    "function": {
        "name": "extract_travel_request",
        "description": "從使用者的自然語言中抽取旅行規劃所需的結構化資訊",
        "parameters": {
            "type": "object",
            "properties": {
                "origin_name": {
                    "type": "string",
                    "description": "起點地名，直接取使用者說的地名"
                },
                "destination_name": {
                    "type": "string",
                    "description": "終點地名，直接取使用者說的地名"
                },
                "departure_datetime": {
                    "type": ["string", "null"],
                    "description": "出發時間，ISO 8601 格式（2026-05-29T09:00:00）。使用者未提及則為 null"
                },
                "is_asap": {
                    "type": "boolean",
                    "description": "是否立即出發。使用者說現在、馬上、立刻時為 true"
                },
                "arrival_datetime": {
                    "type": ["string", "null"],
                    "description": "預期抵達時間，ISO 8601 格式。使用者未提及則為 null"
                },
                "is_deadline": {
                    "type": "boolean",
                    "description": "抵達時間是否為硬性限制。「一定要」、「不能遲到」為 true；「希望」、「大概」為 false"
                },
                "urgency": {
                    "type": "string",
                    "enum": ["low", "medium", "high"],
                    "description": "緊急程度。有點趕/趕時間/不能遲到 → high；普通 → medium；隨便/慢慢來 → low"
                },
                "priority": {
                    "type": "string",
                    "enum": ["time", "cost", "balanced", "reliable"],
                    "description": "最在意的維度。趕時間 → time；省錢/便宜 → cost；穩/不想撲空 → reliable；沒特別說 → balanced"
                },
                "max_budget_twd": {
                    "type": ["integer", "null"],
                    "description": "最高可接受費用（新台幣整數）。使用者未提及則為 null"
                },
                "max_duration_min": {
                    "type": ["integer", "null"],
                    "description": "最長可接受行程時間（分鐘整數）。使用者未提及則為 null"
                },
                "avoid_modes": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["mrt", "bus", "bike", "shared_car", "taxi"]
                    },
                    "description": "使用者明確不想搭的運具。不要搭/不想搭 → 放進來"
                },
                "preferred_modes": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["mrt", "bus", "bike", "shared_car", "taxi"]
                    },
                    "description": "使用者明確想搭的運具。想搭/只要 → 放進來"
                },
                "num_passengers": {
                    "type": ["integer", "null"],
                    "description": "旅行人數（含自己）。使用者未提及則為 null，預設視為 1 人"
                },
                "other_preferences": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "無法歸類到其他欄位的偏好或限制，以條列方式保留使用者原意。例如：['有大行李不方便走路', '希望不要轉車太多次', '同行有老人行動不便']"
                }
            },
            "required": [
                "origin_name",
                "destination_name",
                "is_asap",
                "is_deadline",
                "urgency",
                "priority",
                "avoid_modes",
                "preferred_modes"
            ]
        }
    }
}
