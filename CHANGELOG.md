# Changelog

## 0.2.0 (2026-12-05)

- **Savings summary:** every tool result shows tokens saved by that call, today and in total. `token_savings`
  now breaks it down by today, the last 7 days, all time, tool and day, and `inferni-token-saver --savings`
  prints the same in a terminal.
- **`check_log`:** errors in a log grouped by type with counts, the latest traceback in full, the last lines,
  and the likely cause and fix from the local model (still useful without one).
- **`summarize_project`:** overview of a project folder from its README, config files and entry points.
- **`summarize_changes`:** what changed recently in a git project, including uncommitted work.
- **Prompts in Claude's + menu:** Save a handoff, Continue from a handoff, Check a log, Explain a project,
  Token savings.
- Fixed: the secret blanker hid ordinary text such as "Co-Authored-By: Claude"; it now only matches whole
  secret words (still catching names like `DISCORD_TOKEN`).

## 0.1.0 (2026-12-05)

First release.

- `file_info`, `search_files`, `read_lines` and `list_folder`: get only the parts of files that matter.
- `summarize_file` and `summarize_url`: a free local model (Ollama or LM Studio) reads big files and web
  pages; long ones are read in parts and combined. Short ones are returned whole.
- `save_handoff`, `list_handoffs` and `load_handoff`: carry a long chat's progress into a fresh chat.
- `token_savings`: running tally of tokens kept out of Claude's chats.
- Reads only inside the allowed folders; secret files are refused and secrets redacted before Claude or the
  local model sees them. `summarize_url` won't fetch addresses on your own network by default.
- Keeps the Ollama model loaded for 15 minutes between calls so follow-up summaries are fast.
