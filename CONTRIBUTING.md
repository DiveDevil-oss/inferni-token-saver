# Contributing

Thanks for helping. Ideas and questions are welcome on the [Inferni Discord](https://discord.gg/WW8snzSW68).

1. Fork and clone, then `python -m venv .venv` and `.venv\Scripts\pip install -e ".[dev]"`.
2. Make your change with a test in `tests/`.
3. Run `pytest` and `ruff check src tests`; both must pass.
4. Open a pull request saying what changed and why.

Guidelines:

- Tools stay read-only; anything that writes must only write inside the data folder.
- File and page text must go through `files.redact` before it reaches the AI or the local model.
- stdout belongs to the MCP protocol: diagnostics go to stderr via `config.log`.
