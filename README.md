# AI Ride-Hailing Routing System

## Environment

This project is a lightweight Python routing prototype that converts a user's travel request into structured JSON, calls routing APIs, and recommends route combinations such as transit, taxi, and shared rental car.

Requirements:

- Python 3.10 or newer
- No required third-party Python packages for the current main flow
- Google Routes API key for real geocoding and route planning
- Gemini API key for input parsing and transfer-node selection

Create a `.env` file in this folder:

```env
GOOGLE_MAPS_API_KEY=your_google_maps_api_key
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash
```

Notes:

- `GOOGLE_MAPS_API_KEY` is required for real routing results.
- `GEMINI_API_KEY` is optional for basic local parsing, but recommended for better natural-language understanding and transfer-node selection.
- Keep `.env` private and do not commit real API keys pleeeeeeeeeeeese.

## File Structure

```sh
/
├── README.md
├── DESIGN.md
├── .env
├── input_agent.py
├── routing_agent.py
├── rental_recommender.py
├── rental_parking_lot.csv
└── rental_car_series.csv
```

File overview:

- `README.md`: Setup and usage guide.
- `DESIGN.md`: Original design notes for the multi-agent routing system.
- `.env`: API key configuration. 
- `input_agent.py`: Converts natural-language travel requests into structured request JSON for the routing agent. It uses Gemini when available and can fall back to rule-based parsing.
- `routing_agent.py`: Main routing pipeline. It geocodes locations, calls Google Routes API, builds route combinations, estimates taxi/rental costs, and outputs route plans.
- `rental_recommender.py`: Local shared-car rental station recommender using the CSV data.
- `rental_parking_lot.csv`: Rental/shared-car parking lot and station data.
- `rental_car_series.csv`: Rental/shared-car vehicle and pricing data.

## Usage

### 1. Prepare API keys

Prepare the following keys:

- [**Google Routes API key**](https://developers.google.com/maps/documentation/routes/get-api-key)
- [**Gemini API key**](https://ai.google.dev/gemini-api/docs/api-key)

Put the keys into `.env`:

```env
GOOGLE_MAPS_API_KEY=your_google_maps_api_key
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash
```

### 2. Run input agent

From the folder:

```bash
python -B input_agent.py \
  --text "明天早上九點從台北車站去北投，有點趕，不要搭計程車，兩個人" \
  --output .last_input_agent_request.json
```

If you want to test without Gemini, use local rule-based parsing:

```bash
python -B input_agent.py \
  --mode rule \
  --text "明天早上九點從台北車站去北投，有點趕，不要搭計程車，兩個人" \
  --output .last_input_agent_request.json
```

### 3. Run routing agent

```bash
python -B routing_agent.py \
  --request-file .last_input_agent_request.json \
  --output .last_routing_result.json
```

The routing result JSON includes:

- `status`: `ok` or `failed`
- `warnings`: API or data issues that need attention
- `notes`: informational messages
- `request`: normalized request used by the routing agent
- `route_plans`: readable route plans with segments, costs, and instructions

### 4. Example

```bash
python -B input_agent.py --text "現在從台北車站去士林夜市，兩個人，少走路" --output .last_input_agent_request.json
python -B routing_agent.py --request-file .last_input_agent_request.json --output .last_routing_result.json
```
