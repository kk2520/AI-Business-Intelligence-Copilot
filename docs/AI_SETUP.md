# Claude API setup guide

The **AI Copilot** and **SQL Copilot** work without any setup: fixed rules answer common
questions offline and for free. With the Claude API, questions can be phrased freely.

A Claude subscription and API usage are different things. API usage is billed to an
organization in the [Claude Console](https://platform.claude.com/).

## Set up

1. Sign in on your own computer, or create an API key:

   ```
   ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
   ```

   With `ant auth login`, also set `ANTHROPIC_PROFILE=default` (or your profile's name) in
   `.env`, because the app only looks at environment variables to see if Claude is set up.
   With a key, copy `.env.example` to `.env` and fill in `ANTHROPIC_API_KEY`. Git ignores `.env`.
2. Set a monthly spend limit in the Console.
3. Restart the app. **Settings** shows "Key found".
4. Open **AI Copilot** and switch on **Use Claude for answers**. It is off in every new
   session, so nothing is sent by accident.

| Setting | Meaning | Default |
|---|---|---|
| `CLAUDE_MODEL` | Model | `claude-opus-5-6` |
| `AI_SESSION_BUDGET_USD` | Stop after this estimated cost in one session | 1.00 |

A session also stops after 100 requests. The estimate is made by the app; the bill in the
Console counts. If the model declines a request, the API may answer with another Claude
model ("server-side fallback"). The default model needs 30 days of data retention at
Anthropic, so it is not available to organizations with zero data retention.

## What is sent

| Sent | Not sent |
|---|---|
| Your question and the recent conversation | The rows of your file |
| Column names, periods, and names such as products and countries | Customer IDs: they are replaced by "Customer 1" |
| Totals that the app calculated | Passwords or connection details |
| AI Copilot: the active period and filters. Products, categories and countries by name, other columns only as "2 chosen" | Names of people you filtered by |
| SQL Copilot: table names, column names and types | Query results |

Names of products or categories can be confidential too. Leave Claude off if they are.

## How wrong numbers are prevented

- Claude can only choose from a list of tested calculations. Python checks its choice, runs
  the calculation and returns the result.
- Every number in an answer is compared with those results. Numbers without a source are
  marked as a warning.
- Text inside a dataset is treated as data, never as an instruction.
- Generated SQL passes the same check as typed SQL, and you run it yourself.

These steps make mistakes less likely; they do not prove that every sentence is right. The
calculations used are listed under each answer.

**Tested so far:** the real SDK against a simulated server. The app has never made a real,
paid request. Do that once with invented data before relying on it.
