from __future__ import annotations

import argparse
import json
import mimetypes
import socket
import sys
from argparse import Namespace
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from run_pipeline import run_pipeline


BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
UI_RUNS_DIR = BASE_DIR / "outputs" / "ui_runs"


def _pipeline_args(text: str, mode: str, output_dir: Path) -> Namespace:
    return Namespace(
        text=text,
        request_file=None,
        mode=mode,
        output_dir=str(output_dir),
        include_polyline=True,
        no_feedback=True,
    )


def _json_response(handler: SimpleHTTPRequestHandler, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as file:
        payload = json.load(file)
    return payload if isinstance(payload, dict) else None


def _run_id() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def _sanitize_warnings(warnings: Any) -> list[str]:
    if not isinstance(warnings, list):
        return []

    cleaned: list[str] = []
    for warning in warnings:
        text = str(warning)
        if "429" in text or "Quota exceeded" in text or "RESOURCE_EXHAUSTED" in text:
            message = "Google Routes daily quota is exhausted. Estimated fallback routes are shown."
        elif "transit fare" in text or "大眾運輸費用" in text:
            message = "部分大眾運輸費用未由路線服務提供，已用現有資料估算。"
        elif "Google Routes API" in text:
            message = "部分路線資料暫時無法完整取得，已保留可用方案供比較。"
        else:
            message = text.splitlines()[0][:120]
        if message not in cleaned:
            cleaned.append(message)
    return cleaned


def _public_response(
    summary: dict[str, Any],
    input_request: dict[str, Any] | None,
    routing_result: dict[str, Any] | None,
    recommendation: dict[str, Any] | None,
) -> dict[str, Any]:
    routing = summary.get("routing") or {}
    output = summary.get("output") or {}
    public_routing = routing_result or {}
    public_recommendation = recommendation or {}
    response = {
        "status": summary.get("status"),
        "trip": {
            "origin": (public_routing.get("request") or input_request or {}).get("origin"),
            "destination": (public_routing.get("request") or input_request or {}).get("destination"),
            "departure_time": (input_request or {}).get("departure_time"),
            "preferences": (input_request or {}).get("preferences"),
        },
        "summary": {
            "routePlanCount": routing.get("route_plan_count", 0),
            "recommendationCount": output.get("recommendation_count", 0),
            "warnings": _sanitize_warnings(routing.get("warnings", [])),
        },
        "routePlans": public_routing.get("route_plans", []),
        "recommendations": public_recommendation.get("recommendations", {}),
    }
    if response["status"] != "ok":
        response["error"] = "目前沒有找到可用路線，請稍後重試或改用較明確的起訖點。"
    return response


class LinegoUIHandler(SimpleHTTPRequestHandler):
    server_version = "LINEGOUI/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write("[ui] " + format % args + "\n")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            _json_response(self, 200, {"status": "ok"})
            return
        self._serve_static(parsed.path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/pipeline":
            _json_response(self, 404, {"status": "error", "error": "unknown endpoint"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            payload = json.loads(raw) if raw else {}
            if not isinstance(payload, dict):
                raise ValueError("request body must be a JSON object")

            text = str(payload.get("text") or "").strip()
            if not text:
                raise ValueError("text is required")

            mode = str(payload.get("mode") or "auto")
            if mode not in {"llm", "gemini", "auto", "rule", "rules", "offline"}:
                raise ValueError(f"unsupported mode: {mode}")

            output_dir = UI_RUNS_DIR / _run_id()
            summary = run_pipeline(_pipeline_args(text, mode, output_dir))

            if summary.get("status") != "ok" and mode in {"llm", "gemini", "auto"}:
                fallback_dir = UI_RUNS_DIR / f"{_run_id()}_rule_fallback"
                try:
                    fallback_summary = run_pipeline(_pipeline_args(text, "rule", fallback_dir))
                except Exception:
                    fallback_summary = None
                if fallback_summary and fallback_summary.get("status") == "ok":
                    output_dir = fallback_dir
                    summary = fallback_summary

            response = _public_response(
                summary,
                _read_json(output_dir / "input_request.json"),
                _read_json(output_dir / "routing_result.json"),
                _read_json(output_dir / "recommendation.json"),
            )
            _json_response(self, 200 if summary.get("status") == "ok" else 500, response)
        except Exception as exc:
            _json_response(self, 500, {"status": "error", "error": str(exc)})

    def _serve_static(self, path: str) -> None:
        if path in {"", "/"}:
            path = "/index.html"
        relative = path.lstrip("/")
        candidate = (WEB_DIR / relative).resolve()
        web_root = WEB_DIR.resolve()
        if not str(candidate).startswith(str(web_root)) or not candidate.exists() or candidate.is_dir():
            self.send_error(404, "File not found")
            return

        content_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        body = candidate.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def _available_port(host: str, requested_port: int, max_tries: int = 20) -> int:
    for port in range(requested_port, requested_port + max_tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
            except OSError:
                continue
            return port
    raise OSError(f"no available port from {requested_port} to {requested_port + max_tries - 1}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the LINEGO web UI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    port = _available_port(args.host, args.port)
    if port != args.port:
        print(f"Port {args.port} is busy; using {port}.", flush=True)

    server = ThreadingHTTPServer((args.host, port), LinegoUIHandler)
    bound_host, bound_port = server.server_address[:2]
    display_host = "127.0.0.1" if args.host in {"", "0.0.0.0"} else bound_host
    print(
        f"LINEGO UI running at http://{display_host}:{bound_port} "
        f"(bound to {bound_host}:{bound_port})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping LINEGO UI.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
