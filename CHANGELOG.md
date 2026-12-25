# Changelog

## 0.24.1 (2026-12-25)

- The browser repeats its list of tabs after every action. When the list has not changed, Claude now gets
  `Tab Context: unchanged.` instead.

## 0.24.0 (2026-12-25)

- New: `--cost` shows what your Claude Code chats really cost, the last 7 days next to the 7 before: per chat and per
  reply, by model, and how much went on the chat start, the browser and other tools. Every token is weighted by
  Anthropic's API price, because a written token costs far more than one re-read from the cache.

## 0.23.3 (2026-12-24)

- A warning at the start of a chat when your `ai_map` file is nearly too long (over 10,800 of 12,000 characters). Before,
  the end was cut off without a word. When it is cut, Inferni AI is now told that the rest is missing.

## 0.23.2 (2026-12-24)

- Chats start smaller: the server's instructions are about half as long, and the start hook leaves out rules your own
  `~/.claude/CLAUDE.md` already has ("result first" for short answers, `ask_ai` for the reading rules).

## 0.23.1 (2026-12-24)

- `check_log` says where in your own code an error happened and which error started it (`own_code`, `started_with`).
  Before, an error during another error lost both, so "VNC server not reachable" never showed.
- Such an error now counts once instead of twice, header lines above a traceback are not errors of their own, and
  error names that don't end in Error (`ConnectTimeout`) are recognised.
- The explanation starts with the errors that happened most often.

## 0.23.0 (2026-12-24)
- New setting `ai_map`: a short text file of your own about your devices and services. Inferni AI's chat always has it in front of it. Before, a question with a word like "working" got the live list first and was answered from that alone, so one computer with two names counted as two.

## 0.22.1 (2026-12-24)
- PROJECTS.md no longer shows old git facts. Branch, uncommitted files and last commit were only collected by a full scan, which nothing ran by itself. Now they are refreshed at every read, also at the start of a chat.

## 0.22.0 (2026-12-24)
- **`--stop-hook`** (Claude Code Stop): when project files were changed and nothing was saved to the notes since, Claude is asked once to save it before it stops. `notes_files` in the config names your own notes files, `unsaved_check = false` turns it off. It does not see changes made by shell commands or subagents.

## 0.21.0 (2026-12-23)
- Inferni AI's chat sees the catch in everyday questions more often. It told the owner to walk to the car wash, without the car. For "should I", "good idea?" and "walk or drive" it now first works out in private what must be there; riddles are thought through. Those answers take about 10 to 20 seconds instead of 2. New check: `evals/sense.py`.
- New rules for code: go through every point of the request, and in games let movement and timers go by time, in pixels per second.

## 0.20.1 (2026-12-23)
- Inferni AI works out an age exactly, to the second and with the time zone of the place of birth. When the year is missing it asks for it instead of making one up. It no longer ends with an empty answer.

## 0.20.0 (2026-12-23)
- Inferni AI's chat works out sums, dates and counts with exact tools instead of in its head (it said 8 days until Christmas on 23 December). New rules: it checks again when you say it is wrong and does not agree just to please, says when it is not sure, and uses UK English and dates. `ask_ai` is unchanged. `evals/sane.py` asks the real model.

## 0.19.3 (2026-12-23)
- One local AI job at a time, over all chats, hooks and Inferni AI together. Jobs sent at the same moment now wait for each other, so the graphics card never gets several of them at once. A hook that would wait too long gives up in its own time, as before.

## 0.19.2 (2026-12-23)
- Moving to a new chat is one click in the Claude desktop app: when a chat is nearly full (or has cost a lot), Claude saves the handoff and puts up a card "Continue: ...". The new chat loads the handoff and archives the old chat. Without such cards Claude asks you to start a new chat, as before.

## 0.19.1 (2026-12-23)
- Inferni AI and `find_anything` now also know the notes made in chats without a project folder, and show a note that is reachable through two folders only once.
- Fixed: a summary could end in hundreds of line numbers when the local model got stuck. At most 5 are kept for each point.

## 0.19.0 (2026-12-23)
- Browser screenshots cost less: the same picture again becomes one line of text, and full-size ones are made smaller (`screenshot_width`, default 1100). Zooms and calls that set `scale` are left alone. Add `computer|browser_batch` to the PostToolUse matcher (see the README).
- The count of files read by hand after `ask_ai` now also says which questions those were (`token_savings`), so weak answers can be found.
- Fixed: on Windows the hooks read their input in the wrong encoding, so a shrunk output showed `•` and `→` as garbage.

