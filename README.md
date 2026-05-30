# AI2026 Final Project — 多運具 Pareto 路徑規劃器

> 與 LINE GO 合作 · 人工智慧期末專題

使用者輸入起點與終點，系統整合捷運、公車、共享單車（TDX 開源資料）與 LINE GO 共享汽車、計程車（合作方資料），回傳一組「時間 / 費用 / 可靠度」三維度互不被支配的跨運具方案。

**範例：台北車站 → 北投**

| 方案 | 路線 | 時間 | 費用 | 可靠度 |
|------|------|------|------|--------|
| 最省 | 步行 → 淡水信義線 → 步行 | 38 分 | $30 | 高 |
| 平衡 | 捷運至石牌 → LINE GO 共享車 | 32 分 | $160 | 中 |
| 最快 | LINE GO Taxi 點對點直達 | 22 分 | $350 | 高 |

---

## 系統架構

```
使用者輸入（自然語言 / 表單）
        ↓
  [ Input Agent ]        ← 本模組負責
  結構化 JSON 輸出
        ↓
  [ Graph Builder ]
  建立跨運具交通圖
        ↓
  [ Layer 0：BOA* ]
  多目標最短路徑 → Pareto 方案集合
        ↓
  [ Layer 1：RL / Bandit ]
  個人化排序 + 可靠度估計
        ↓
  輸出多張方案卡
```

---

## 本模組：Input Agent

使用者描述旅行需求，系統將其結構化為 JSON，供後續建圖模組與 RL 排序層使用。

---

## 專案結構

```
input_agent/
├── start_server.sh   # 啟動 vLLM server
├── schema.py         # Function Calling 定義
├── prompt.py         # System prompt + few-shot 範例
├── agent.py          # LLM 抽取邏輯
├── form.py           # 純 CLI 表單（不需要 vLLM）
├── validator.py      # 輸出格式驗證
└── main.py           # 統一入口
```

---

## 環境設置

```bash
conda create -n ai2026 python=3.11 -y
conda activate ai2026
TMPDIR=~/tmp mkdir -p ~/tmp && TMPDIR=~/tmp pip install -r requirements.txt --no-cache-dir
```

---

## vLLM Server 啟動

**模型：** `Qwen/Qwen3.5-9B`，bfloat16，需要約 18 GB VRAM。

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

server 會持續在背景運行，**manual 和 agent 模式都需要 server 先跑起來**。

---

## 三種使用模式

### Mode 1：`manual` — 自然語言輸入（需要 vLLM）

用一句話描述需求，模型自動抽取結構化資訊。

```bash
cd input_agent && python main.py --mode manual
```

```
=== 手動模式 ===
輸入旅行需求，按 Enter 送出（輸入 quit 離開）

輸入：明天早上九點從台北車站去北投，有點趕
{
  "origin": { "name": "台北車站", ... },
  ...
}
✅ 格式驗證通過
```

---

### Mode 2：`agent` — 批次測試（需要 vLLM）

自動跑 `main.py` 內的預設測試案例，驗證每個輸出格式是否正確。

```bash
# 只看輸出
python main.py --mode agent

# 同時將所有結果存成 JSON 檔
python main.py --mode agent --output results.json
```

```
=== Agent 模式 ===
共 18 個測試案例

[1/18] 現在要從台北車站去北投
{ ... }
✅ 通過

...

結果：18/18 通過
已儲存至 results.json
```

---

### Mode 3：`form` — 逐欄表單（不需要 vLLM）

不需要 AI，透過 CLI 選單逐欄填寫每個欄位。每個有固定選項的欄位都提供編號選擇，最後一個選項永遠是「自行輸入」。

```bash
python main.py --mode form
```

```
=== 表單模式（不需要 AI）===

起點地名：台北車站
終點地名：北投

出發時間
  [1] 現在 / 馬上出發
  [2] 指定時間
  [3] 自行輸入
選擇：2
請輸入時間（格式：YYYY-MM-DD HH:MM）：2026-06-01 09:00

緊急程度
  [1] low — 不趕時間
  [2] medium — 普通
  [3] high — 很趕
  [4] 自行輸入
選擇：3

...

其他偏好或限制（每行一條，直接 Enter 結束）
  [1] 有大行李
  [2]
```

