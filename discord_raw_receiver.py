from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

from flask import Flask, jsonify, request

HOST = os.getenv("DISCORD_RAW_HOST", os.getenv("HOST", "127.0.0.1"))
PORT = int(os.getenv("DISCORD_RAW_PORT", os.getenv("PORT", "8765")))

MAX_SEEN_IDS = 5000

app = Flask(__name__)

_seen_ids: set[str] = set()
_seen_queue: list[str] = []
_lock = threading.Lock()


def log(*args: Any) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "-", *args, flush=True)


def norm(x: Any) -> str:
    if x is None:
        return ""
    return str(x).strip()


def remember_id(msg_id: str) -> None:
    if msg_id in _seen_ids:
        return
    _seen_ids.add(msg_id)
    _seen_queue.append(msg_id)

    while len(_seen_queue) > MAX_SEEN_IDS:
        old = _seen_queue.pop(0)
        _seen_ids.discard(old)


@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS, GET"
    return response


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "service": "discord_raw_receiver"})


@app.route("/discord-raw", methods=["OPTIONS", "POST"])
def discord_raw():
    if request.method == "OPTIONS":
        return ("", 204)

    payload = request.get_json(silent=True) or {}

    message_id = norm(payload.get("message_id"))
    accessories_id = norm(payload.get("accessories_id"))
    dedupe_id = message_id or accessories_id

    if not dedupe_id:
        return jsonify({"ok": False, "error": "missing_message_id"}), 400

    with _lock:
        if dedupe_id in _seen_ids:
            return jsonify({"ok": True, "deduped": True, "message_id": dedupe_id})

        remember_id(dedupe_id)

    log("RAW DISCORD MESSAGE RECEIVED")
    log("message_id      :", message_id)
    log("accessories_id  :", accessories_id)
    log("server_title    :", norm(payload.get("server_title")))
    log("channel_guess   :", norm(payload.get("channel_guess")))
    log("embed_title     :", norm(payload.get("embed_title")))
    log("embed_footer    :", norm(payload.get("embed_footer")))
    log("timestamp_text  :", norm(payload.get("timestamp_text")))
    log("reactions_count :", len(payload.get("reactions") or []))

    # Save each message as a JSON line
    with open("discord_raw_messages.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")

    return jsonify(
        {
            "ok": True,
            "received": True,
            "message_id": dedupe_id,
        }
    )


if __name__ == "__main__":
    log(f"Starting raw receiver on http://{HOST}:{PORT}")
    app.run(host=HOST, port=PORT, debug=False, threaded=True)
