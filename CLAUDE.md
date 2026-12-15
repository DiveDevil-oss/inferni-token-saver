# Inferni Token Saver

MCP server + Claude Code hooks that cut token use (read guard, output squasher, local-model summaries, handoffs, PROJECTS.md). Public repo.

- Install: `.venv\Scripts\pip install -e .`. Tests: `.venv\Scripts\pytest`. Lint: `.venv\Scripts\ruff check src tests`.
- Code in `src/inferni_token_saver/` (e.g. `guard.py` read guard, `squash.py` output squasher, `model.py` local LLM, `semantic.py` find_code). `evals/`: quality checks.
- Local models via Ollama: `gemma4:12b` for everything (`gemma3:1b` was too small), embeddings `nomic-embed-text`. Set in `%APPDATA%\inferni-token-saver\config.toml`.
- Hooks live in `%USERPROFILE%\.claude\settings.json`; on Windows use full paths with forward slashes or the hook silently never runs.
- Texts under 1,500 tokens are returned whole, not summarised.
- Release: bump version + CHANGELOG, commit, push. Real usage log: `usage_log.jsonl`.
