# KamaiKhata

KamaiKhata is a money-management web app for delivery riders. A rider records weekly income and expenses day by day, and the app turns each week into a plan: save the surplus into vaults (Emergency, Savings, Goals, Travel), or cover a shortfall from the vaults. Riders can set up goals, move money between vaults, and see their history. The app works in English, Hindi, and Gujarati, and it can read each page aloud in the rider's language.

Built with Django 6.1 and SQLite.

---

## Features

- **Accounts:** sign up with a username, password, and email. The profile (name, language, occupation, typical weekly income, travel status) is set up at signup and can be changed later on the Profile page. Each account sees only its own data.
- **Pulse (home):** pick any week (previous and next week buttons), add income or expense entries for any date, and see the week's status (Strong, Steady, or Lean).
- **Weekly decision:** a Strong or Lean week asks you to *Accept saving* or *Accept withdrawal*, or to *Skip*. You can also split the money yourself.
- **Keep or skip each change:** after you have saved a week, every new or edited entry asks whether to keep it in the vaults or take it out.
- **Vaults:** balances for Emergency, Savings, Goals, and Travel (when travel payment is pending). Money can be moved between vaults by hand, and every move is listed.
- **Goals:** several goals, each with a target, optional deadline, and progress bar. Add money from any vault, edit or remove goals, and get an alert when a goal is completed (in the app, and by email if an address is set).
- **History:** the last 12 weeks as summary tiles, a bar chart of income against expenses, and a week-by-week table.
- **Alerts:** in-app notifications for completed goals and for goal values changed by an update to your entries.
- **Languages:** the whole app (screens, messages, alerts, and dates) follows the language in the profile: English, Hindi, or Gujarati.
- **Read aloud:** the **Read aloud** button reads the visible page in the profile language, with **Pause/Resume** and **Replay**.

---

## Quick start

Requirements: Python 3.14 (the version the project was developed with), and an internet connection for the Read aloud feature.

```bash
# 1. Create and activate a virtual environment (always install packages inside it)
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

# 2. Install the pinned dependencies
pip install -r requirements.txt

# 3. Create the database
python manage.py migrate

# 4. Start the development server
python manage.py runserver
```

Open <http://127.0.0.1:8000/>, choose **Sign up**, and fill in the form. You land on the Pulse page with your profile already set up.

> **Important:** this project's dependencies must be installed in `.venv`, not in the system Python. Add any new package with `pip install <package>` inside the venv, then update `requirements.txt` (for example with `pip freeze > requirements.txt`).

---

## Running the tests

```bash
python manage.py test finance
```

The suite has 75 tests covering the money rules, the weekly decision and its settlement, vault moves and goals, entry editing, privacy between accounts, history, languages, and the speech endpoint.

---

## How the money works

Income and expenses are entered as entries. A week's totals are the sum of its entries.

### Week status

| Status | Rule |
|---|---|
| **Strong** | Income is more than 120% of your typical weekly income (baseline). |
| **Lean** | Income is below your baseline. |
| **Steady** | Anything in between. No decision is asked. |

### Saving a surplus (Strong week)

The surplus (income minus expenses) is split by percentage:

| Split | Emergency | Savings | Goals | Travel |
|---|---|---|---|---|
| No travel payment pending | 42.5% | 20% | 37.5% | – |
| Travel payment pending | 30% | 20% | 25% | 25% |

*Pick my own split* lets you choose different percentages (they must total 100).

### Covering a shortfall (Lean week)

When expenses are more than income, the shortfall is taken from vaults in this order:

1. **Savings**
2. **Goals**
3. **Emergency**, only if you tick the confirmation box

If the vaults cannot cover the whole shortfall, the rest stays uncovered. The app does not borrow on your behalf.

### Changes after a decision

Once you accept a week, the app keeps the vaults in step with the entries:

- Every new, edited, or deleted entry in that week recalculates Emergency, Savings, Goals, and Travel using the same percentages.
- Goal values are reset to zero when a change is made, and their money returns to the Goals vault. You then add amounts to goals again from the vaults.
- In a week you have already decided on, each new entry shows **Keep in vaults** or **Skip (take out of vaults)**. Entries can also be put in or taken out of the vaults later from the entry list.
- Moving money into a goal or between vaults by hand is recorded and not undone by these recalculations. A change that would make a vault negative is refused with a message.