## 0.18.0 (2026-12-23)
- Search looks for words as well as meaning and joins the two, in `find_code`, `find_anything` and `ask_ai`. It finds the right file first more often (`evals/search_quality.py`; figures in the README).
- Default embedding model is now `embeddinggemma-2`: run `ollama pull embeddinggemma-2`. Without an embedding model search still works, by words. The first search indexes everything again, in a new file (`search.db`); `knowledge.db` is no longer used and can be deleted.
- Long pieces of text are indexed whole (they were cut at 2,000 characters), and projects over 4,000 pieces are searched by words for the rest instead of being cut off.
- **`find_docs`** and **`--manuals`**: library manuals kept on your computer, also used by Inferni AI. Setting `manuals` adds your own.
- **`check_code`**: mistakes (ruff, `node --check`) and leaked secrets (gitleaks) in changed files. **`find_structure`**: code by its shape (ast-grep).
- `ask_ai` reads whole search results instead of the first 1,300 characters.

## 0.17.0 (2026-12-23)
- `ask_ai`: a question about several projects ("what is each project?", or two or more names) first reads the start of each one's README, so none is left out.
- `ask_ai`: follows calls. A function named in the question is read together with the functions it calls, two steps deep. An answer that says "no" about a function is checked once in the same way.
- The search database drops project folders that no longer exist. A folder on a drive that is not plugged in stays.
- **`--repo-check`**: per project, uncommitted and unpushed work, merged branches left over, and files, ports and settings that README.md or CLAUDE.md still names but the project no longer has. Read only.
- **`--missing-repos`**: your GitHub repos that have no folder in the workspace (needs GitHub's `gh`).

## 0.16.2 (2026-12-23)
- `--chat --listen ADDRESS`: waits when the PC does not have that address yet (Tailscale still starting after sign-in), instead of stopping.

## 0.16.1 (2026-12-22)
- Pictures in the chat: the model says so when it is not sure which game, place or product it sees, instead of naming one as a fact. **`picture_games`**: the games your pictures are mostly from, which it compares with first.

## 0.16.0 (2026-12-22)
- **Inferni AI's chat can look online** (`web_search`, off by default, `search` extra): it searches the web and reads the pages. It opens only addresses its search gave or the owner typed, never the home network.
- **Live status** (`status_url`): it can say what is running or down now, from a JSON page of your own.
- **Pictures** in the chat: up to 3 PNG or JPEG pictures, for a model that can see.
- **`owner_name`**: the chat knows who it is talking to.
- `ask_ai` stays as it was: projects only, nothing online.

## 0.15.0 (2026-12-22)
- `ask_ai` remembers its answers: the same question on the same day comes back at once, as long as its look-ups (search, files, handoffs, git) still give the same. Any change there means a fresh answer.
- `token_savings` and `--savings` show whether `ask_ai` saves the reading: how many questions were still followed by reading files by hand, and how many lines.

## 0.14.0 (2026-12-22)
- **`ask_ai`**: Claude asks one question, the local model searches and reads the projects, handoffs, notes and git log by itself, and gives a short checked answer with its places and the exact lines. None of the searching lands in the chat. Also in a terminal: `inferni-token-saver --ask "question"`.
- **`--chat`**: the same assistant as a chat for a web page of your own, for when Claude's usage has run out. Read only; port 8783, this PC only unless `--listen` and `--allow` name one other computer.
- **`--limit-hook`** (Claude Code StopFailure, `rate_limit`): when Claude's usage runs out, the chat's handoff is saved and a Windows notification says so once. `ai_page` in the config adds your page's address to it.
- A `config.toml` in the data folder goes before the one in the settings folder, so Windows tasks see it too.
- What the assistant reads: only files the search database covers. Secrets, keys, and network and mail addresses are taken out first.

## 0.13.0 (2026-12-22)
- `find_code` and the lessons use `embeddinggemma` (right answer first in 10 of 12 test questions, `nomic-embed-text` 8). Run `ollama pull embeddinggemma`, or keep the old one with `embed_model = "nomic-embed-text"`.
- **`find_anything`**: search all projects, handoffs, memory notes and rules at once.
- One local database, `knowledge.db`, instead of a big file per project. It holds places and vectors, never the text. `--index` fills it; searches keep it up to date. Files that git ignores are left out. The old `index` folder is no longer used.
- Questions and texts get the prefixes the embedding model was trained with. Each project's index is rebuilt once, at its next search.
- Saved lessons are embedded again after a change of embedding model.

## 0.12.0 (2026-12-15)
- Read guard: after 200 lines read by hand, bigger reads are turned down until the local model is asked (`summarize_file` and friends). Repeating the call does not get past it; up to 40 lines always pass. `read_lines` now follows the same rules as Read (it was a way around them). The hook's matcher needs `mcp__inferni-token-saver__.*`.
- repo_map counts only the files on the map as saved, not the whole project (two uses had claimed 829,000 tokens).
- Local answers no longer repeat the same line over and over.

## 0.11.1 (2026-12-15)

- **Fix:** projects in a workspace that is a link (junction) to another drive were refused by every tool. The
  workspace's real folder is now allowed when the link is inside an allowed folder.
- **Read guard:** also turns down big ranges (`Read` with a limit over `read_guard_lines`) and shell commands
  whose `cat`, `sed -n`, `head` and `tail` parts print more than that. Repeating the call still lets it through.
- **Reading rules** are given to Claude at the start of every chat.

## 0.11.0 (2026-12-11)

- **Documents:** `summarize_file` and `summarize_url` read PDFs, Word, PowerPoint, Excel, OpenDocument, EPUB and
  saved web pages. Scanned PDF pages are read by the vision model (`scan_max_pages`). Extras: `[docs]`.
- **Pictures:** new `describe_image`; pictures at a web address work too. `vision_model` setting.
- **Web:** pages are cut to their main text with trafilatura (`clean_web`, extra `[web]`); pages that need
  JavaScript open in a hidden Edge/Chrome (`render_js`, extra `[js]`).
- **Read guard:** points PDFs, Office files and big pictures to the local model first (`doc_guard`).
- **repo_map:** ranked map of a project's most-used functions within a token budget.
- **delegate:** the local model does a mechanical job on files or a page.
- **write_code** on a coding model (`code_model`), with **record_lesson**: corrections are saved and fed back
  into later coding jobs.
- **Screenshots** can reach Claude as text (`describe_screenshots`, off by default).

- find_code: a short leftover at the end of a file (under 10 lines) joins the chunk before it, so a 1-line piece
  no longer ranks first. Old indexes are rebuilt once.
- With `model = "auto"`, the main model no longer picks the small `fast_model` just because it was pulled last.

## 0.10.0 (2026-12-09)

More work for the local model, so Claude reads less. Every hook helper has a short time limit and falls back to
the old behaviour, and anything the local model writes is marked as its own with the exact lines kept beside it.

- **Gist on cut output** (`smart_squash`): the squasher puts the local model's 3-line reading (and likely cause
  and fix on failures) on top of cut command output.
