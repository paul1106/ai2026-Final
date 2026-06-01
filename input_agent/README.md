# Input Agent

接受使用者的自然語言或表單輸入，輸出結構化 JSON，供 Graph Builder 與 RL 排序層使用。

---

## 環境設置

```bash
conda create -n ai2026 python=3.11 -y
conda activate ai2026
TMPDIR=~/tmp mkdir -p ~/tmp && TMPDIR=~/tmp pip install -r requirements.txt --no-cache-dir
```

---

## 模型與 vLLM Server

**模型：** `Qwen/Qwen3.5-9B`，bfloat16，需要約 18 GB VRAM。

使用 vLLM 提供 OpenAI-compatible API，透過 Function Calling 強制模型輸出符合 schema 的 JSON，不依賴 prompt 格式控制。

先確認可用 GPU：

```bash
nvidia-smi
```

啟動 server（以 GPU 5 為例）：

```bash
CUDA_DEVICE_ORDER=PCI_BUS_ID \
CUDA_VISIBLE_DEVICES=5 \
VLLM_USE_FLASHINFER_SAMPLER=0 \
VLLM_ATTENTION_BACKEND=FLASH_ATTN \
bash input_agent/start_server.sh
```

看到以下訊息代表 server 就緒：

```
INFO:     Application startup complete.
```

`llm` 模式需要 server 先啟動，`form` 模式不需要。

---

## 整合使用

在 repo 根目錄安裝後，直接 import：

```python
from input_agent import get_travel_request, validate

# LLM 模式（需要 vLLM server）
result = get_travel_request(mode="llm", user_input="明天早上九點從台北車站去北投，有點趕")

# 表單模式（互動式 CLI，不需要 vLLM）
result = get_travel_request(mode="form")

# 驗證輸出格式（選用）
errors = validate(result)
if errors:
    print("格式有誤：", errors)
else:
    print("驗證通過")
```

`user_input` 省略時，`llm` 模式會自動呼叫 `input()` 讓使用者輸入。

**回傳範例：**

```json
{
  "origin": { "name": "台北車站", "lat": null, "lng": null },
  "destination": { "name": "北投", "lat": null, "lng": null },
  "departure_time": { "datetime": "2026-06-02T09:00:00", "is_asap": false },
  "arrival_time": { "datetime": null, "is_deadline": false },
  "preferences": {
    "urgency": "high",
    "priority": "time",
    "max_budget_twd": null,
    "max_duration_min": null,
    "avoid_modes": [],
    "preferred_modes": [],
    "num_passengers": null,
    "other_preferences": []
  },
  "context": {
    "time_period": "morning_rush",
    "raw_input": "明天早上九點從台北車站去北投，有點趕"
  }
}
```

---

## CLI 執行

從 repo 根目錄執行：

```bash
# LLM 模式（互動式，需要 vLLM）
python -m input_agent.main --mode llm

# 表單模式（不需要 vLLM）
python -m input_agent.main --mode form
```

---

## 批次測試

18 個預設測試案例，執行全部並驗證格式：

```bash
# 只看輸出
python tests/test_input_agent.py

# 儲存結果到 JSON
python tests/test_input_agent.py --output results.json
```

---

## 輸出 JSON Schema

### `origin` / `destination`

| 欄位 | 型別 | 說明 |
|------|------|------|
| `name` | `string` | 使用者輸入的地名，不做改寫 |
| `lat` | `float \| null` | 緯度，留 null 待後續 geocoding |
| `lng` | `float \| null` | 經度，留 null 待後續 geocoding |

### `departure_time`

| 欄位 | 型別 | 說明 |
|------|------|------|
| `datetime` | `string \| null` | ISO 8601，例如 `"2026-06-02T09:00:00"` |
| `is_asap` | `boolean` | 使用者說「現在／馬上」時為 `true` |

### `arrival_time`

| 欄位 | 型別 | 說明 |
|------|------|------|
| `datetime` | `string \| null` | 未提及則為 `null` |
| `is_deadline` | `boolean` | `true`：硬性限制；`false`：偏好 |

### `preferences`

| 欄位 | 型別 | 可選值 | 說明 |
|------|------|--------|------|
| `urgency` | `string` | `low` / `medium` / `high` | 緊急程度 |
| `priority` | `string` | `time` / `cost` / `balanced` / `reliable` | 最在意的維度 |
| `max_budget_twd` | `integer \| null` | — | 費用上限（新台幣） |
| `max_duration_min` | `integer \| null` | — | 時間上限（分鐘） |
| `avoid_modes` | `array` | 見下表 | 不想搭的運具 |
| `preferred_modes` | `array` | 見下表 | 偏好的運具 |
| `num_passengers` | `integer \| null` | — | 旅行人數（含自己） |
| `other_preferences` | `array[string]` | — | 無法歸類的偏好，保留原文 |

**運具代碼：**

| 代碼 | 說明 |
|------|------|
| `mrt` | 捷運 |
| `bus` | 公車 |
| `bike` | 共享單車（YouBike） |
| `shared_car` | LINE GO 共享汽車 |
| `taxi` | LINE GO 計程車 |

### `context`

| 欄位 | 型別 | 可選值 | 說明 |
|------|------|--------|------|
| `time_period` | `string` | `morning_rush` / `afternoon` / `evening_rush` / `night` | 從出發時間自動推算 |
| `raw_input` | `string \| null` | — | 使用者原始輸入；`form` 模式為 `null` |

**`time_period` 時段對應：**

| 值 | 時間 |
|----|------|
| `morning_rush` | 07:00 – 09:00 |
| `afternoon` | 09:00 – 17:00 |
| `evening_rush` | 17:00 – 20:00 |
| `night` | 20:00 – 07:00 |