### Goals

- All goal money starts in the **Goals vault**. Add an amount to a goal from the Goals vault, or from Savings, Emergency, or Travel.
- A goal is completed when its saved amount reaches its target. Completed goals keep their money and can't be funded again.
- Deleting a goal returns its saved money to the Goals vault.

---

## Languages and voice

- The language is chosen in the profile. Every screen, message, alert, and date (for example, month names) uses that language.
- Translations live in `finance/strings.py`. English text is the key, and each entry gives the Hindi and Gujarati text. A test fails if a template string has no translation.
- **Read aloud** sends the visible page text to `/speak/`, which uses **gTTS** (Google Text-to-Speech) to produce an MP3 in the profile language. The audio is played in the page. "Rs." is spoken as the currency word in the profile language.
  - This needs an internet connection.
  - Each press of Read aloud sends the page text to Google.
  - Only the first 3,000 characters are read.
  - gTTS uses an unofficial Google endpoint that can change without notice. For production, consider the official Google Cloud Text-to-Speech API.

---

## Project layout

```
kamaikhata/                 Django project settings and root URLs
finance/
  models.py                RiderProfile, Bucket, WeeklyRecord, DailyEntry, Goal,
                           Notification, VaultTransfer
  logic.py                 Money rules: classify, split, lean withdrawal, settlement,
                           goal funding, vault moves
  views.py                 Screens and form handling (login required everywhere)
  forms.py                 Signup, profile, goal, and entry forms
  urls.py                  URL routes
  i18n.py                  Translation lookup and localised date formatting
  strings.py               Hindi and Gujarati text for every English string
  middleware.py            Sets the request language from the profile
  context_processors.py    Language, voice language, unread-alert count
  templatetags/rc_i18n.py  {% t %} and {% ldate %} template tags
  notify.py                Alerts and goal-completion emails
  templates/finance/       HTML templates
  tests.py                 Automated tests
  migrations/              Database migrations
CLAUDE.md                  Project rules for development
requirements.txt           Pinned Python packages
manage.py
```

---

## Settings you must change before going live

`kamaikhata/settings.py` is set up for local development. Before deploying:

- **`SECRET_KEY`:** replace the development key with a long random value, and load it from an environment variable.
- **`DEBUG`:** set to `False`.
- **`ALLOWED_HOSTS`:** list your domain name(s).
- **Email:** the `MAILERS` setting prints emails to the server console. Configure a real SMTP server to send goal alerts to riders.
- **Database:** SQLite is fine for a single server with a few users. Move to PostgreSQL for more concurrent users.
- **HTTPS:** serve the app over HTTPS, and enable the secure-cookie settings.

---

## Future Enhancement

- **Password reset** and **email verification** are not implemented yet. Email addresses are required but not checked for uniqueness.
- **Single currency:** all amounts are in rupees ("Rs."). There is no multi-currency support.
- **Bank loans:** the app does not calculate EMIs or interest.
- **Speech:** Read aloud needs internet access and sends page text to Google (see above).
- **Translations:** Hindi and Gujarati text should be reviewed by a native speaker. Gujarati form validation messages from Django itself appear in English, because Django ships no Gujarati translation of them.
- **Old alerts** keep the language they were created in.
- **Entry notes** are not translated. They appear as the rider typed them.

---

## Development notes

- Run commands from the project folder with the venv Python, for example `.venv\Scripts\python.exe manage.py test finance`.
- The development server writes its output to the console. In this project it has been redirected to `server.log` and `server.err`.
- To add a new piece of text to the screens, wrap it in `{% t "English text" %}` in the template, or call `translate()` / `T(request, ...)` in Python, and add the Hindi and Gujarati text to `finance/strings.py`. The test suite will tell you if one is missing.
- To change the database schema, edit `models.py`, then run `python manage.py makemigrations finance` and `python manage.py migrate`.
