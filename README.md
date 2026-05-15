# Trade Analyzer

Local Discord message capture and AI trade-signal extraction tools.

## Files

- `discord_raw_receiver.py` - local Flask receiver for Tampermonkey/raw Discord message capture.
- `server.py` - AI trade extraction server with dashboard and optional Tradovate preview/execution hooks.
- `groq_discord_ai_extractor.py` - smaller AI extraction server that parses Discord alert titles.
- `dashboard.html` - simple browser dashboard used by `server.py`.

Captured `.jsonl` logs and `.env` files are intentionally ignored and should not be committed.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` with your local credentials, then load it:

```bash
set -a
source .env
set +a
```

## Raw Discord Receiver

Use this with the Tampermonkey script that posts raw Discord messages.

```bash
python3 discord_raw_receiver.py
```

Endpoint:

```text
http://127.0.0.1:8765/discord-raw
```

Health check:

```text
http://127.0.0.1:8765/health
```

Messages are appended to:

```text
discord_raw_messages.jsonl
```

## AI Trade Extraction Server

```bash
python3 server.py
```

Endpoints:

```text
http://127.0.0.1:8787/
http://127.0.0.1:8787/health
http://127.0.0.1:8787/discord-alert
```

Example test:

```bash
curl -X POST http://127.0.0.1:8787/discord-alert \
  -H "Content-Type: application/json" \
  -d '{"title":"NQ long here 18450 stop 18420","message_id":"test-1","trader":"shark trades"}'
```

## Safety

Trading execution is disabled by default. Keep `TRADOVATE_AUTO_EXECUTE=false` until login, preview, and parser behavior are fully tested.

Never commit real API keys, broker credentials, message logs, or `.env` files.