- **`ask_output`**: ask about a parked (cut) output instead of reading it.
- **Answer cache** (`cache_days`): the same question about unchanged text is answered from disk.
- **`find_code`**: search a project by meaning with a local embedding model (`embed_model`, default
  `nomic-embed-text`); incremental index per project.
- **Read guard map** (`llm_outline`): big files with no code outline get a local-model section map, cached.
- **`review_diff`**: local pre-check of a git diff for likely bugs, checked against the diff.
- **`draft`**: local first drafts of commit messages, docstrings, test stubs and README text.
- **Handoff writer** (`llm_handoff`): automatic handoffs open with the local model's summary and next steps.
- **`fast_model`**: a smaller model for the quick hook jobs.

## 0.9.0 (2026-12-09)

Everything below works on its own through Claude Code hooks: nobody has to remember to use it.

- **Output squasher** (`--post-tool`, PostToolUse): tidies noisy Bash, PowerShell and browser output (colours,
  progress bars, pip/npm/git noise, repeated lines) and parks anything still big in a file, giving Claude the
  start, end, error lines and the path. Running the same command again shows it in full.
- **Read guard: diffs and outlines.** Re-reading a file after a small change gives only the diff; turning down a
  big file comes with its outline (classes, functions, headings and line numbers).
- **Short answers and CLAUDE.md check** at chat start (`terse`).
- **Automatic handoffs** before a summary (`--compact-hook`, PreCompact) and at the end (`--end-hook`, SessionEnd).
- **Real usage log**: each chat's real token use is logged at the end and shown by `token_savings` / `--savings`.
- **Project memory.** Set `workspace` in the config and the server keeps a `PROJECTS.md` there listing every
  project with its description, git state, recent edits, status, current state and next steps. New tools
  `project_memory` and `update_project`; hooks `--project-hook` (PostToolUse) and `--session-hook` (SessionStart)
  keep it fresh and load it into new chats; `--scan-projects` rebuilds it.

## 0.8.0 (2026-12-06)

- **Claude Desktop chats.** Without hooks, the server now estimates how full a chat is from its own tool results
  and adds `new_chat_due` at `new_chat_at_percent` of `context_window` (then every 10%), asking Claude to save a
  handoff and suggest a fresh chat. Skipped in Claude Code (the hook knows the real figure); switch off with
  `approx_context_reminder = false`. A saved handoff no longer resets the estimate, a long pause does.
- **Nudges toward cheaper tools:** `read_lines` for 300+ lines and `search_files` with 40+ matches add a `hint`.
- **Tool list about 30% smaller than 0.6.0** (about 1,800 tokens loaded on every reply): the auto-generated
  `title` labels are removed from every parameter schema.
