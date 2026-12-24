# Inferni Token Saver

MCP server + Claude Code hooks that cut token use (read guard, output squasher, local-model summaries, handoffs, PROJECTS.md). Public repo.

- Install: `.venv\Scripts\pip install -e .`. Tests: `.venv\Scripts\pytest`. Lint: `.venv\Scripts\ruff check src tests`.
- Code in `src/inferni_token_saver/` (e.g. `guard.py` read guard, `squash.py` output squasher, `model.py` local LLM, `semantic.py` find_code). `evals/`: quality checks. `assistant.py`: Inferni AI (`ask_ai`, `--ask`), `chatserver.py`: its chat (`--chat`) behind `/ai` in Inferni Fleet Manager; on the main PC the Windows task "Inferni AI chat" runs it. Restart that task after a change. `sums.py`: its exact sums, dates and counts (test with `evals/sane.py`; everyday questions with a catch: `evals/sense.py`). `oneatatime.py`: the queue for the local model; every new call to it must go through it. `calls.py`: follows a function to what it calls. `manuals.py`: library manuals (`find_docs`, `--manuals`). `checks.py`: `check_code`, `find_structure`. `unsaved.py`: the Stop hook that asks Claude once to save changes that never reached the notes (`notes_files`, `unsaved_check`). Search settings: measure a change with `evals/search_quality.py`. `repocheck.py`: `--repo-check` and `--missing-repos` (read only).
- Local models via Ollama: `gemma4:12b` for everything (`gemma3:1b` was too small), embeddings `embeddinggemma-2`. Set in `~/.inferni-token-saver/config.toml`.
- Hooks live in `%USERPROFILE%\.claude\settings.json`; on Windows use full paths with forward slashes or the hook silently never runs.
- Texts under 1,500 tokens are returned whole, not summarised.
- Release: bump version + CHANGELOG, commit, push. Real usage log: `usage_log.jsonl`.
