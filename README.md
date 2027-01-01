# OpenAI Reset Checker

Did your Codex limit refill early? This community skill checks your live balance first, then looks up public announcements. It runs only when you ask.

## Install

```sh
npx skills add mrtunes/openai-reset-checker --skill openai-reset-checker
```

Choose your coding agent when prompted. To try a local checkout, replace `mrtunes/openai-reset-checker` with `.`.

## Try it

Start a new chat and enter `$openai-reset-checker`. You can also ask in plain English.

- Did my weekly usage refill today?
- Has the holiday reset arrived yet?
- Tibo said tomorrow. Which day is that here?

A typical answer might read “Your weekly balance rose from 72% to 100% between 4:08 and 4:12 pm, ahead of Monday’s refresh. Retro AI Tracker lists an announcement for 4 pm. Its last update predates that time, so global completion is still unconfirmed.”

## How the check works

| Signal | What you can infer |
| --- | --- |
| An early increase | The same account had more usage available before its normal refresh. The two readings give a time range. |
| A single balance | You can see what remains. Even 100% cannot tell you when or why the balance changed. |
| A public announcement | A reset is planned. The time and eligible plans may still be unclear. |
| A completion report | Someone reported a rollout. Your individual account may still be waiting. |

The agent checks dated entries on [Retro AI Tracker](https://retroaitracker.com/codex-resets), [Codex Reset News](https://www.codexreset-news.com/tibo?lang=en) and relevant [OpenAI updates](https://developers.openai.com/codex/changelog/). It cites the archive or official page it actually read and flags stale coverage. No social network login is needed.

## Local usage and privacy

The helper needs Python 3.9+ and an already signed-in Codex CLI. From the repository root, run either command. On some systems use `python3`.

```sh
python -B skills/openai-reset-checker/scripts/usage.py
python -B skills/openai-reset-checker/scripts/usage.py --current-only
```

Both commands ask the [Codex app server](https://developers.openai.com/codex/app-server/) for current limits. The CLI uses its existing login. The second command skips session access.

By default, the helper uses `CODEX_THREAD_ID` to locate the active thread under `CODEX_HOME` or `~/.codex`. It scans only that thread's local session file for Codex usage events from the past 24 hours. It ignores messages and tool results. It compares readings from matching windows, rules out ordinary refreshes, and checks consistency with the live balance. If the session is unavailable, the helper still reports the live reading. A login change can make the comparison inconclusive.

The helper writes no usage history. It prints only times, percentages and window information. It never sends usage or session data to public trackers, starts a background service or redeems a [banked reset](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex). The public check works without a local CLI when the agent can browse the web.

This project is independent of OpenAI.