- `read_lines` no longer claims a saving (a ranged Read costs the same); it only counts as a use.
- README: a "Claude Desktop chats" section with ready-made Project instructions.

## 0.7.0 (2026-12-06)

- **Savings are counted honestly.** Asking about the same source again within an hour counts the use but saves
  0 (results show `"repeat": true`); `search_files` is measured against a bounded read (4,000 tokens per hit
  file) instead of the whole file. README now explains how savings are counted and what to expect.
- **Savings counter no longer loses counts** when tool calls run at the same time or several servers share the
  file (lock inside the process plus a lock file).
- **Smaller summaries threshold:** texts under 1,500 tokens (was 3,000) come back whole; larger ones are
  summarised and checked. Mid-size files, project overviews and diffs now actually save tokens.
- `search_files` with `context` merges overlapping blocks (no repeated lines; merged blocks carry `lines`).
- Checked answers: no repeated evidence lines, no stray space before punctuation.
- Tool descriptions and server instructions are about 20% shorter (about 2,100 tokens loaded each turn).

## 0.6.0 (2026-12-06)

- **Read guard.** A Claude Code PreToolUse hook, `inferni-token-saver --read-guard`, turns down reading a big
  file whole (`read_guard_lines`, default 200), re-reading an unchanged file in the same chat, and page text with
  no limit or over `page_text_max_chars` (default 8000). Repeating a call gets it anyway; any guard problem lets
  the call through. `read_guard = false` turns it off.
- **Whole-chat usage report.** `inferni-token-saver --usage [transcript]` shows tokens processed across a whole
  Claude Code chat, the average and peak context, which tools filled it, and what the read guard turned down.

## 0.5.0 (2026-12-06)

- **New chat only at 85% context.** Claude no longer suggests a fresh chat because a chat is long or a task is
  done. A new Claude Code hook, `inferni-token-saver --context-hook`, reads how full the context really is from
  the chat transcript and, at 85% or more, asks Claude to save a handoff and suggest a fresh chat.
  Settings: `context_window` (default 200000), `new_chat_at_percent` (default 85).
- Handoffs are still saved automatically when work is finished or `handoff_due` arrives, but that no longer
  comes with a new-chat suggestion. The "about 20 messages" rule is gone.

## 0.4.0 (2026-12-05)

- **Automatic handoffs.** Claude is asked to save a handoff by itself when a piece of work is finished or the
  chat has grown long, and to offer the matching note when a new chat picks up earlier work. Saving under the
  same title within a week updates that note instead of adding another; the newest 50 notes are kept, and
  "latest" means the most recently updated.
- **Handoff reminders.** After 25 tool calls or about 30,000 tokens of results since the last handoff, results
  include `handoff_due` (then again at twice that). A pause of over 30 minutes starts the count again.
  Settings: `auto_handoff`, `handoff_after_calls`, `handoff_after_tokens`.
- README: measured Ollama tuning on a 16 GB card (defaults and a 32k context are the best balance).
- `evals/run_evals.py --context` to measure other context sizes.

## 0.3.0 (2026-12-05)

Fewer wrong answers, at a fixed small cost.

- **Answers are checked before Claude sees them.** The local model cites line numbers for every point. Each
  point is checked against those lines (its key words must be there, and names, versions and identifiers it
  mentions must exist in the text), then the model judges it again seeing only that evidence. Points that pass
  come with the real lines as `evidence`; points that don't are listed apart under `unverified` with the reason.
  Guesses ("Likely: …") about things the text never mentions are always removed, along with advice that rests
  on them. Results include a `check` tally.
- **A cost/saving limit:** texts under 3,000 tokens come back whole; above that, a result costs at most 15% of
  reading the whole text and never more than 1,500 tokens (25% / 2,500 in careful mode). All configurable:
  `return_whole_below`, `max_share`, `max_result_tokens`, `check_answers`.
- **Reads the relevant parts first:** a question about a text too long for one pass reads the stretches that
  match the question (plus the top of the file) instead of every part.
- **Careful mode:** debugging and exact-detail questions automatically get more checking and more real lines;
  the summarising tools take `careful` to choose.
- If nothing in an answer holds up, Claude gets the exact lines that match the question instead.
- `check_log` explanations are checked the same way, and a question brings in the log lines it's about.
- `summarize_project` names the project's main features, commands or tools.
- The local model now answers with temperature 0: the same question gets the same answer.
- Fixed: long files with many short lines could overflow the model's context.
- **Test set:** `evals/` has 20 questions with known answers about real files and a script that scores
  correctness, tokens and time against the real local model.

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
