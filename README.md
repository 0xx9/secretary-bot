# secretary-bot

Telegram bot that replies to your messages on your behalf using AI — basically Secretary Mode.

You connect it to your Telegram Business account, and it handles incoming DMs while sounding like you (or however you configure the prompt).

## Getting started

### 1. Create the bot

Go to [@BotFather](https://t.me/BotFather), create a new bot, then enable **Business Mode** in the bot settings.

### 2. Link it to your account

Telegram → Settings → Business → Chatbots → add your bot and turn on "Reply to messages".

### 3. Run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python main.py
```

Fill in `TELEGRAM_BOT_TOKEN` and your AI provider key in `.env`.

## AI providers

Set `AI_PROVIDER` to one of: `openai`, `anthropic`, `google`, `ollama`

| Provider | Example model |
|----------|---------------|
| openai | gpt-4o-mini |
| anthropic | claude-sonnet-4-20250514 |
| google | gemini-2.0-flash |
| ollama | llama3.2 (local) |

For Ollama, point `AI_BASE_URL` to `http://127.0.0.1:11434`.

## Reply modes

- `auto` — replies directly as you
- `draft` — sends you a draft first, you approve before it goes out

## Commands

| Command | What it does |
|---------|--------------|
| `/start` | Welcome + instructions |
| `/status` | Connection stats |
| `/mode auto` | Switch to auto-reply |
| `/mode draft` | Switch to draft mode |
| `/clear` | Wipe conversation memory |
| `/pause CHAT_ID` | Pause a specific chat |

## PM2

```bash
pm2 start main.py --name secretary-bot --interpreter python3
```

Uses SQLite for storage (`data/secretary.db`). Conversation history is capped by `MAX_HISTORY` in `.env`.

Refs: [Secretary Bots](https://core.telegram.org/bots/features#secretary-bots) · [BusinessConnection API](https://core.telegram.org/bots/api#businessconnection)
