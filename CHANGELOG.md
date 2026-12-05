# Changelog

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
