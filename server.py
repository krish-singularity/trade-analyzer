import json
import os
import re
import time
import uuid
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from openai import OpenAI


# ==========================================
# CONFIG
# ==========================================

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")
PORT = int(os.getenv("AI_SERVER_PORT", os.getenv("PORT", "8787")))

BASE_DIR = Path(__file__).resolve().parent

KNOWN_TRADERS = {
    "shark trades": "shark-trades",
    "kc trades": "kc-trades",
    "demspxslayer": "demspxslayer",
    "trader 4": "trader-4",
    "trader 5": "trader-5",
    "trader 6": "trader-6",
}

# ------------------------------------------
# TRADOVATE CONFIG
# ------------------------------------------
# START IN DEMO. DO NOT TURN LIVE ON FIRST.
TRADOVATE_ENABLED = os.getenv("TRADOVATE_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
TRADOVATE_AUTO_EXECUTE = os.getenv("TRADOVATE_AUTO_EXECUTE", "false").lower() in {"1", "true", "yes", "on"}
TRADOVATE_ONLY_FOR_TRADER = os.getenv("TRADOVATE_ONLY_FOR_TRADER", "shark-trades")
TRADOVATE_MIN_CONFIDENCE = float(os.getenv("TRADOVATE_MIN_CONFIDENCE", "0.90"))

TRADOVATE_MODE = os.getenv("TRADOVATE_MODE", "demo")
TRADOVATE_APP_ID = os.getenv("TRADOVATE_APP_ID", "discord-shark-bot")
TRADOVATE_APP_VERSION = os.getenv("TRADOVATE_APP_VERSION", "1.0.0")
TRADOVATE_DEVICE_ID = os.getenv("TRADOVATE_DEVICE_ID") or str(uuid.uuid4())

TRADOVATE_NAME = os.getenv("TRADOVATE_NAME", "")
TRADOVATE_PASSWORD = os.getenv("TRADOVATE_PASSWORD", "")
TRADOVATE_CID = os.getenv("TRADOVATE_CID", "")
TRADOVATE_SEC = os.getenv("TRADOVATE_SEC", "")

# Optional: if set, account/list will pick this exact account name.
# Example: DEMO123456 or LIVE123456 depending on environment
TRADOVATE_ACCOUNT_NAME = os.getenv("TRADOVATE_ACCOUNT_NAME", "")

# Shark -> Tradovate mapping.
# Update the active contract symbol every quarter.
# Example values only. Replace with the active contract you actually want to trade.
TRADOVATE_SYMBOL_MAP = {
    "NQ": os.getenv("TRADOVATE_NQ_SYMBOL", "MNQM6"),
    "MNQ": os.getenv("TRADOVATE_MNQ_SYMBOL", "MNQM6"),
    "ES": os.getenv("TRADOVATE_ES_SYMBOL", "MESM6"),
    "MES": os.getenv("TRADOVATE_MES_SYMBOL", "MESM6"),
}

TRADOVATE_ORDER_QTY = int(os.getenv("TRADOVATE_ORDER_QTY", "1"))
TRADOVATE_SEND_ON_ENTRY = os.getenv("TRADOVATE_SEND_ON_ENTRY", "true").lower() in {"1", "true", "yes", "on"}
TRADOVATE_SEND_ON_EXIT = os.getenv("TRADOVATE_SEND_ON_EXIT", "true").lower() in {"1", "true", "yes", "on"}
TRADOVATE_IGNORE_TRIMS = os.getenv("TRADOVATE_IGNORE_TRIMS", "true").lower() in {"1", "true", "yes", "on"}
TRADOVATE_REJECT_ADD_SIGNALS = os.getenv("TRADOVATE_REJECT_ADD_SIGNALS", "true").lower() in {"1", "true", "yes", "on"}

TRADOVATE_TIMEOUT_SEC = int(os.getenv("TRADOVATE_TIMEOUT_SEC", "20"))

DEFAULT_DASHBOARD_STATE = {
    "shark-trades": {
        "name": "Shark Trades",
        "status": "NONE",
        "instrument": "--",
        "side": "--",
        "last_update": None,
        "note": "Waiting for signal",
        "raw_title": "",
        "confidence": None,
    },
    "kc-trades": {
        "name": "KC Trades",
        "status": "NONE",
        "instrument": "--",
        "side": "--",
        "last_update": None,
        "note": "Waiting for signal",
        "raw_title": "",
        "confidence": None,
    },
    "demspxslayer": {
        "name": "demspxslayer",
        "status": "NONE",
        "instrument": "--",
        "side": "--",
        "last_update": None,
        "note": "Waiting for signal",
        "raw_title": "",
        "confidence": None,
    },
    "trader-4": {
        "name": "Trader 4",
        "status": "NONE",
        "instrument": "--",
        "side": "--",
        "last_update": None,
        "note": "Waiting for signal",
        "raw_title": "",
        "confidence": None,
    },
    "trader-5": {
        "name": "Trader 5",
        "status": "NONE",
        "instrument": "--",
        "side": "--",
        "last_update": None,
        "note": "Waiting for signal",
        "raw_title": "",
        "confidence": None,
    },
    "trader-6": {
        "name": "Trader 6",
        "status": "NONE",
        "instrument": "--",
        "side": "--",
        "last_update": None,
        "note": "Waiting for signal",
        "raw_title": "",
        "confidence": None,
    },
}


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
dashboard_state = json.loads(json.dumps(DEFAULT_DASHBOARD_STATE))

tradovate_state = {
    "token": None,
    "token_acquired_at": 0.0,
    "account_id": None,
    "account_spec": None,
    "last_login_ok": False,
    "last_error": None,
}

# local execution memory so exits know which side to flatten
execution_positions = {}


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

Rules:

trade_related = true only if message is an actual trade update

Examples:

"LONG NQ @ 20123"
-> ENTRY LONG NQ

"SHORT ES @ 5342"
-> ENTRY SHORT ES

"added ES"
-> ADD ES

"trimmed NQ"
-> TRIM NQ

"OUT NQ"
-> OUT NQ

"OUT OF NQ"
-> OUT NQ

"stopped NQ"
-> STOPPED NQ

"closed ES"
-> OUT ES

Market commentary or non-trade text
-> trade_related = false
"""


# ==========================================
# HELPERS
# ==========================================

def utc_now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_upper(value):
    if value is None:
        return None
    return str(value).strip().upper()


def safe_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except Exception:
        return None


def safe_confidence(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default


def detect_trader_key(data):
    candidates = [
        data.get("trader"),
        data.get("source_name"),
        data.get("channel_name"),
        data.get("server_name"),
        data.get("username"),
        data.get("author"),
    ]

    for candidate in candidates:
        if not candidate:
            continue
        lookup = str(candidate).strip().lower()
        if lookup in KNOWN_TRADERS:
            return KNOWN_TRADERS[lookup]

    return None


def ensure_ai_shape(ai):
    return {
        "instrument": normalize_upper(ai.get("instrument")),
        "side": normalize_upper(ai.get("side")),
        "action": normalize_upper(ai.get("action")),
        "price": safe_float(ai.get("price")),
        "confidence": safe_confidence(ai.get("confidence")),
        "trade_related": bool(ai.get("trade_related")),
    }


def extract_instrument_from_text(title):
    t = (title or "").upper()

    for instrument in ["MNQ", "NQ", "MES", "ES", "SPY", "QQQ", "SPX"]:
        if re.search(rf"\b{re.escape(instrument)}\b", t):
            return instrument

    return None


def extract_price_from_text(title):
    if not title:
        return None

    m = re.search(r'@\s*([0-9]+(?:\.[0-9]+)?)', title)
    if m:
        try:
            return float(m.group(1))
        except Exception:
            return None

    return None


def shark_rule_based_parse(title):
    """
    Use this only for Shark Trades before AI.
    Strong deterministic parser for common alert formats.
    """

    t = (title or "").upper().strip()
    instrument = extract_instrument_from_text(t)
    price = extract_price_from_text(t)

    if not instrument:
        return None

    exit_patterns = [
        "OUT OF",
        "OUT ",
        " OUT",
        "CLOSED",
        "CLOSE",
        "STOPPED OUT",
        "STOPPED",
        "STOP OUT",
    ]

    for phrase in exit_patterns:
        if phrase in t:
            action = "STOPPED" if "STOP" in phrase else "OUT"
            return ensure_ai_shape({
                "instrument": instrument,
                "side": None,
                "action": action,
                "price": price,
                "confidence": 0.99,
                "trade_related": True,
            })

    trim_patterns = [
        "TRIMMED",
        "TRIM",
        "TRIMMING",
        "TOOK HALF",
        "TOOK SOME",
        "SCALE OUT",
        "SCALED",
        "PARTIAL",
    ]

    for phrase in trim_patterns:
        if phrase in t:
            return ensure_ai_shape({
                "instrument": instrument,
                "side": None,
                "action": "TRIM",
                "price": price,
                "confidence": 0.98,
                "trade_related": True,
            })

    add_patterns = [
        "ADDED",
        "ADDING",
        "ADD MORE",
        "ADD",
    ]

    for phrase in add_patterns:
        if phrase in t:
            return ensure_ai_shape({
                "instrument": instrument,
                "side": None,
                "action": "ADD",
                "price": price,
                "confidence": 0.98,
                "trade_related": True,
            })

    if "LONG" in t:
        return ensure_ai_shape({
            "instrument": instrument,
            "side": "LONG",
            "action": "ENTRY",
            "price": price,
            "confidence": 0.98,
            "trade_related": True,
        })

    if "SHORT" in t:
        return ensure_ai_shape({
            "instrument": instrument,
            "side": "SHORT",
            "action": "ENTRY",
            "price": price,
            "confidence": 0.98,
            "trade_related": True,
        })

    if "CALLS" in t or "CALL" in t:
        return ensure_ai_shape({
            "instrument": instrument,
            "side": "CALL",
            "action": "ENTRY",
            "price": price,
            "confidence": 0.97,
            "trade_related": True,
        })

    if "PUTS" in t or "PUT" in t:
        return ensure_ai_shape({
            "instrument": instrument,
            "side": "PUT",
            "action": "ENTRY",
            "price": price,
            "confidence": 0.97,
            "trade_related": True,
        })

    return None


def parse_with_ai(title):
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
    result = ensure_ai_shape(result)

    return result, latency, "ai"


def parse_signal(title, trader_key=None):
    if trader_key == "shark-trades":
        rule_result = shark_rule_based_parse(title)
        if rule_result:
            return rule_result, 0.0, "rule"

    ai_result, latency, mode = parse_with_ai(title)
    return ai_result, latency, mode


def get_dashboard_status(ai):
    side = ai.get("side")
    action = ai.get("action")

    if action in ["OUT", "STOPPED"]:
        return "NONE"

    if side in ["LONG", "CALL"]:
        return "LONG"

    if side in ["SHORT", "PUT"]:
        return "SHORT"

    return "NONE"


def update_dashboard_card(trader_key, title, ai):
    if not trader_key or trader_key not in dashboard_state:
        return

    status = get_dashboard_status(ai)
    instrument = ai.get("instrument") or "--"
    side = ai.get("side") or "--"
    action = ai.get("action") or "--"
    confidence = ai.get("confidence")

    card = dashboard_state[trader_key]
    card["last_update"] = utc_now_iso()
    card["raw_title"] = title
    card["confidence"] = confidence

    if status == "NONE":
        card["status"] = "NONE"
        card["instrument"] = "--"
        card["side"] = "--"
        card["note"] = f"Closed via {action}"
    else:
        card["status"] = status
        card["instrument"] = instrument
        card["side"] = side
        card["note"] = f"Active trade ({action})"


def reset_dashboard():
    global dashboard_state
    dashboard_state = json.loads(json.dumps(DEFAULT_DASHBOARD_STATE))


def base_tradovate_url():
    if TRADOVATE_MODE.lower() == "live":
        return "https://live.tradovateapi.com/v1"
    return "https://demo.tradovateapi.com/v1"


# ==========================================
# TRADE STATE ENGINE
# ==========================================

def find_open_position_key_for_trader_and_instrument(trader_key, instrument):
    if not trader_key or not instrument:
        return None

    prefix = f"{trader_key}_{instrument}_"
    for key in list(positions.keys()):
        if key.startswith(prefix):
            return key
    return None


def update_position(ai, trader_key=None):
    instrument = ai.get("instrument")
    side = ai.get("side")
    action = ai.get("action")

    if not instrument:
        return

    if action in ["OUT", "STOPPED", "TRIM", "ADD"] and not side:
        existing_key = find_open_position_key_for_trader_and_instrument(trader_key, instrument)

        if not existing_key:
            return

        if action == "ADD":
            positions[existing_key]["status"] = "OPEN"
            positions[existing_key]["last_action"] = "ADD"
            return

        if action == "TRIM":
            positions[existing_key]["status"] = "PARTIAL"
            positions[existing_key]["last_action"] = "TRIM"
            return

        if action in ["OUT", "STOPPED"]:
            positions[existing_key]["status"] = "CLOSED"
            del positions[existing_key]
            return

    if not side:
        return

    if trader_key:
        key = f"{trader_key}_{instrument}_{side}"
    else:
        key = f"{instrument}_{side}"

    if action == "ENTRY":
        positions[key] = {
            "instrument": instrument,
            "side": side,
            "entry_time": time.time(),
            "status": "OPEN",
            "trader_key": trader_key,
            "last_action": "ENTRY",
        }

    elif action in ["TRIM", "ADD"]:
        if key in positions:
            positions[key]["status"] = "PARTIAL" if action == "TRIM" else "OPEN"
            positions[key]["last_action"] = action

    elif action in ["OUT", "STOPPED"]:
        if key in positions:
            positions[key]["status"] = "CLOSED"
            del positions[key]


# ==========================================
# TERMINAL OUTPUT
# ==========================================

def print_trade(title, ai, latency, trader_key=None, parser_mode="ai"):
    payload = {
        "source": "discord_ai_live",
        "trader_key": trader_key,
        "parser_mode": parser_mode,
        "raw_title": title,
        "received_at": utc_now_iso(),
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
    print("TRADER       :", trader_key)
    print("PARSER       :", parser_mode)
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


def print_execution_result(result):
    print()
    print("=" * 70)
    print("TRADOVATE EXECUTION")
    print("=" * 70)
    print(json.dumps(result, indent=2))
    print("=" * 70)
    print()


# ==========================================
# TRADOVATE HTTP
# ==========================================

def http_json(method, url, headers=None, body=None, timeout=20):
    headers = headers or {}
    data = None

    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else {}
            except Exception:
                payload = {"raw": raw}
            return resp.status, payload
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {"raw": raw}
        return e.code, payload
    except Exception as e:
        return 0, {"error": str(e)}


def tradovate_auth_headers():
    token = tradovate_get_token()
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def tradovate_get_token(force_refresh=False):
    now = time.time()

    if (
        not force_refresh
        and tradovate_state["token"]
        and (now - tradovate_state["token_acquired_at"] < 15 * 60)
    ):
        return tradovate_state["token"]

    payload = {
        "name": TRADOVATE_NAME,
        "password": TRADOVATE_PASSWORD,
        "appId": TRADOVATE_APP_ID,
        "appVersion": TRADOVATE_APP_VERSION,
        "deviceId": TRADOVATE_DEVICE_ID,
        "cid": TRADOVATE_CID,
        "sec": TRADOVATE_SEC,
    }

    url = f"{base_tradovate_url()}/auth/accessTokenRequest"
    status, data = http_json("POST", url, body=payload, timeout=TRADOVATE_TIMEOUT_SEC)

    if status != 200:
        tradovate_state["last_login_ok"] = False
        tradovate_state["last_error"] = {
            "stage": "token",
            "status": status,
            "response": data
        }
        raise RuntimeError(f"Tradovate token failed: {status} {data}")

    token = data.get("accessToken")
    if not token:
        tradovate_state["last_login_ok"] = False
        tradovate_state["last_error"] = {
            "stage": "token_missing",
            "status": status,
            "response": data
        }
        raise RuntimeError(f"Tradovate token missing in response: {data}")

    tradovate_state["token"] = token
    tradovate_state["token_acquired_at"] = now
    tradovate_state["last_login_ok"] = True
    tradovate_state["last_error"] = None
    return token


def tradovate_get_account(force_refresh=False):
    if (
        not force_refresh
        and tradovate_state["account_id"]
        and tradovate_state["account_spec"]
    ):
        return {
            "accountId": tradovate_state["account_id"],
            "accountSpec": tradovate_state["account_spec"]
        }

    url = f"{base_tradovate_url()}/account/list"
    status, data = http_json(
        "GET",
        url,
        headers=tradovate_auth_headers(),
        timeout=TRADOVATE_TIMEOUT_SEC
    )

    if status == 401:
        tradovate_get_token(force_refresh=True)
        status, data = http_json(
            "GET",
            url,
            headers=tradovate_auth_headers(),
            timeout=TRADOVATE_TIMEOUT_SEC
        )

    if status != 200:
        tradovate_state["last_error"] = {
            "stage": "account_list",
            "status": status,
            "response": data
        }
        raise RuntimeError(f"Tradovate account/list failed: {status} {data}")

    accounts = data if isinstance(data, list) else []
    if not accounts:
        raise RuntimeError("Tradovate account/list returned no accounts")

    chosen = None
    if TRADOVATE_ACCOUNT_NAME:
        for acct in accounts:
            if str(acct.get("name", "")).strip() == TRADOVATE_ACCOUNT_NAME.strip():
                chosen = acct
                break

    if chosen is None:
        chosen = accounts[0]

    tradovate_state["account_id"] = chosen.get("id")
    tradovate_state["account_spec"] = chosen.get("name")

    return {
        "accountId": tradovate_state["account_id"],
        "accountSpec": tradovate_state["account_spec"]
    }


def tradovate_preview_from_signal(ai, trader_key=None):
    instrument = ai.get("instrument")
    side = ai.get("side")
    action = ai.get("action")

    mapped_symbol = TRADOVATE_SYMBOL_MAP.get(instrument)

    preview = {
        "allowed": False,
        "reason": None,
        "trader_key": trader_key,
        "signal": ai,
        "tradovate_symbol": mapped_symbol,
        "order_payload": None,
    }

    if not TRADOVATE_ENABLED:
        preview["reason"] = "tradovate_disabled"
        return preview

    if trader_key != TRADOVATE_ONLY_FOR_TRADER:
        preview["reason"] = "trader_not_enabled_for_execution"
        return preview

    if ai.get("confidence", 0) < TRADOVATE_MIN_CONFIDENCE:
        preview["reason"] = "confidence_too_low"
        return preview

    if not instrument:
        preview["reason"] = "no_instrument"
        return preview

    if not mapped_symbol:
        preview["reason"] = "instrument_not_mapped"
        return preview

    if action == "ADD" and TRADOVATE_REJECT_ADD_SIGNALS:
        preview["reason"] = "add_signals_rejected"
        return preview

    if action == "TRIM" and TRADOVATE_IGNORE_TRIMS:
        preview["reason"] = "trim_signals_ignored"
        return preview

    account = tradovate_get_account()

    # ENTRY
    if action == "ENTRY":
        if not side:
            preview["reason"] = "entry_missing_side"
            return preview

        if side in ["LONG", "CALL"]:
            order_action = "Buy"
            exec_side = "LONG"
        elif side in ["SHORT", "PUT"]:
            order_action = "Sell"
            exec_side = "SHORT"
        else:
            preview["reason"] = "unsupported_entry_side"
            return preview

        payload = {
            "accountSpec": account["accountSpec"],
            "accountId": account["accountId"],
            "action": order_action,
            "symbol": mapped_symbol,
            "orderQty": TRADOVATE_ORDER_QTY,
            "orderType": "Market",
            "isAutomated": True,
        }

        preview["allowed"] = True
        preview["reason"] = "ok"
        preview["execution_kind"] = "entry"
        preview["exec_side"] = exec_side
        preview["order_payload"] = payload
        return preview

    # EXIT / STOPPED
    if action in ["OUT", "STOPPED"]:
        state = execution_positions.get(mapped_symbol)
        if not state:
            preview["reason"] = "no_local_execution_position_to_close"
            return preview

        if state.get("side") == "LONG":
            order_action = "Sell"
        elif state.get("side") == "SHORT":
            order_action = "Buy"
        else:
            preview["reason"] = "unknown_local_side"
            return preview

        payload = {
            "accountSpec": account["accountSpec"],
            "accountId": account["accountId"],
            "action": order_action,
            "symbol": mapped_symbol,
            "orderQty": int(state.get("qty", TRADOVATE_ORDER_QTY)),
            "orderType": "Market",
            "isAutomated": True,
        }

        preview["allowed"] = True
        preview["reason"] = "ok"
        preview["execution_kind"] = "exit"
        preview["exec_side"] = state.get("side")
        preview["order_payload"] = payload
        return preview

    preview["reason"] = "action_not_executed"
    return preview


def tradovate_place_order(payload):
    url = f"{base_tradovate_url()}/order/placeorder"

    status, data = http_json(
        "POST",
        url,
        headers=tradovate_auth_headers(),
        body=payload,
        timeout=TRADOVATE_TIMEOUT_SEC
    )

    if status == 401:
        tradovate_get_token(force_refresh=True)
        status, data = http_json(
            "POST",
            url,
            headers=tradovate_auth_headers(),
            body=payload,
            timeout=TRADOVATE_TIMEOUT_SEC
        )

    return status, data


def tradovate_execute_from_signal(ai, trader_key=None):
    preview = tradovate_preview_from_signal(ai, trader_key=trader_key)

    result = {
        "ok": False,
        "preview": preview,
        "placed": False,
        "response_status": None,
        "response_body": None,
    }

    if not preview.get("allowed"):
        return result

    if not TRADOVATE_AUTO_EXECUTE:
        result["ok"] = True
        result["placed"] = False
        result["response_body"] = {"message": "preview_only_auto_execute_false"}
        return result

    payload = preview["order_payload"]
    status, data = tradovate_place_order(payload)

    result["response_status"] = status
    result["response_body"] = data

    if status == 200:
        result["ok"] = True
        result["placed"] = True

        symbol = payload["symbol"]
        qty = payload["orderQty"]

        if preview["execution_kind"] == "entry":
            execution_positions[symbol] = {
                "side": preview["exec_side"],
                "qty": qty,
                "opened_at": utc_now_iso(),
            }
        elif preview["execution_kind"] == "exit":
            execution_positions.pop(symbol, None)

    return result


# ==========================================
# SERVER
# ==========================================

app = Flask(__name__, static_folder=str(BASE_DIR))
CORS(app)


@app.route("/")
def dashboard_home():
    return send_from_directory(BASE_DIR, "dashboard.html")


@app.route("/health")
def health():
    return {
        "ok": True,
        "model": MODEL,
        "open_positions": len(positions),
        "tradovate_enabled": TRADOVATE_ENABLED,
        "tradovate_mode": TRADOVATE_MODE,
        "tradovate_auto_execute": TRADOVATE_AUTO_EXECUTE,
    }


@app.route("/dashboard-data", methods=["GET"])
def get_dashboard_data():
    return jsonify({
        "ok": True,
        "updated_at": utc_now_iso(),
        "cards": dashboard_state
    })


@app.route("/reset-dashboard", methods=["POST"])
def reset_dashboard_route():
    reset_dashboard()
    positions.clear()
    seen_messages.clear()
    execution_positions.clear()
    return {"status": "ok", "message": "dashboard reset"}


@app.route("/tradovate/status", methods=["GET"])
def tradovate_status():
    masked_name = TRADOVATE_NAME[:3] + "***" if TRADOVATE_NAME else None
    return {
        "ok": True,
        "enabled": TRADOVATE_ENABLED,
        "mode": TRADOVATE_MODE,
        "auto_execute": TRADOVATE_AUTO_EXECUTE,
        "app_id": TRADOVATE_APP_ID,
        "device_id": TRADOVATE_DEVICE_ID,
        "configured_user": masked_name,
        "account_id": tradovate_state["account_id"],
        "account_spec": tradovate_state["account_spec"],
        "last_login_ok": tradovate_state["last_login_ok"],
        "last_error": tradovate_state["last_error"],
        "local_execution_positions": execution_positions,
        "symbol_map": TRADOVATE_SYMBOL_MAP,
    }


@app.route("/tradovate/test-login", methods=["POST", "GET"])
def tradovate_test_login():
    try:
        token = tradovate_get_token(force_refresh=True)
        account = tradovate_get_account(force_refresh=True)
        return {
            "ok": True,
            "token_prefix": token[:20] + "...",
            "account": account,
            "mode": TRADOVATE_MODE,
        }
    except Exception as e:
        return {
            "ok": False,
            "error": str(e),
            "last_error": tradovate_state["last_error"],
        }, 500


@app.route("/tradovate/preview", methods=["POST"])
def tradovate_preview():
    data = request.json or {}
    ai = ensure_ai_shape(data.get("ai") or {})
    trader_key = data.get("trader_key")
    try:
        preview = tradovate_preview_from_signal(ai, trader_key=trader_key)
        return {"ok": True, "preview": preview}
    except Exception as e:
        return {"ok": False, "error": str(e), "last_error": tradovate_state["last_error"]}, 500


@app.route("/tradovate/manual-order", methods=["POST"])
def tradovate_manual_order():
    """
    USE ONLY IN DEMO FIRST

    Body example:
    {
      "symbol": "MNQM6",
      "action": "Buy",
      "qty": 1
    }
    """
    data = request.json or {}
    symbol = str(data.get("symbol") or "").strip().upper()
    action = str(data.get("action") or "").strip().capitalize()
    qty = int(data.get("qty") or 1)

    if action not in ["Buy", "Sell"] or not symbol or qty <= 0:
        return {"ok": False, "error": "Need valid symbol/action/qty"}, 400

    try:
        account = tradovate_get_account()
        payload = {
            "accountSpec": account["accountSpec"],
            "accountId": account["accountId"],
            "action": action,
            "symbol": symbol,
            "orderQty": qty,
            "orderType": "Market",
            "isAutomated": True,
        }
        status, resp = tradovate_place_order(payload)
        return {
            "ok": status == 200,
            "status_code": status,
            "payload": payload,
            "response": resp
        }, (200 if status == 200 else 500)
    except Exception as e:
        return {"ok": False, "error": str(e), "last_error": tradovate_state["last_error"]}, 500


@app.route("/discord-alert", methods=["POST"])
def receive():
    data = request.json or {}

    title = (data.get("title") or "").strip()
    msg_id = data.get("message_id")
    trader_key = detect_trader_key(data)

    if not title:
        return {"status": "ignored"}

    if msg_id and msg_id in seen_messages:
        return {"status": "duplicate"}

    if msg_id:
        seen_messages.add(msg_id)

    try:
        ai, latency, parser_mode = parse_signal(title, trader_key=trader_key)
    except Exception as e:
        print("AI ERROR:", e)
        return {"status": "ai_error", "error": str(e)}

    if not ai.get("trade_related"):
        return {
            "status": "ignored",
            "reason": "non_trade",
            "trader_key": trader_key
        }

    update_position(ai, trader_key=trader_key)
    update_dashboard_card(trader_key, title, ai)
    print_trade(title, ai, latency, trader_key=trader_key, parser_mode=parser_mode)

    execution = None
    try:
        execution = tradovate_execute_from_signal(ai, trader_key=trader_key)
        if execution:
            print_execution_result(execution)
    except Exception as e:
        execution = {
            "ok": False,
            "placed": False,
            "error": str(e),
            "last_error": tradovate_state["last_error"],
        }
        print_execution_result(execution)

    return {
        "status": "ok",
        "trader_key": trader_key,
        "parser_mode": parser_mode,
        "ai": ai,
        "tradovate": execution
    }


@app.route("/test-alert", methods=["POST"])
def test_alert():
    data = request.json or {}

    title = (data.get("title") or "").strip()
    trader = (data.get("trader") or "").strip().lower()

    trader_key = KNOWN_TRADERS.get(trader)

    if not title or not trader_key:
        return {
            "status": "error",
            "message": "Need valid trader and title"
        }, 400

    fake_payload = {
        "title": title,
        "message_id": f"manual-{time.time()}",
        "trader": trader
    }

    with app.test_request_context(
        "/discord-alert",
        method="POST",
        json=fake_payload
    ):
        return receive()


# ==========================================
# START
# ==========================================

if __name__ == "__main__":
    print()
    print("==============================================")
    print("DISCORD AI TRADE SERVER STARTED")
    print("MODEL:", MODEL)
    print("PORT :", PORT)
    print(f"DASHBOARD: http://127.0.0.1:{PORT}/")
    print("TRADOVATE ENABLED     :", TRADOVATE_ENABLED)
    print("TRADOVATE MODE        :", TRADOVATE_MODE)
    print("TRADOVATE AUTO EXEC   :", TRADOVATE_AUTO_EXECUTE)
    print("TRADOVATE ACCOUNT     :", TRADOVATE_ACCOUNT_NAME)
    print("TRADOVATE ONLY TRADER :", TRADOVATE_ONLY_FOR_TRADER)
    print("==============================================")
    print()

    app.run(host="0.0.0.0", port=PORT, debug=True)
