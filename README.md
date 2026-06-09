# LINEGO Multi-Modal Routing

LINEGO Multi-Modal Routing is a Python project with a static web UI. It parses natural-language travel requests, generates route candidates, and ranks them into user-facing recommendation cards. It supports public transit, taxi, walking, and LINE GO rental-car style routes.

> See [METHOD.md](METHOD.md) for route generation, rental-car pricing, path policy, and scoring details.

## Project Structure

```text
./
├── linego/
│   ├── input_agent.py          # Natural-language request parser
│   ├── routing_agent.py        # Candidate route generation
│   ├── rental_recommender.py   # Rental station, car, and pricing logic
│   └── output_agent.py         # Scoring, ranking, and recommendations
├── datasets/
│   ├── rental_car_series.csv
│   └── rental_parking_lot.csv
├── web/                        # Static frontend assets
├── README.md
├── METHOD.md                   # Architecture and method notes
├── run_pipeline.py             # CLI pipeline entry point
├── ui_server.py                # Local UI/API server
└── requirements.txt
```

## Preliminary

- Use Python 3.10 or newer.
- Prepare a Google Maps API key. A Gemini API key is optional.

## Usage

1. Install dependencies from the project root:

```bash
python -m pip install -r requirements.txt
```

2. Create `.env` in the project root before running real route planning:

```env
GOOGLE_MAPS_API_KEY=your_google_maps_api_key
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash
```

3. Start the local UI server:

```bash
python -B -u ui_server.py --host 127.0.0.1 --port 8767
```

4. Open `http://127.0.0.1:8767` in your browser.
