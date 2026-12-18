# WhatsApp Bulk Sender (official Cloud API)

Design a WhatsApp message, manage your leads, and send to all of them from a web dashboard
(or from the command line), using Meta's official WhatsApp Business Cloud API.

## Quick start: the dashboard

```bash
cd whatsapp_message
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py            # open http://127.0.0.1:5050
```

With no `.env` it starts in **demo mode**: everything works, but messages are only simulated.
Fill in `.env` (see setup below) to send for real.

| Page | What you do there |
|------|-------------------|
| **1. Design message** | Write the message with bold/italic, personalise it with `{{1}}`, `{{2}}` and add buttons. A live phone preview shows how it will look. Submit it to WhatsApp for approval. |
| **2. Leads** | Import a CSV or paste numbers, add leads one by one, search them and filter by list. Mark who opted in or out. |
| **3. Send** | Pick an approved message, choose what fills each `{{n}}` (for example the lead's first name), and choose the audience: all leads, one list or selected leads. Click **Check recipients** to see who gets it, then send. Progress shows live and you can stop at any time. |
| **History** | Every campaign, with the result for each lead. |

Data is stored locally in `dashboard.db` (SQLite), or in Postgres when `DATABASE_URL` is set.

## Hosting on Vercel

The project deploys to Vercel as-is (Flask is detected from `app.py`). After the first deploy, open the
project on vercel.com and do the following:

1. **Password (required):** go to **Settings → Environment Variables** and add `DASHBOARD_PASSWORD`.
   The dashboard stays locked until it is set.
2. **Database (required to keep your data):** go to **Storage → Create Database → Neon (Postgres)** and connect
   it to the project. This sets `DATABASE_URL`. Without it, data is kept only temporarily and is lost on restart.
3. **WhatsApp (to send for real):** add `WA_ACCESS_TOKEN`, `WA_PHONE_NUMBER_ID`, `WA_BUSINESS_ACCOUNT_ID`
   and optionally `WA_DAILY_LIMIT`.
4. **Redeploy** (Deployments → ⋯ → Redeploy) so the new variables take effect.

To redeploy from your computer: `vercel --prod`. To deploy automatically on every `git push`, connect
the GitHub repo under **Settings → Git**.

**Keep the tab open while a campaign sends.** Vercel stops the server after each request, so the page sends
messages in short batches. If you close it, the campaign pauses. Open **Send** and press **Continue sending**.

GitHub Pages can't host this project: it only serves static files, and the dashboard needs a server to keep
your WhatsApp token secret and store your leads.

## Command-line sender

`send_bulk.py` does the same job from a CSV file without the dashboard (see section 4).

## 1. One-time setup on Meta

1. Go to https://developers.facebook.com → **Create App** → type **Business** → add the **WhatsApp** product.
2. In **WhatsApp → API Setup**, add and verify your business phone number. Copy the **Phone number ID**.
   This number must not already be registered in the WhatsApp or WhatsApp Business phone app.
3. Copy the **WhatsApp Business Account ID** from the same page.
4. Create a **permanent access token**: Business Settings → System Users → add a user → generate a token
   with the `whatsapp_business_messaging` and `whatsapp_business_management` permissions.
5. Create a message template in the dashboard (or in **WhatsApp Manager → Message templates**) (category *Marketing* or *Utility*)
   and wait for it to be approved. Use `{{1}}`, `{{2}}` for personalisation, e.g.
   `Hi {{1}}, this week only: {{2}} on all orders. Reply STOP to unsubscribe.`
6. Add a payment method. Marketing templates are billed per message.

## 2. Install

```bash
cd whatsapp_message
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then fill in token, phone number ID, business account ID
```

## Test your setup before a campaign

- **Dashboard:** open **3. Send** → **Test your setup** → **Check connection**, then **Send test message** to your own number.
- **Command line:** `python test_send.py --check` (checks credentials only), or
  `python test_send.py +447700900123 --template hello_world --lang en_US`
  (add `--param Alice --param 20%` for templates with `{{1}}`, `{{2}}`).

While your Meta app is in test mode, you can only message numbers added under WhatsApp → API Setup → "To".

## 3. Prepare contacts (command line)

`contacts.csv` (see `contacts.example.csv`):

| column     | meaning                                                      |
|------------|--------------------------------------------------------------|
| `phone`    | International format, any punctuation (`+44 7700 900123`)    |
| `name`     | For your logs                                                |
| `opted_in` | `yes` only if this person agreed to get WhatsApp messages    |
| `var1..N`  | Values for `{{1}}..{{N}}` in your template (optional)        |

Put numbers that asked to stop in `optouts.txt` (one per line). They are always skipped.

## 4. Run (command line)

```bash
python send_bulk.py contacts.csv --dry-run         # preview, sends nothing
python send_bulk.py contacts.csv --limit 250       # real send, capped at 250
```

- Results go to `results.csv`. If you run it again, numbers already sent are skipped, so you can send in batches.
- `--rate` sets messages per second (default 5).
- The script **stops automatically** if Meta reports a spam or quality limit.

## Staying unblocked

WhatsApp blocks senders because recipients block or report them, not because of sending speed.
Your number's **quality rating** (WhatsApp Manager → Phone numbers) is what matters:

- **Only message people who opted in.** This is the biggest factor.
- **Respect your tier.** New numbers start at about 250 unique recipients per 24h. Meta raises this
  (1K → 10K → 100K → unlimited) when quality stays high. Use `--limit` to stay under it.
- **Make messages relevant and easy to leave.** Personalise them and include "Reply STOP to unsubscribe".
  Add anyone who replies STOP to `optouts.txt`.
- **Watch the quality rating.** If it turns yellow or red, pause and send less often.
- **Start small.** Send to a few hundred of your most engaged contacts first.
