# Intuvora — AI Sales Voice Agent

Businesses create an account, top up a pay-as-you-go wallet, describe their offer and upload an
Excel sheet of leads. An AI voice agent ([Bolna](https://www.bolna.ai)) calls every lead. Results (status, outcome,
summary, transcript) appear live and download as a formatted Excel report.

**Storage:** a PostgreSQL database ([Supabase](https://supabase.com) free tier) in a private `intuvora` schema —
accounts, wallet balances and a transaction log, top-ups, usage, saved business details, campaigns and leads.
Campaigns survive restarts and carry on calling. **Lead lists and call results are deleted
`RESULTS_RETENTION_DAYS` (7) days after a campaign finishes**; download the report before then.
Each campaign's Bolna agent is kept just as long, so its calls, recordings and costs show in Bolna's dashboard,
and is deleted together with the results.
Without `DATABASE_URL` a local SQLite file is used (development and tests).

## Workflow

| Step | What happens | Where |
|---|---|---|
| 1. Account | Email + password (with email confirmation and "Forgot password?") or "Continue with Google", all via Supabase Auth. | `app/supabase_auth.py`, `/login`, `/reset-password` |
| 2. Wallet | Top up via a Razorpay Payment Link. On return the server asks Razorpay if it is paid and credits the wallet once. | `app/payments.py`, `/dashboard` |
| 3. Business details | Business, offer, sales instructions, opening line, language and AI agent (Arjun or Kavya). Pre-filled from the last campaign, with a "Clear form" option. | `PUT /api/campaigns/{id}/setup` |
| 4. Upload leads | `.xlsx` or `.csv` with name and phone columns. Every other column (city, product…) is passed to the AI for that lead. | `app/leads.py` |
| 5. AI calling | Creates a Bolna agent from the campaign (script, welcome message, language) with the chosen agent's voice, calls up to `MAX_CONCURRENT_CALLS` leads at a time, and deletes the agent when done. | `app/bolna.py`, `app/worker.py` |
| 6. Billing | Each answered call is charged per second at `PRICE_PER_MINUTE_PAISE` (₹6/min by default). Unanswered calls are free. Below `LOW_BALANCE_PAISE` (₹20) a campaign can't start and the next lead isn't called; calling resumes automatically after a top-up. Calls already running finish normally. | `app/worker.py` |
| 7. Report | Excel with a **Summary** sheet (every campaign detail, outcome breakdown, talk time, cost), a formatted **Results** sheet and a **Transcripts** sheet. | `app/export.py` |

## Setup

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
# fill in RAZORPAY_*, BOLNA_API_KEY, SUPABASE_URL, SUPABASE_ANON_KEY (and DATABASE_URL) in .env
python -m uvicorn app.main:create_app --factory
# open http://localhost:8000
```

The app refuses to start without the Razorpay keys, the Bolna API key and the Supabase URL and anon key. Use Razorpay **test** keys (`rzp_test_...`)
first; Razorpay's redirect back to `localhost` works from your own browser.

### Pricing settings (`.env`)

| Setting | Default | Meaning |
|---|---|---|
| `INTERNATIONAL_TELEPHONY` | empty | e.g. `twilio`: leads outside India (+91) are called through a second Bolna agent on this provider; +91 leads keep the Plivo agent. Empty: every lead on Plivo |
| `INTERNATIONAL_FROM_NUMBER` | empty | Caller number for those calls (a Twilio number connected in Bolna); empty uses Bolna's default number |
| `PRICE_PER_MINUTE_PAISE` | `600` | ₹6 per minute of answered calls, billed per second |
| `MIN_TOPUP_PAISE` | `10000` | Smallest top-up, ₹100 |
| `LOW_BALANCE_PAISE` | `2000` | Below ₹20: can't start, next lead not called |
| `RESULTS_RETENTION_DAYS` | `7` | Days after a campaign finishes before its leads and results are deleted |

### Supabase (database + sign-in)

1. [supabase.com](https://supabase.com) → **New project** (region: Mumbai). Save the database password.
2. **Database:** Connect → **Session pooler** connection string → `.env` as `DATABASE_URL`
   (replace `[YOUR-PASSWORD]`). The app creates its tables in a private `intuvora` schema on first start;
   it is not reachable through Supabase's public REST API.
3. **API keys:** Project Settings → API → Project URL → `SUPABASE_URL`; `anon` `public` key → `SUPABASE_ANON_KEY`.
   Never put the `service_role` key in the app.
4. **Authentication → Sign In / Providers → Email:** enabled, "Confirm email" on, minimum password length 8.
5. **Authentication → URL Configuration:** Site URL `https://your-domain`; Redirect URLs
   `https://your-domain/login`, `https://your-domain/reset-password` (and the same with `http://localhost:8000` for testing).
6. **Google:** Google Cloud Console → Credentials → OAuth client ID (Web application). Authorized redirect URI:
   `https://<project-ref>.supabase.co/auth/v1/callback`. Paste the Client ID **and** Client Secret into
   Supabase → Authentication → Providers → Google.
7. **Emails:** Supabase's built-in mailer sends only a few emails per hour. For real customers add custom SMTP
   (Authentication → Emails → SMTP, e.g. [Resend](https://resend.com) free tier with your domain) and edit the
   "Confirm signup" and "Reset password" templates to say Intuvora.

### Backups

`.github/workflows/db-backup.yml` dumps the `intuvora` schema every night (02:00 IST), encrypts it with
`BACKUP_PASSPHRASE` and keeps it 14 days as a workflow artifact (lead lists and sessions are left out).
Add repository secrets `DATABASE_URL` and `BACKUP_PASSPHRASE`; it runs once the workflow is on the default branch.
Restore: `gpg -d intuvora-DATE.sql.gz.gpg | gunzip | psql "$DATABASE_URL"`.

### AI agents

Customers choose between two agents in `app/voices.json`; the campaign's calls use the chosen one. Same settings
and sales script, different voice. Both use **Sarvam Bulbul V4 Flash** voices (Bolna Value pack), which speak
all five call languages:

| Agent | Voice |
|---|---|
| **Arjun** (male) | Sarvam Shubh (`shubh_hi_customer`, `bulbul:v4-flash`) |
| **Kavya** (female) | Sarvam Aparna (`aparna_hi_customer`, `bulbul:v4-flash`) |

There are no backup voices: if Bolna refuses an agent's voice, the campaign doesn't start and shows Bolna's
reason. Voices speak at 0.9x; if Bolna refuses only the speed, the same voice is used at normal speed. The server
log's `voice: asked for ..., Bolna saved ...` line shows the voice each campaign got.

- Speech recognition: Deepgram for English (template), Sarvam `saaras:v3` for Indian languages, each with
  its default speech detection.
- **Native speech, one short guide per language** (`app/languages.py`): everyday Indian English, Hinglish
  ("आप"/"जी", verbs that follow the agent's gender), Chennai Tamil ("-ங்க"), Hyderabad Telugu ("అండి"/"గారు")
  and Bengaluru Kannada ("ಅವ್ರೇ"): spoken forms, the English words people really use instead of formal native
  ones, and two example lines. Only the campaign language's guide is sent. The shared part is kept short on
  purpose (about 3-3.7 KB in all): short replies, one question at a time, complete sentences with no "...",
  fillers or deliberate hesitations (they made the voice choppy), listening and interruptions, the call flow and
  the rules. A **How to sell** section holds the common sales instructions every campaign gets (a friendly,
  professional representative who understands needs before pitching, explains features, benefits and pricing,
  handles objections without inventing anything, doesn't rush or pressure, guides interested customers to the next
  step, plus the language-handling rules). Each customer's own business details and sales instructions follow it
  and are kept as they wrote them. Replies: one or two sentences for
  questions, three to five short sentences when explaining; up to 300 tokens per reply. Voices speak at 0.9x
  (slightly slower); if Bolna refuses the speed, the same voice is used at normal speed. The agent's replies
  are written by **Gemma 4** hosted by Bolna itself: `google/gemma-4-26B-A4B-it` with Bolna provider `bolna`
  (temperature 0.7, set in `app/bolna_agent_template.json`; Bolna supplies the endpoint and key). If Bolna refuses
  it, the same Gemma model through provider `google` is used (`FALLBACK_LLMS`). During a call, if a reply fails before it's spoken (for
  example "LLM service (bolna) permission denied", seen on Twilio calls), Bolna moves the call to `gpt-4o-mini`
  (`RUNTIME_LLM_FALLBACKS`, sent as `llm_config.fallbacks`; Bolna doesn't accept `google` there).
- **Bolna balance runs out:** when Bolna refuses a call for lack of balance (its `balance-low` status, an
  `insufficient_balance` / `provider_account_balance` termination, or a balance error from the call API), the lead
  goes back to the queue uncharged, calling pauses for every campaign, and the campaign page says calls will resume
  automatically. Calls are retried every 5 minutes and resume on their own once Bolna is topped up. Render's log
  shows `BOLNA BALANCE LOW` when it happens; turn on Bolna's low-balance alerts too.
- **Pronunciation of names:** when a campaign starts, Claude (`ANTHROPIC_API_KEY`) rewrites the lead names and the
  business name once in the call language's script as they're said (Sabari -> சபரி), so the voice doesn't read
  English-letter names with that language's sounds ("saabaarii") or spell brand names out. Stored on the campaign
  (`spoken_names`) and used for `{{customer_name}}` and the opening line; results and exports keep the original
  names. English calls only fix capitals (INTUVORA -> Intuvora). If Claude is unavailable the campaign starts
  with the original names.
- **Opening line:** if left empty, a greeting in the call language introduces the agent by name
  (`DEFAULT_GREETINGS`); the setup page shows it and warns when a typed line is in English letters for a
  non-English call. "Can you hear me?" check-ins are in the campaign language.
- **Call handling** (`app/bolna_agent_template.json`): voicemail detection off (it hung up on real people),
  no background "hmm"s, a customer's turn ends after a 0.5 s pause (English), a quiet **office background
  sound** (`ambient_noise: true`, `ambient_noise_track: "office-ambience"`; Bolna's other tracks are `call-center`
  and `coffee-shop`, and it has no volume setting; if Bolna refuses it the agent is created without it),
  hang up after 20 s of silence, calls up to 10 minutes.
- **Language switching:** the call stays in the campaign language and switches only when the customer asks
  ("Can you speak in Tamil?", "Hindi mein baat kijiye", "Telugu lo matladandi", "Kannadadalli maatadi") or
  clearly prefers another supported language; if the customer speaks in English, it replies in English, and a
  single word or phrase in another language doesn't switch it. After a switch
  it carries on from the same point without greeting again, keeps everything said, and speaks the new language
  the everyday way (the essentials of each of the other four languages are in the prompt; the campaign language
  keeps its full guide). One Sarvam `saaras:v3` transcriber in auto-detect mode hears all five languages.
  `BOLNA_MULTILINGUAL=true` also sends Bolna's `multilingual_config` (the agent's voice set to each language,
  auto-detect hearing, `language_switch_trigger: caller_requested`) so the voice follows the switch; if Bolna
  refuses it the agent is created without it, and the log says whether Bolna saved it.
- `LANGUAGE_SWITCHING=false` (Render environment) turns switching off: each call stays in the campaign language.
- After each call the server logs `call finished: ... agent_turns=N customer_turns=N hangup=...` (no names, numbers
  or transcript text); `customer_turns=0` means the agent heard nothing.
- If Bolna refuses the agent (400), it is created again with region codes (`ta-IN`), then as a single-language
  agent, so a campaign always starts; the refusals are logged.
- The AI writes replies in the language's own script (e.g. Tamil script, not Tamil in English letters) so the
  voice pronounces them properly; everyday English words stay in English.
- `name` is what customers see and how the agent introduces itself on calls.
- `sample_url`: a link to a short sample of the voice, to show a play button.
- Other `bulbul:v3` voices: female `ritu`, `kavya`, `priya`, `neha`, `pooja`, `ishita`, `shreya`; male `aditya`,
  `rahul`, `rohan`, `amit`, `dev`, `varun` (change `voice` and `voice_id`). `bulbul:v2` voices no longer work.

### Outcomes

Answered calls are marked **Interested** only on a clear sign of interest; otherwise **Not interested**,
**No response** (a person answered but gave no clear answer), **Voicemail** (answering machine, voicemail
greeting, "number not reachable / switched off" announcement, caller tune) or **Wrong number**. Calls nobody spoke
on, and unanswered or busy calls, show **No answer**. A call where the customer agreed a time is Interested and
the time appears under **Call booked for** (never for voicemail or wrong numbers).

**How the columns are filled:** with `ANTHROPIC_API_KEY` set (recommended), Claude (`claude-haiku-5-5`, low
effort) reads each answered call's transcript once and returns `outcome`, `callback_time` and `key_points` as JSON
(`app/extract.py`); its answers stand over later Bolna updates. Without Claude, Outcome comes from Bolna's
voicemail flag, common machine announcements, Bolna's labelled summary line or a clear "not interested"; anything
unclear is No response, never Interested. Without the key, Call booked for and Key points use whatever
Bolna returns. Calls
nobody spoke on are "No answer" and are not sent to Claude. Server log: `call read by Claude: ...`.

### Bolna

1. Paid Bolna account (trial accounts can only call verified numbers), an outbound number, and `BOLNA_API_KEY`.
2. `app/bolna_agent_template.json` holds the LLM, transcriber and telephony defaults for every campaign agent.
3. The sales script (`build_system_prompt` in `app/bolna.py`) tells the AI how to sound human on the phone: short
   turns, everyday words, one question at a time, reacting before moving on, following the customer's language mix.
4. Make one test call to your own number and confirm the voice, summary and outcome.

### Going live

Deploy with **https** and set `APP_BASE_URL`. Session cookies are then marked secure, and each campaign agent gets
`https://<your-domain>/api/webhooks/bolna` as its webhook. Run **one** server process (it runs the calling worker).

**Speed:** create the Render service in **Singapore** and the Supabase project in **Mumbai** (or both in the same
region); every database query crosses that distance. A Render service in the US adds roughly 0.25 s per query.

**Render free plan:** start command `uvicorn app.main:create_app --factory --host 0.0.0.0 --port $PORT`; put every
`.env` value in the service's Environment settings (never commit `.env`). Free services sleep after 15 minutes
without visits, which pauses calling until the next request; all data is in Supabase, so nothing is lost and
campaigns resume on wake. To keep it awake during campaigns, ping `https://your-domain/` every 5–10 minutes
(e.g. UptimeRobot) or move to a paid instance. Supabase free projects pause after a week with no activity.

## Website

- `/` — homepage (`app/static/index.html`). Demo video: set `DEMO_VIDEO_URL` near the bottom of the file.
- `/login` — sign in, create account, forgot password, Google.
- `/reset-password` — set a new password from the emailed link.
- `/dashboard` — balance, top-up, new campaign, recent campaigns, usage & payments history.
- `/campaign?id=…` — set up, upload, call, watch results, download the report.

## Tests

```bash
python -m pytest -q
```

Tests use stand-in Bolna, Razorpay and Supabase Auth clients (`tests/conftest.py`) and a temporary SQLite file;
no keys or calls needed. Set `TEST_DATABASE_URL=postgresql://…` to run them against PostgreSQL (the `intuvora`
schema in that database is dropped between tests — use a throwaway database).

## Project layout

```
app/
  main.py        FastAPI routes (create_app factory)
  db.py          database layer: PostgreSQL (Supabase) or SQLite, table definitions
  accounts.py    accounts, sessions, wallet + transaction log, top-ups, usage, saved business details
  supabase_auth.py checks Supabase sign-in tokens
  store.py       campaigns and leads (deleted 7 days after a campaign finishes)
  payments.py    Razorpay Payment Links for top-ups
  bolna.py       Bolna API client, sales script, voices, call languages
  worker.py      call dispatching, result polling, per-second billing
  leads.py       Excel/CSV lead parsing
  export.py      formatted Excel report
  voices.json    the AI agents customers choose from (Arjun, Kavya)
  static/        index.html, login.html, reset-password.html, dashboard.html, campaign.html, auth.js, common.js, style.css
tests/
```
