from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from linego.input_agent import get_travel_request, validate
from linego.output_agent import build_output_payload, save_feedback
from linego.routing_agent import RoutingAgent


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT_DIR = BASE_DIR / "outputs" / "latest"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _resolve_output_dir(value: str | None) -> Path:
    if not value:
        return DEFAULT_OUTPUT_DIR
    path = Path(value).expanduser()
    return path if path.is_absolute() else BASE_DIR / path


def _read_request(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        payload = json.load(file)
    if not isinstance(payload, dict):
        raise ValueError("request file must contain a JSON object")
    return payload


def _routing_payload(agent: RoutingAgent, include_polyline: bool) -> dict[str, Any]:
    status = agent.run_pipeline_with_status(include_polyline=include_polyline)
    return {
        "status": status["status"],
        "warnings": status["warnings"],
        "notes": status["notes"],
        "request": agent.request,
        "route_plans": status["route_plans"],
    }


def run_pipeline(args: argparse.Namespace) -> dict[str, Any]:
    output_dir = _resolve_output_dir(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.request_file:
        request = _read_request(Path(args.request_file))
    else:
        text = args.text
        if text == "-":
            text = sys.stdin.read().strip()
        if not text:
            raise ValueError("--text is required when --request-file is not provided")
        request = get_travel_request(mode=args.mode, user_input=text)

    errors = validate(request)
    if errors:
        _write_json(output_dir / "input_request.json", request)
        raise ValueError("Input Agent validation failed: " + "; ".join(errors))

    input_path = output_dir / "input_request.json"
    routing_path = output_dir / "routing_result.json"
    recommendation_path = output_dir / "recommendation.json"
    feedback_path = output_dir / "user_feedback.csv"
    summary_path = output_dir / "pipeline_summary.json"

    _write_json(input_path, request)

    agent = RoutingAgent(request)
    routing_data = _routing_payload(agent, include_polyline=args.include_polyline)
    _write_json(routing_path, routing_data)

    recommendation_count = 0
    if routing_data["status"] == "ok" and routing_data["route_plans"]:
        output_payload, recommendations = build_output_payload(routing_data)
        _write_json(recommendation_path, output_payload)
        recommendation_count = len(output_payload.get("recommendations", {}))
        if not args.no_feedback and recommendations:
            best_combo_id = recommendations["綜合推薦方案"]["combo_id"]
            save_feedback(best_combo_id, 5, output_csv=str(feedback_path))

    summary = {
        "status": "ok" if recommendation_count else routing_data["status"],
        "output_dir": str(output_dir),
        "files": {
            "input_request": str(input_path),
            "routing_result": str(routing_path),
            "recommendation": str(recommendation_path) if recommendation_path.exists() else None,
            "feedback": str(feedback_path) if feedback_path.exists() else None,
            "summary": str(summary_path),
        },
        "routing": {
            "status": routing_data["status"],
            "warning_count": len(routing_data.get("warnings", [])),
            "warnings": routing_data.get("warnings", []),
            "note_count": len(routing_data.get("notes", [])),
            "route_plan_count": len(routing_data.get("route_plans", [])),
        },
        "output": {
            "recommendation_count": recommendation_count,
        },
    }
    _write_json(summary_path, summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the LINEGO Input -> Routing -> Output pipeline.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", "-t", help="自然語言行程需求；使用 '-' 代表從 stdin 讀取")
    source.add_argument("--request-file", help="已結構化的 Input Agent request JSON")
    parser.add_argument(
        "--mode",
        choices=["llm", "gemini", "auto", "rule", "rules", "offline", "form"],
        default="llm",
        help="Input Agent parsing mode when --text is used",
    )
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR.relative_to(BASE_DIR)))
    parser.add_argument("--include-polyline", action="store_true")
    parser.add_argument("--no-feedback", action="store_true", help="不要寫入 user_feedback.csv")
    args = parser.parse_args(argv)

    try:
        summary = run_pipeline(args)
    except Exception as exc:
        print(f"Pipeline failed: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
