# OpenAI Reset Checker

“Did Tibo reset Codex yet, or is that just my weekly refresh?”

Ask your coding assistant in plain English. This community skill checks [Thibault Sottiaux’s announcements](https://x.com/thsottiaux/with_replies), looks for a follow-up, and reports what your own Codex account can confirm. Times use your local timezone.

## Install

```sh
npx skills add mrtunes/openai-reset-checker --skill openai-reset-checker
```

Choose your coding agent when prompted. To try it from a local checkout, replace `mrtunes/openai-reset-checker` with `.`.

## Try it

Start a new chat and enter `$openai-reset-checker` for a live check. The answer includes the latest verifiable Tibo or OpenAI update with a source and a separate account reading when available. You can also ask in plain English.

- Has the OpenAI reset happened yet?
- Tibo said tomorrow. What day does that mean here?
- Did my account get the holiday reset?

An example answer might be “Tibo announced another reset for Friday without specifying an hour. As of 3 pm in Toronto, your account still shows the previous window.”

## What it checks

| Signal | What it tells you |
| --- | --- |
| Announcement | A reset is planned. Timing and eligibility can still be unclear. |
| Completion report | A source says the rollout happened. Your account may still be waiting. |
| Account reading | A comparison with earlier usage can show a refill. One reading alone cannot say why it happened. |

Public checks need an agent with web access. For a live account reading, use an already signed-in Codex CLI and Python 3.9+ with `python -B skills/openai-reset-checker/scripts/usage.py` from the repository root. On macOS or Linux the command may be `python3`. If the CLI is unavailable, the public check still works.

The optional helper asks the local [Codex app server](https://developers.openai.com/codex/app-server/) for the current usage windows. The CLI contacts OpenAI using its existing login. The helper returns the check time, window length, remaining percentage and scheduled refresh. It keeps no history, reads no chat logs, and sends no account information to reset trackers. It never redeems a [banked reset](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex).

Run it when needed. There is no background service. This project is independent of OpenAI.
