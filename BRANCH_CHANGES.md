# Branch changes: documents, pictures and web pages read locally

Branch `claude/project-thread-biftm5`. Not merged into main. For review.

## Before you set it up or test it

1. **Models:** Ollama keeps its models in `E:\Ollama\models`, because the `OLLAMA_MODELS` setting already points there. Check that every model has been moved there before testing, then restart Ollama. C: had 29 GB free on 2026-12-11.
2. **Libraries:** `.venv\Scripts\pip install "markitdown[pdf,docx,pptx,xlsx]" pypdfium2 trafilatura`. These are not in `pyproject.toml` yet.
3. **JavaScript pages (optional):** `.venv\Scripts\pip install playwright`. It uses Edge or Chrome, which are already installed.
4. **Coding model:** not downloaded yet, waiting for your OK (`ollama pull qwen2.5-coder:14b`).

## What changed

| File | Change |
|---|---|
| `extract.py` (new) | Turns documents into text. PDFs use pypdfium2. Scanned pages are drawn as pictures and read by the vision model (gemma4), up to `scan_max_pages` pages. Word, PowerPoint and Excel use MarkItDown, or the zip file directly if MarkItDown is missing. Also reads OpenDocument, EPUB, saved `.html` pages and picture sizes. |
| `web.py` | `fetch()` now accepts PDFs, Office files and pictures at a web address. `main_text()` uses trafilatura to keep only the article and drop menus, adverts and footers. `render_html()` opens pages that need JavaScript in a hidden Edge or Chrome, and blocks your own network unless allowed. |
| `model.py` | `chat()` can send pictures, to Ollama and to LM Studio. New `vision_model()` and `code_model()`. On "auto", the fast and coding models are never chosen as the main model. |
| `config.py` | New settings: `vision_model`, `code_model`, `clean_web`, `render_js`, `scan_max_pages`, `doc_guard`, `describe_screenshots`, `screenshot_seconds`. |
| `server.py` | `summarize_file` and `summarize_url` now read documents and pictures. New tool `describe_image`. Scanned-page and picture answers are cached. Claude's instructions now mention the new tools. |
| `tests/test_documents.py` (new) | 12 tests: PDFs, scanned pages, Office files, picture sizes, trafilatura, fetching by web address, and the tools. |

## Model choice

Each job goes to its own model, all set in `config.toml`, so no model manager is needed:
- `model`: summaries
- `fast_model`: hooks
- `vision_model`: pictures and scans
- `code_model`: code writing
- `embed_model`: search

If one is left empty, the main model does that job.

## Not built yet

- Read guard pointing PDFs and pictures to `summarize_file`. The `doc_guard` setting exists but does nothing yet.
- Ranked code map (`repo_map`).
- Turning screenshots into text. The settings exist but are not wired in yet.
- `delegate` tool for easy jobs.
- `write_code` on the coding model, plus a memory of past mistakes and fixes.
- README, CHANGELOG and version bump.
