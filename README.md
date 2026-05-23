# Personal Tracker

A Telegram bot that logs your personal-finance transactions to a Google Sheet from free-form messages.

Type things like:
- `150rs swiggy from hdfc swiggy card` → logs Food · ₹150 · Swiggy HDFC
- `2500rs jeevach stuff paid for kartik` → logs Lending entry on kartik's tab, counterparty jeevach
- `6745rs received from kartik` → logs received, automatic net balance updated
- `120rs zepto` → logs Quick Commerce · ₹120 · `not classified`

Powered by **Llama 3.3 70B** on **Groq** for classification. Free tier (30 RPM / 14400 req/day) is plenty for personal use.

Modes, categories, and known people all live in tabs inside the same Google Sheet you log to — survives Railway redeploys, editable directly in the Sheets UI.

## Setup

You need 5 things before running:

### 1. Telegram bot
- Message **@BotFather** → `/newbot` → pick a name + username.
- Save the token (looks like `7234567890:AAH...`).

### 2. Your Telegram user ID
- Message **@userinfobot** → it replies with your numeric ID.

### 3. Groq API key
- Go to **console.groq.com** → sign up (GitHub login works).
- Click **API Keys** → **Create API Key** → name it `personal-tracker`.
- Copy the key (starts with `gsk_...`). No card/billing required.

### 4. GCP service account
- Go to **console.cloud.google.com** → create a project (or reuse the one from step 3).
- **APIs & Services → Library** → enable **Google Sheets API** AND **Google Drive API**.
- **IAM & Admin → Service Accounts** → Create → name `personal-tracker` → Done.
- Click the account → **Keys → Add Key → JSON** → downloads `key.json`. Keep it safe; never commit.
- Copy the `client_email` field from the JSON — you'll need it for step 5.

### 5. Google Sheet
- Create a blank Google Sheet.
- Copy its ID from the URL: `docs.google.com/spreadsheets/d/THIS_LONG_STRING/edit`.
- Click **Share** → paste the service-account `client_email` → set **Editor** → uncheck "Notify people" → Share. **This step is the #1 cause of 403 errors — don't skip it.**

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Fill in all 5 values. For GOOGLE_SERVICE_ACCOUNT_JSON you can paste raw JSON locally.
python bot.py
```

On first run, the bot creates 5 tabs: `Transactions`, `Lending`, `Net Balances`, `Modes`, `Categories`. The `Modes` and `Categories` tabs get auto-seeded with sensible defaults (your cards, banks, transfer methods, and top-level categories).

## Deploy on Railway

1. Push this repo to GitHub.
2. **railway.app** → New Project → Deploy from GitHub repo → pick this repo.
3. Variables tab → add all 5 env vars from `.env.example`. For `GOOGLE_SERVICE_ACCOUNT_JSON`, base64-encode first:
   ```bash
   base64 < key.json | tr -d '\n' | pbcopy
   ```
4. Deploy. Logs should show `Ensuring Google Sheet structure…` then `Starting Telegram bot.`

## Commands

- Just type the transaction. The bot replies with `✓ Category · ₹Amount · Mode · "comment"` and `[Edit]` / `[Undo]` buttons.
- `/undo` — delete the last row written in this session.
- `/help` — show usage.

## Customizing the taxonomy

Two ways to add a new card or category:

1. **Through the bot**: send a message mentioning it (e.g. `"450rs swiggy axis myzone"`). The bot detects the unknown mode, asks "Add 'Axis Myzone' as new mode?" — tap **Yes** and it appends to the `Modes` tab.
2. **Directly in Google Sheets**: open the `Modes` tab and add a row like `ICICI Coral | credit_card`. Within 60 seconds the bot's cache refreshes and the new mode becomes recognizable. Same for `Categories` (one column, just the name).

Bucket values for `Modes`: `credit_card`, `bank_account`, `transfer_method`, `standalone`.

## Security

`ALLOWED_USER_IDS` is enforced on every handler. Anyone else who messages the bot gets silently dropped. **Do not loosen this** — without it, anyone with the bot username can write to your finances and burn your Gemini quota.

If you ever accidentally leak a secret (commit a key, paste in chat, etc.) **rotate immediately**:
- Telegram: `@BotFather` → `/revoke` → new token.
- GCP service account: delete the leaked key in IAM, create a new one.
- Groq: console.groq.com → API Keys → delete + recreate.