---

## 輸出 JSON 格式

### 範例

```json
{
  "origin": {
    "name": "台北車站",
    "lat": null,
    "lng": null
  },
  "destination": {
    "name": "北投",
    "lat": null,
    "lng": null
  },
  "departure_time": {
    "datetime": "2026-05-29T09:00:00",
    "is_asap": false
  },
  "arrival_time": {
    "datetime": null,
    "is_deadline": false
  },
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
    "raw_input": "明天早上九點我要從台北車站去北投，我有點趕"
  }
}
```

---

## 欄位說明

### `origin` — 起點

| 欄位 | 型別 | 說明 |
|------|------|------|
| `name` | `string` | 使用者輸入的起點地名 |
| `lat` | `float \| null` | 緯度，待 geocoding 決策後填入 |
| `lng` | `float \| null` | 經度，待 geocoding 決策後填入 |

### `destination` — 終點

| 欄位 | 型別 | 說明 |
|------|------|------|
| `name` | `string` | 使用者輸入的終點地名 |
| `lat` | `float \| null` | 緯度，待 geocoding 決策後填入 |
| `lng` | `float \| null` | 經度，待 geocoding 決策後填入 |

### `departure_time` — 出發時間

| 欄位 | 型別 | 說明 |
|------|------|------|
| `datetime` | `string \| null` | ISO 8601 格式，例如 `"2026-05-29T09:00:00"` |
| `is_asap` | `boolean` | 使用者說「現在出發」時為 `true` |

### `arrival_time` — 預期抵達時間

| 欄位 | 型別 | 說明 |
|------|------|------|
| `datetime` | `string \| null` | ISO 8601 格式；未提及則為 `null` |
| `is_deadline` | `boolean` | `true`：硬性限制（超過需過濾）；`false`：偏好（僅供排序參考） |

### `preferences` — 偏好設定

| 欄位 | 型別 | 可選值 | 說明 |
|------|------|--------|------|
| `urgency` | `string` | `"low"` / `"medium"` / `"high"` | 緊急程度，影響 Layer 1 bandit context |
| `priority` | `string` | `"time"` / `"cost"` / `"balanced"` / `"reliable"` | 最在意的維度，影響 Pareto 方案排序 |
| `max_budget_twd` | `integer \| null` | — | 最高可接受費用（新台幣） |
| `max_duration_min` | `integer \| null` | — | 最長可接受行程時間（分鐘） |
| `avoid_modes` | `array` | 見運具代碼 | 明確不想使用的運具 |
| `preferred_modes` | `array` | 見運具代碼 | 明確偏好的運具 |
| `num_passengers` | `integer \| null` | — | 旅行人數（含自己），未提及則為 `null` |
| `other_preferences` | `array of string` | — | 無法歸類的偏好或限制，條列保留原意 |

**運具代碼：**

| 代碼 | 說明 |
|------|------|
| `"mrt"` | 捷運 |
| `"bus"` | 公車 |
| `"bike"` | 共享單車（YouBike） |
| `"shared_car"` | LINE GO 共享汽車 |
| `"taxi"` | LINE GO 計程車 |

### `context` — 情境資訊

| 欄位 | 型別 | 可選值 | 說明 |
|------|------|--------|------|
| `time_period` | `string` | `"morning_rush"` / `"afternoon"` / `"evening_rush"` / `"night"` | 從出發時間自動推算，供 Layer 1 使用 |
| `raw_input` | `string \| null` | — | 使用者原始輸入文字，`form` 模式為 `null` |

**`time_period` 對應時段：**

| 值 | 時間範圍 |
|----|---------|
| `"morning_rush"` | 07:00 – 09:00 |
| `"afternoon"` | 09:00 – 17:00 |
| `"evening_rush"` | 17:00 – 20:00 |
| `"night"` | 20:00 – 07:00 |
