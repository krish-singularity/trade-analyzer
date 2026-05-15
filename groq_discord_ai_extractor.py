import json
import os
import time
from flask import Flask, request, jsonify
from openai import OpenAI

# ==========================================
# CONFIG
# ==========================================

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")

PORT = int(os.getenv("AI_SERVER_PORT", os.getenv("PORT", "8787")))

# ==========================================
# CLIENT
# ==========================================

client = OpenAI(
    api_key=GROQ_API_KEY,
    base_url="https://api.groq.com/openai/v1"
)

# ==========================================
# STATE
# ==========================================

seen_messages = set()
positions = {}

# ==========================================
# PROMPT
# ==========================================

SYSTEM_PROMPT = """
Extract structured trading signals.

Return JSON only.

Fields:
instrument
side
action
price
confidence
trade_related

Actions:
ENTRY
ADD
TRIM
OUT
STOPPED
COMMENTARY
"""

# ==========================================
# AI PARSER
# ==========================================

def parse_ai(title):

    start = time.time()

    r = client.chat.completions.create(
        model=MODEL,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": title}
        ]
    )

    latency = round(time.time() - start, 3)

    result = json.loads(r.choices[0].message.content)

    return result, latency


# ==========================================
# TRADE STATE ENGINE
# ==========================================

def update_position(ai):

    instrument = ai.get("instrument")
    side = ai.get("side")
    action = ai.get("action")

    if not instrument:
        return

    key = f"{instrument}_{side}"

    if action == "ENTRY":
        positions[key] = {
            "instrument": instrument,
            "side": side,
            "entry_time": time.time(),
            "status": "OPEN"
        }

    elif action in ["TRIM", "ADD"]:
        if key in positions:
            positions[key]["status"] = "PARTIAL"

    elif action in ["OUT", "STOPPED"]:
        if key in positions:
            positions[key]["status"] = "CLOSED"
            del positions[key]


# ==========================================
# TERMINAL OUTPUT
# ==========================================

def print_trade(title, ai, latency):

    payload = {
        "source": "discord_ai_live",
        "raw_title": title,
        "received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "latency_sec": latency,
        "trade_related": True,
        "confidence": ai.get("confidence"),
        "signal": {
            "instrument": ai.get("instrument"),
            "side": ai.get("side"),
            "action": ai.get("action"),
            "price": ai.get("price")
        },
        "execution_ready": True
    }

    print()
    print("=" * 70)
    print("LIVE TRADE SIGNAL")
    print("=" * 70)
    print("TITLE        :", title)
    print("ACTION       :", ai.get("action"))
    print("INSTRUMENT   :", ai.get("instrument"))
    print("SIDE         :", ai.get("side"))
    print("PRICE        :", ai.get("price"))
    print("CONFIDENCE   :", ai.get("confidence"))
    print("LATENCY      :", latency)
    print("-" * 70)
    print("TRADOVATE READY PAYLOAD")
    print(json.dumps(payload, indent=2))
    print("=" * 70)
    print()


# ==========================================
# SERVER
# ==========================================

app = Flask(__name__)

@app.route("/health")
def health():
    return {"ok": True}


@app.route("/discord-alert", methods=["POST"])
def receive():

    data = request.json

    title = data.get("title")
    msg_id = data.get("message_id")

    if not title:
        return {"status": "ignored"}

    # dedupe
    if msg_id and msg_id in seen_messages:
        return {"status": "duplicate"}

    if msg_id:
        seen_messages.add(msg_id)

    ai, latency = parse_ai(title)

    # ignore non trade messages
    if not ai.get("trade_related"):
        return {"status": "ignored"}

    update_position(ai)

    print_trade(title, ai, latency)

    return {"status": "ok"}


# ==========================================
# START
# ==========================================

if __name__ == "__main__":

    print("Starting Discord AI Trade Server on port", PORT)

    app.run(host="0.0.0.0", port=PORT)
