# Branch changes: local models read documents, pictures and the web, and write code

Branch `claude/project-thread-biftm5`. Not merged into main. For review. All tests pass and ruff finds no problems in the new code.

## Before you set it up or test it

1. **Models:** Ollama keeps its models in `E:\Ollama\models`, because the `OLLAMA_MODELS` setting already points there. Check that every model has been moved there before testing, then restart Ollama. C: had 29 GB free on 2026-12-11.
2. **Coding model:** not downloaded yet, waiting for your OK. Then run `ollama pull qwen2.5-coder:14b` (about 9 GB, goes to E:) and add `code_model = "qwen2.5-coder:14b"` to `config.toml`. Until then, `write_code` uses the main model.
3. **Libraries:** `.venv\Scripts\pip install -e ".[all]"`, which covers the docs, web and js extras. The dev venv already has them.
4. **Hooks (optional):** to turn screenshots into text, set `describe_screenshots = true` and add `|mcp__.*__computer|mcp__.*__.*screenshot` to the PostToolUse matcher in `%USERPROFILE%\.claude\settings.json`.

## Model choice

Each job goes to its own model, all set in `config.toml`, so no model manager is needed. Ollama loads whichever model is needed by itself.

| Setting | Job | Yours |
|---|---|---|
| `model` | summaries, delegate | gemma4:12b |
| `fast_model` | hooks, gists | gemma3:1b |
| `vision_model` | pictures, scanned pages, screenshots | empty = main model (gemma4 can see) |
| `code_model` | write_code | empty, so the main model for now |
| `embed_model` | find_code, lessons | nomic-embed-text |

## New tools

| Tool | What it does |
|---|---|
| `summarize_file` / `summarize_url` | Now also read PDFs, Word, PowerPoint, Excel, OpenDocument, EPUB, saved `.html` pages and pictures. Scanned PDF pages are read by the vision model. |
| `describe_image` | The vision model describes a picture or answers a question about it (about 150 tokens instead of up to 1,600). |
| `repo_map` | Ranked map of a project's most-used functions and classes with line numbers, within a token budget. Works like Aider's repo-map, using Python's ast and patterns instead of tree-sitter, so no new library. |
| `delegate` | The local model does a mechanical job on files or a page: extract, list, classify, convert, translate. |
| `write_code` | The coding model writes routine code. It also gets the project's CLAUDE.md rules and the closest past lessons. |
| `record_lesson` | After Claude fixes `write_code` output, it saves what was wrong and what is right. Lessons are stored in `lessons.jsonl` and matched by meaning with nomic-embed-text. |

## Changes by file

| File | Change |
|---|---|
| `extract.py` (new) | Documents to text. PDFs use pypdfium2, and scanned pages are drawn as pictures for the vision model. Office files use MarkItDown, or the zip file directly if MarkItDown is missing. Also finds picture sizes and estimates their token cost. |
| `repomap.py` (new) | The repo map: definitions, a links graph between files, and PageRank tilted towards your question and focus files. |
| `lessons.py` (new) | The lessons memory for the coding model. |
| `web.py` | `fetch()` now handles documents and pictures. `main_text()` uses trafilatura. `render_html()` opens JavaScript pages in a hidden Edge or Chrome (tested live) and blocks your own network unless allowed. |
| `model.py` | `chat()` can send pictures, to Ollama and to LM Studio. New `vision_model()` and `code_model()`. On "auto", the fast and coding models are never picked as the main model. |
| `config.py` | New settings: `vision_model`, `code_model`, `clean_web`, `render_js`, `scan_max_pages`, `doc_guard`, `describe_screenshots`, `screenshot_seconds`. |
| `guard.py`, `__main__.py` | The read guard points PDFs, Office files and pictures over about 400 tokens to the local model first. Repeating the call reads the file anyway. |
| `squash.py`, `__main__.py` | Screenshots can be turned into text (`describe_screenshots`). It is off by default, because Claude can't click accurately from a description. If the model is slow or down, the real picture is kept. |
| `server.py` | The new tools, caching of picture and scan answers, and updated instructions for Claude. |
| `pyproject.toml`, `CHANGELOG.md` | New extras `[docs]`, `[web]`, `[js]` and `[all]`, and changelog entries. |
| `tests/test_documents.py` (new) | 17 tests covering all of the above. |

## Not done yet

- Version number. It gets bumped when you release (per CLAUDE.md).
- README section for the new tools.
- Live tests with Ollama running: scanned PDFs, pictures, and write_code with the coding model. The tests use a fake model.
