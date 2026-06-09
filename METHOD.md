# Method

This document records the current architecture and algorithmic behavior of the LINEGO pipeline.

## Architecture

```text
User text
  -> Input Agent
  -> Routing Agent
  -> Rental Recommender
  -> Output Agent
  -> CLI JSON / Web UI
```

## Package Boundaries

- `linego.input_agent`: request parsing and validation
- `linego.routing_agent`: route candidate generation and external route API integration
- `linego.rental_recommender`: rental lot, car, and pricing logic
- `linego.output_agent`: filtering, scoring, and recommendation selection
- `run_pipeline.py`: orchestration entry point
- `ui_server.py`: local HTTP API and static frontend server

The algorithm modules live under `linego/` so the project root stays focused on entry points, data, docs, and UI assets.

## Path Policy

Code does not depend on machine-specific absolute paths. Runtime paths are resolved from:

- `Path(__file__).resolve().parent` for package or server-local files
- the project root derived from the package directory
- caller-provided absolute output paths

`.env` and `datasets/` are resolved from the project root. `outputs/` is generated at runtime and ignored by Git.

## Input Agent

`linego.input_agent` turns natural language or form-like input into a normalized request with:

- `origin` and `destination`
- departure or arrival time
- passenger count
- priority and urgency
- `avoid_modes`
- `preferred_modes`
- free-form `other_preferences`

Gemini is used when configured. If Gemini is unavailable, the rule parser still handles common Chinese travel requests, including full walking requests, budget intent, urgency, and transport preferences.

## Routing Agent

`linego.routing_agent` generates candidate routes across:

- public transit routes from Google Routes API
- direct taxi routes
- walking routes
- LINE GO rental-car routes
- mixed routes that splice taxi, rental car, walking, and transit when route geometry is available

The agent preserves detailed segment and step data when Google returns it, allowing the UI to render route geometry by segment and show selected-route details.

## Rental-Car Method

`linego.rental_recommender` reads project-root datasets:

- `datasets/rental_parking_lot.csv`
- `datasets/rental_car_series.csv`

Rental lot selection:

- filters disabled lots, missing coordinates, and lots without available spaces
- scores pickup and return lots by distance, space availability, return restrictions, and heat
- increases distance sensitivity when the request says the user wants less walking

Car selection:

- filters enabled cars with enough seats for the requested passenger count
- ranks by requested car type, passenger need, rental level, and price preference
- exposes candidate cars so the UI can let users switch car type in route details

Rental pricing:

```text
timeCost = max(startingPrice, selectedPrice(dayType) * rentalHours)
```

`selectedPrice(dayType)` is:

- festival: `festivalPrice ?? holidayPrice`
- holiday: `holidayPrice`
- otherwise: `weekdayPrice`

Passenger groups are priced by vehicle count. For example, 6-10 passengers require two vehicles, 11-15 require three vehicles, and so on.

## Output Agent Scoring

`linego.output_agent` first applies hard filters from `avoid_modes`. If every candidate would be removed, it falls back to the unfiltered list so the system can still present available routes.

Each valid route receives:

```text
utility_score =
  time_weight * time_score
+ cost_weight * cost_score
+ walk_weight * walk_score
+ transfer_weight * transfer_score
+ risk_weight * risk_score
+ preferred_weight * preferred_score

normalized_weight_i =
  base_weight_i * intent_multiplier_i / sum(base_weight * intent_multiplier)
```

Base weights:

- time: `0.30`
- cost: `0.25`
- walking: `0.15`
- transfer: `0.10`
- risk: `0.10`
- preferred mode: `0.10`

Intent multipliers adjust base weights. Examples:

- `最快`, `越快越好`: strongly increase time weight
- `便宜`, `省錢`: strongly increase cost weight
- `不在乎價格`: reduce cost weight and let time dominate more
- `少走路`: strongly increase walking weight
- `少轉乘`: increase transfer weight
- `全程走路`: hard-filter non-walking modes and increase walking/preferred-mode relevance
- `又慢又貴`: increase time and cost weights, lower secondary weights, and flip time/cost score direction

Score direction is not implemented by multiplying weights by negative numbers. Weights remain non-negative and normalized. Instead, the component score direction changes:

```text
normal time: time_score = (max_duration - duration) / range
slow intent: time_score = (duration - min_duration) / range

normal cost: cost_score = (max_cost - cost) / range
expensive intent: cost_score = (cost - min_cost) / range
```

The highest `utility_score` is the `Best match` recommendation. `Fastest` and `Lowest cost` remain separate absolute recommendations.
