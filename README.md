# Inferni Token Saver

**Make your Claude usage go further: keep big files and web pages out of the chat, and let a free local model on your own PC do the heavy reading.**

[![Discord](https://img.shields.io/badge/Discord-Join%20Inferni-5865F2?logo=discord&logoColor=white)](https://discord.gg/WW8snzSW68)
[![Website](https://img.shields.io/badge/website-infernicantavit.com-ff6a00)](https://infernicantavit.com)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)
![MCP](https://img.shields.io/badge/MCP-server-8A2BE2)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

Inferni Token Saver is a free, open-source [Model Context Protocol](https://modelcontextprotocol.io) server made
by [Inferni](https://infernicantavit.com) for hobbyists who use Claude (including the free plan) and want their
usage to last longer.

Every message you send makes Claude re-read the whole conversation, including every file and page it has
read so far. One big log or source file can cost tens of thousands of tokens, and it keeps costing on every
message after. Inferni Token Saver gives Claude cheaper ways to get the same answer:

- **Search instead of read:** find the lines that matter in a file or a whole folder.
- **Read a part:** just the lines needed, with line numbers.
- **Let a free local model read it:** [Ollama](https://ollama.com) or [LM Studio](https://lmstudio.ai) on your PC
  reads the big file or web page and Claude gets a short answer.
- **Start fresh without losing your place:** save a handoff note from a long chat, load it in a new one.
- **See what it saved:** a running tally of tokens kept out of your chats.

## Real results

Measured on an RTX 5060 Ti (16 GB) with `gemma4:12b` in Ollama, on version 0.7.0:

| Job | Claude would have read | Claude read instead | Time |
|---|---|---|---|
| Question about a 1,000-line Python file ("how are start/stop requests handled?") | ~12,600 tokens | ~340 | 26 s |
| Which version and components are in a 6,300-line JavaScript library | ~53,600 tokens | ~300 | 36 s (read in 3 parts) |
| Overview of a project (README and config files) | ~3,700 tokens | ~680 | 23 s |
| Find two command handlers in a 33-file project (`search_files`) | ~3,200 tokens (the matching files, read whole) | ~110 | 0.1 s |

The "read instead" figures include the checked answer and its cited lines (older versions of this table showed
smaller numbers from before answers were checked). All four answers were checked against the files and were
correct. The first summary after the model has been idle takes longer (up to a minute or so) while the model
loads onto the graphics card.

### How answers are checked

A small local model can get things wrong, and Claude can't tell when it only sees the summary. So every
answer is checked on your PC before Claude sees it:

1. The local model cites line numbers for each point it makes.
2. Each point is checked against those lines: its key words must be there, and any name, version or identifier
   it mentions must exist in the text.
3. The model judges each point again, this time seeing only that point's evidence lines.

Claude gets the points that pass, with the **real lines** behind them, so it sees evidence rather than the
model's word. Points that don't pass are listed apart, under `unverified`, with the reason. Guesses about
things the text never mentions (such as "probably a firewall" for a log that doesn't mention one) are always
removed, along with any advice that rests on them. If nothing in an answer holds up, Claude gets the exact lines
that match the question instead.

**The cost/saving limit:** texts under 1,500 tokens come back whole, since a summary isn't worth the risk.
Above that, a result costs at most 15% of reading the whole text, and never more than 1,500 tokens.
Debugging and exact-detail questions get **careful mode**: more checking and more real lines (up to 25% or
2,500 tokens). The checking itself runs on your PC, so it costs a few seconds, not Claude usage.

Measured on 20 questions with known answers about real code, logs and libraries (`evals/`, RTX 5060 Ti,
`gemma4:12b`):

| | Correct | Claude read (all 20) | Saved | Time (all 20) |
|---|---|---|---|---|
| 0.2.0 (summaries unchecked) | 18 / 20 | 5,400 tokens | 98% | 258 s |
| 0.3.0 (checked, with evidence) | **20 / 20** | 9,000 tokens | 97% | 275 s |
| 0.7.0 (re-run, same 20 questions) | **20 / 20** | 9,265 tokens | 97% | 556 s |
| 0.23.0 (re-run, 24 December 2026) | 19 / 20 | 9,658 tokens | 97% | 328 s |

The files would have cost about 320,000 tokens to read in full; they have grown since, to about 381,000 in the
0.23.0 run. Its one miss: the summary of a long log left out a VNC problem.
0.23.1 fixes that: the two log questions were asked again three times each, all correct. The 0.7.0 run took longer, mostly from one
overview question that took almost three minutes. In the 0.3.0 run, of 116 points the model made, 8 were set
apart as unverified, including a wrong "firewall" guess that 0.2.0 passed straight to Claude.

**When it helps:** working with logs, code, documents and web pages, or long chats you can hand off.
**When it doesn't:** ordinary back-and-forth chat. Short files are returned whole, because a summary
wouldn't be cheaper.

---

## Contents

- [Tools](#tools)
  - [Automatic handoffs](#automatic-handoffs)
  - [Read guard](#read-guard-claude-code) and [output squasher](#output-squasher-claude-code) for Claude Code
  - [Inferni AI: when Claude's usage has run out](#inferni-ai-when-claudes-usage-has-run-out)
  - [How savings are counted](#how-savings-are-counted-and-what-to-expect)
  - [Project memory](#project-memory)
- [Install](#install)
- [Set up a local model](#set-up-a-local-model)
- [Add it to your AI app](#add-it-to-your-ai-app)
- [Config file](#config-file)
- [Tips for getting the most out of your usage](#tips-for-getting-the-most-out-of-your-usage)
- [Safety](#safety)
- [Development](#development)

## Tools

| Tool | What it does | Needs a local model? |
|---|---|---|
| `file_info` | Size, lines and token cost of a file or folder, with advice on how to read it | No |
| `search_files` | Matching lines (with line numbers) from a file or a whole folder | No |
| `read_lines` | Part of a file, up to 400 lines at a time | No |
| `list_folder` | Files in a folder with sizes (skips `.git`, `node_modules`, venvs) | No |
| `summarize_file` | Local model reads a file and answers a question or summarises it | Yes |
| `summarize_url` | Local model reads a web page and answers a question or summarises it | Yes |
| `save_handoff` / `list_handoffs` / `load_handoff` | Carry a long chat's progress into a fresh chat | No |
| `check_log` | Errors in a log grouped by type, where in your code they happened, the latest traceback, and the likely cause and fix | Optional (for the explanation) |
| `summarize_project` | Overview of a project folder from its README, config and entry points | Yes |
| `ask_ai` | Answers a question about your projects: the local model does the searching and reading itself | Yes |
| `summarize_changes` | What changed recently in a git project, including uncommitted work | Yes |
| `token_savings` | Savings summary (today, last 7 days, all time, by tool and day) and local model status | No |
| `find_code` | Search a project by meaning ("where is the guard re-pointed?"): files and line ranges to read | Yes (embedding model) |
| `find_anything` | The same search over every project, handoff and memory note at once | Yes (embedding model) |
| `ask_output` | Ask a question about a command output the squasher cut and parked | Yes |
| `review_diff` | Local pre-check of a git diff for likely bugs, checked against the diff lines | Yes |
| `draft` | First draft of a commit message, docstring, test stub or README text, for Claude to check | Yes |
| `repo_map` | Ranked map of a project's most-used functions and classes, within a token budget | No |
| `describe_image` | Local vision model describes a picture or screenshot (file or web address) | Yes (vision model) |
| `find_docs` | Exact text from library manuals kept on your computer | No (better with an embedding model) |
| `check_code` | Real mistakes and leaked secrets in the files you changed | No |
| `find_structure` | Finds code by its shape, e.g. every `run($$$, shell=True)` | No |
| `delegate` | Local model does a mechanical job on files or a page: extract, list, classify, convert, translate | Yes |
| `write_code` | Local coding model writes a function, test or boilerplate for Claude to review | Yes (`code_model`) |
| `record_lesson` | Saves a correction to the coding model's work; lessons are fed into later `write_code` jobs | No |
| `project_memory` / `update_project` | Status, current state and next steps of all your projects (needs `workspace`, see [Project memory](#project-memory)) | No |

Answers from the local model are cached by the exact text and question (`cache_days`, default 7): asking the same
thing about an unchanged file, page or diff again costs nothing and takes no time. `find_anything` asks the
same question as `find_code` of every project, handoff and memory note at once.

**How search works.** It looks for the meaning and for the words, and joins the two. Meaning needs an embedding model:
`ollama pull embeddinggemma-2` (or set `embed_model`); without one it still finds words. The index is one local
database, secrets are blanked before anything goes in, and only changed files are indexed again. Install the `[fast]`
extra (numpy) for quicker search. Measured on 111 questions about real projects that were not used for tuning
(`evals/search_quality.py`; the final weights were picked with these results in view):

| | Right file first: commit subjects | plain questions |
|---|---|---|
| 0.17 (meaning only, `embeddinggemma`) | 46% | 68% |
| 0.18 (both, `embeddinggemma-2`) | 58% | 85% |

**Library manuals.** `python -m inferni_token_saver --manuals` keeps the manuals of discord.js, discord.py, Express,
FastAPI, Node, Python, PowerShell and Ollama on your computer, and `find_docs` searches them. It needs git. Add your
own: `manuals = ["pytest = pytest-dev/pytest main doc/en"]` (name, repo, branch or tag, folder).

**Checks without a model** (`[check]` extra; [gitleaks](https://github.com/gitleaks/gitleaks) and Node separately):
`check_code` finds mistakes and leaked secrets in changed files, `find_structure` finds code by its shape. A tool that
isn't installed is named in the result.

`summarize_file` and `summarize_url` also read PDFs, Word, PowerPoint, Excel, OpenDocument, EPUB and saved
pages (install the `[docs]` extra). Scanned pages and pictures go to `vision_model` ("" = the main model;
gemma4 can see). `write_code` uses `code_model` ("" = the main model).

Without a local model the search, read, log and handoff tools still work, so it's useful on any PC.

### Automatic handoffs

Long chats are the biggest hidden cost: every message re-reads the whole conversation. Inferni Token Saver
asks Claude to keep a handoff note up to date by itself, so starting a fresh chat never loses your place:

- Claude saves a handoff **without being asked** when a piece of work is finished, and tells you in one line.
  Saving a handoff doesn't mean you need a new chat.
- Saving again under the same title **updates the same note**, so each piece of work has one current handoff
  instead of a pile of old ones. The newest 50 notes are kept.
- Claude can't see how long a chat is from inside a tool, so the token saver counts instead: after 25 tool calls
  or about 30,000 tokens of results since the last handoff, results include a reminder (`handoff_due`). A
  pause of over 30 minutes starts the count again, since that's usually a new chat.
- In a new chat, say *"continue from my handoff"*, or just carry on with the same work and Claude offers to
  load the matching note.

Switch it off with `auto_handoff = false`, or change when reminders come with `handoff_after_calls` and
`handoff_after_tokens` in the config file.

### New-chat reminder (Claude Code)

Claude suggests continuing in a fresh chat **only once the context is 85% full**, not just because a chat is
long or a task is done. A tool can't see the chat, so this uses a Claude Code hook: before each message it reads
how many tokens Claude's latest reply used (from the chat transcript) and, at 85% or more, tells Claude to save
a handoff and offer the move to a new chat. Below that it does nothing and costs nothing.

In the Claude desktop app the move is **one click**: Claude puts up a card "Continue: ...". Click it and a new chat
opens, loads the handoff, says what is next and archives the old chat (you can bring it back from the Archived
list). Where Claude can't make that card, it asks you to start a new chat and say *"continue from my handoff"*.

It also watches what the chat **costs**: every reply re-reads the whole chat, so a long chat with many tool calls
can process tens of millions of tokens while its context is still far from full (one 192-reply session processed
41M). Each time the chat passes another `new_chat_after_tokens` (default 10,000,000; `0` turns it off), Claude is
told to finish the current piece of work, save a handoff and offer the same move. It reminds once per step.

Searches also accept `{a,b}` braces and folder patterns in `glob`, e.g. `*.{js,ts}`, `sim/public/*.js`, `**/*.html`.

Add it to `%USERPROFILE%\.claude\settings.json` (use the full path to `inferni-token-saver.exe` if it isn't on
your PATH):

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "inferni-token-saver --context-hook" } ] }
    ]
  }
}
```

Settings: `context_window` (default 200000; use 1000000 for 1M-context models) and `new_chat_at_percent`
(default 85). The hook never blocks a message: if anything goes wrong it just stays quiet.
Claude Desktop's chat tab has no hooks, so it gets a rougher version (see [Claude Desktop chats](#claude-desktop-chats)).

### Claude Desktop chats

Claude Desktop's chat tab has no hooks, so the read guard, the exact new-chat reminder and `--usage` don't apply
there. The tools do, and three things are built in for apps like it:

- **A rough new-chat reminder.** The server estimates how full the chat is from its own tool results (about
  25,000 tokens of fixed context, plus the results, plus about 1,200 tokens per exchange). At `new_chat_at_percent`
  of `context_window` (85% of 200,000 by default), and again every 10% after, results include `new_chat_due`,
  asking Claude to save a handoff and suggest a fresh chat. It only counts what passed through these tools, so it
  errs low and fires late, not early. It is skipped in Claude Code, where the hook knows the real figure. Turn it
  off with `approx_context_reminder = false`.
- **Nudges toward cheaper tools.** Asking `read_lines` for 300 lines or more, or getting 40 or more matches from
  `search_files`, adds a `hint` pointing at a cheaper way.
- **Handoff reminders** (`handoff_due`) work as everywhere else.

Since nothing stops Claude from reading a whole file, put this in a Project's custom instructions (or your
preferences) so the cheap way is the default:

```
Use the Inferni Token Saver tools before reading anything big.
- Given a file path, call file_info first, then search_files and read_lines for just the part you need.
  Don't ask me to paste or attach files.
- Big file or web page: summarize_file / summarize_url with a question.
- Why something failed: check_log. What a project is: summarize_project. What changed: summarize_changes.
- If a result has handoff_due or new_chat_due, save a handoff with save_handoff and tell me in one line.
```

Attached or pasted files go into the chat in full before any tool can help, and Desktop chats can't be analysed
with `--usage`. Giving Claude a path instead of attaching a file is the biggest single habit that helps.

### Read guard (Claude Code)

The tools only save tokens when Claude uses them, and a busy Claude reaches for its own Read out of habit. The read
guard is a Claude Code hook that makes the cheap way the default. Before Read, a plain `cat`/`Get-Content` of one
file, or a browser's page text, it turns down:

- **a big file read whole** (over `read_guard_lines`, default 200 lines): Claude is told to search it, read a
  range with offset/limit, or summarize it, and is given the file's **outline** (classes, functions or headings
  with their line numbers) so it can read the right range straight away;
- **a big range** (a limit over `read_guard_lines`), or a shell command whose `cat`, `sed -n`, `head` and `tail`
  parts print more lines than that;
- **a file read again** in the same chat although it hasn't changed: it is already in the context;
- **a file read again after a small change**: Claude gets only the changes (a diff) instead of the whole file;
- **page text with no limit** or over `page_text_max_chars` (default 8000): use find, read_page or a limit.

It is a nudge, not a wall: when Claude repeats a call the guard turned down, it goes through (for when it really
needs the whole file, or the chat was summarized). Small ranges, images, PDFs and anything else pass untouched,
and any problem in the guard lets the call through. Turn it off with `read_guard = false`.

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Read|Bash|PowerShell|mcp__inferni-token-saver__.*|mcp__claude-in-chrome__get_page_text|mcp__Claude_Browser__get_page_text",
        "hooks": [ { "type": "command", "command": "inferni-token-saver --read-guard", "timeout": 10 } ] }
    ]
  }
}
```

### Output squasher (Claude Code)

> **Windows:** Claude Code runs hook commands in Git Bash, so write full paths in hooks with forward slashes
> (`C:/Users/you/.../inferni-token-saver.exe`). Backslashes are eaten and the hook silently never runs.

Command output is the other big filler: test runs, `pip install`, `git log`, browser page dumps. The squasher is
a PostToolUse hook that runs after Bash, PowerShell and the browser's text tools. The command has already run;
the hook only changes what Claude sees, so no command is rewritten and no permission changes. It:

- strips colour codes and progress-bar redraws, drops known noise (pip "already satisfied", npm deprecation
  warnings, git hints, download bars) and folds runs of identical lines into one line with a count;
- **parks** output still over `squash_max_chars` (default 6000): the whole text is saved under
  `~/.inferni-token-saver/parked/` (kept 3 days) and Claude gets the start, the end, the error-looking lines
  from the middle, and the file's path to Grep or `read_lines`.

Nothing is lost, and running the same command again within ten minutes shows the plain output. Turn it off with
`squash = false`.

**Screenshots** are the biggest part of browser output. The same hook turns a picture that is exactly the same as the
last one into one line of text, and makes full-size screenshots `screenshot_width` wide (default 1100, 0 = off;
needs Pillow, in the `[docs]` extra) with a note on how to get click coordinates from it. A zoom is never made
smaller, and a call that sets `scale` itself gets its picture exactly as it came.

**Gist from the local model** (`smart_squash`, on by default): when output is cut and a local model is running,
its 3-line reading (what ran, did it work, and if not the likely cause and fix) goes on top, marked as the local
model's. The exact lines stay below it, so a wrong gist can't hide anything. The model gets
`smart_squash_seconds` (default 6); if it is slower or not running there is simply no gist. Claude can ask more
about the cut part with `ask_output`.

**Local model helpers in the other hooks** (each falls back to the plain behaviour if the model is slow or off):

- `llm_outline`: when the read guard turns down a big file with no code outline (logs, text, data), the local
  model maps its sections with line ranges, from a sample spread through the file. Cached per file version.
- `llm_handoff`: automatic handoffs start with the local model's "Where we got to / Next" note; the exact
  requests stay below it.
- `fast_model`: a smaller model for these quick jobs (for example `gemma3:1b`), keeping the main model for
  summaries. Empty uses the main model.

```json
{
  "hooks": {
    "PostToolUse": [
      { "matcher": "Bash|PowerShell|mcp__.*__(get_page_text|read_page|read_console_messages|read_network_requests|javascript_tool|read_logs|find|computer|browser_batch)",
        "hooks": [ { "type": "command", "command": "inferni-token-saver --post-tool", "timeout": 10 } ] }
    ]
  }
}
```

**Screenshots as text** (`describe_screenshots`, off by default): browser screenshots reach Claude as the vision
model's description (text, buttons and their rough positions) instead of the picture. Claude can't click exact
pixels from a description, so leave it off for fiddly clicking. It needs its own hook entry, with a timeout
longer than `screenshot_seconds` (default 30), next to the one above:

```json
      { "matcher": "mcp__.*__(computer|screenshot|take_screenshot|preview_screenshot|browser_take_screenshot)",
        "hooks": [ { "type": "command", "command": "inferni-token-saver --post-tool", "timeout": 45 } ] }
```

### Chat start and end (Claude Code)

- **Short answers** (`--session-hook`, SessionStart): Claude gets short-answer rules at the start of every chat
  (replies cost more per token than reading). It is also warned when a `CLAUDE.md` or `MEMORY.md` has grown past
  120 lines or 10 KB, since those are re-read with every reply, and offers to trim it. Turn off with `terse = false`.
  Rules already in your `~/.claude/CLAUDE.md` ("result first", `ask_ai`) are not sent a second time.
  You also get a warning when your `ai_map` file is nearly too long for Inferni AI.
- **Automatic handoffs** (`--compact-hook` on PreCompact, `--end-hook` on SessionEnd): before a chat is
  summarized and when it ends, a handoff note is saved from the transcript (the latest requests, files changed,
  the last answer), one per chat, updated in place. `load_handoff` finds it in the next chat.
- **Real usage** (`--end-hook`): each chat's real token use (from Claude Code's own records) goes into
  `usage_log.jsonl`; `token_savings` and `--savings` show the last 7 days next to the estimated savings.
  Turn both off with `auto_handoff_hooks = false`.
- **Unsaved changes** (`--stop-hook`, Stop): when Claude finishes a reply and project files were edited, but nothing
  was saved since (`update_project`, `save_handoff`, a memory note), Claude is asked once to save it. No model is used.
  It sees the file tools only, not changes made by shell commands or subagents. List your own notes files in
  `notes_files` so they count as saved too. Turn it off with `unsaved_check = false`.
- **Usage ran out** (`--limit-hook`, StopFailure with matcher `rate_limit`): the handoff is saved and a Windows
  notification says that Inferni AI can help meanwhile. Set `ai_page` to name your own page in it.

```json
{
  "hooks": {
    "PreCompact": [ { "hooks": [ { "type": "command", "command": "inferni-token-saver --compact-hook", "timeout": 30 } ] } ],
    "SessionEnd": [ { "hooks": [ { "type": "command", "command": "inferni-token-saver --end-hook", "timeout": 30 } ] } ],
    "Stop": [ { "hooks": [ { "type": "command", "command": "inferni-token-saver --stop-hook", "timeout": 10 } ] } ],
    "StopFailure": [ { "matcher": "rate_limit", "hooks": [ { "type": "command", "command": "inferni-token-saver --limit-hook", "timeout": 60 } ] } ]
  }
}
```

Tip: set `"env": { "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet" }` in Claude Code's settings so helper agents that
don't name a model use a cheaper one.

### Inferni AI: when Claude's usage has run out

`inferni-token-saver --ask "question"` answers in the terminal. `inferni-token-saver --chat` serves the same assistant
to a web page of your own: POST `/api/chat` on `127.0.0.1:8783` with `{"messages": [...], "think": false}`; the answer
comes as one JSON object per line (`looking`, `thinking`, `text`, `sources`, `done`). It has no login: put it behind a
page that has one. `--listen ADDRESS --allow ADDRESS` lets one other computer ask. Needs Ollama and a model that can
use tools, such as `gemma4:12b`. It reads only what the search database covers and changes nothing.

`ask_ai` reads the start of every README for a question about several projects, and follows a named function to the
functions it calls before it says "no". It can still miss a call when the question and the answer name no function.

- The chat (never `ask_ai`) can also look outside your projects. All off until you set them: `web_search = "uk-en"` (a
  search region; needs the `search` extra, and your searches go to public search engines), `status_url` (a page of yours
  that gives the live state of apps and computers as JSON), `owner_name` (what it calls you),
  `ai_map` (a short text file of yours about your devices and services, always in front of it; up to 12,000 characters) and
  `picture_games` (the games your pictures are mostly from, to help it name the right one). It opens only pages
  that its own search gave or that you typed, and never addresses on your own network. Messages may carry `images`.
- The chat works out sums, dates and counts with exact tools, never in its head, and checks again when you say it is
  wrong. `evals/sane.py` tests this on your own model.

### Where a whole chat's tokens went

`inferni-token-saver --usage` (or `--usage <transcript.jsonl>`) reads the latest Claude Code chat and shows the
tokens processed across all replies, the average and peak context, which tools filled it (Read, Bash,
screenshots, page text...) and how many calls the read guard turned down. The savings summary only counts this
tool's own calls; this shows the whole chat, which is what your plan limits count.

The browser's list of tabs, repeated after every action, is cut to one line while it stays the same.

`inferni-token-saver --cost` shows what all your chats **really cost**, the last 7 days next to the 7 before: per chat
and per reply, by model, and how much went on the chat start, the browser and other tools. Use it to see whether a
change helped. It weights tokens by API prices in US dollars; a subscription does not pay that, and its limits may
count a little differently. The prices are in `cost.py`, with their date.

The biggest lever is usually the context, not any single file: every reply re-reads everything before it, so a
chat that averages 200k tokens of context costs about three times one that averages 70k. Start a fresh chat
(with a handoff) for each new piece of work.

### Shortcuts in Claude's + menu

Inferni Token Saver adds ready-made prompts to Claude Desktop's **+** menu, so common jobs are one click:
**Save a handoff**, **Continue from a handoff**, **Check a log**, **Explain a project** and **Token savings**.

### Savings summary

Every result includes a `savings` line (tokens saved by that call, today and in total), so Claude can tell you
as it goes. Ask *"how much has the token saver saved?"* for the full breakdown, or run this in a terminal
(example output, illustrative numbers):

```powershell
inferni-token-saver --savings
```

```
Inferni Token Saver: estimated tokens kept out of your AI chats

  Today                19,600   (4 uses)
  Last 7 days          84,210   (23 uses)
  All time            142,880   (41 uses since 2026-12-05, 96% less than reading in full)

  By tool:
    summarize_file          88,400   (12 uses)
    check_log               31,050   (9 uses)
    ...
```

#### How savings are counted, and what to expect

The tally is an **estimate of what Claude would have read without the tools, minus what it read instead**. It is
deliberately conservative:

- **Repeats don't count.** Asking about the same file, page or project again within an hour counts as a use but
  saves 0, because without the tools Claude would have read it once and kept it in the chat. Results then carry
  `"repeat": true`.
- **Searches are measured against a bounded read** (at most 4,000 tokens per file that had a match), not the
  whole file, because the read guard stops whole reads of big files anyway.
- **`read_lines` claims nothing**, because Claude's own ranged `Read` costs the same; it only counts as a use.
- **Small texts come back whole** (under 1,500 tokens) and save nothing.

**The author's own tally**, 5 to 24 December 2026, 2,909 uses:

| | Without | With | Kept out of the chat |
|---|---|---|---|
| Measured: command output and screenshots, before and after trimming | 1,319,216 | 719,225 | 599,991 (45%) |
| Estimated: searches, summaries and questions to the local model | 7,561,669 | 1,589,539 | 5,972,130 (79%) |
| Estimated, least certain: `repo_map`, compared with reading every mapped file | 2,528,809 | 84,932 | 2,443,877 (97%) |
| **Total** | **11,409,694** | **2,393,696** | **9,015,998 (79%)** |

"Measured" means both sizes are known, because the full output existed. "Estimated" means nobody can know what Claude
would have read instead. Text is counted as 4 characters per token.

It is not a measure of your plan usage. Every reply re-reads the whole chat, and most of that is fixed context
that no tool can shrink. In a measured test chat (81 replies, average context 133,000 tokens, 10.8 million tokens
processed) tool results were only 38,000 tokens. Token Saver kept about 9,000 of them out of the chat, which
worked out at roughly **4% fewer tokens processed** after subtracting its own tool descriptions (about 2,100
tokens loaded on every reply, down from about 2,600 before 0.8.0). That was a test-heavy chat full of small files, the worst case. The saving is
large when something big would otherwise be read whole: one 3,800-line `package-lock.json` is about 35,000 tokens,
and a search or summary of it costs a few hundred. Use `inferni-token-saver --usage` to see your own chats.

### Project memory

Set `workspace = "C:/path/to/projects"` in the config. The token saver then keeps a `PROJECTS.md` there: every
project folder with its description, git state, last change, recently edited files, and the status, current state
and next steps Claude records with `update_project`. `project_memory` reads it; `--scan-projects` rebuilds it.
Claude Code hooks keep it fresh: `--project-hook` (PostToolUse on `Edit|Write|NotebookEdit`) records each edit,
and `--session-hook` (SessionStart) hands the file to Claude when a chat begins.

#### Checking your repos

Both only look: they never fetch, clone, delete, commit or push.

- `inferni-token-saver --repo-check` lists per project: uncommitted files, unpushed commits, branches already merged
  into the main branch, and files, ports and settings that `README.md` or `CLAUDE.md` still names although the project
  no longer has them. "Unpushed" and "merged" go by the last `git fetch`. Squash-merged branches are not recognised.
- `inferni-token-saver --missing-repos` lists your GitHub repos that no folder in the workspace has as a remote. It
  needs GitHub's `gh`, signed in.

## Install

You need **Python 3.11 or newer** ([python.org](https://www.python.org/downloads/); tick *"Add python.exe to
PATH"* on Windows).

```powershell
git clone https://github.com/DiveDevil-oss/inferni-token-saver.git
cd inferni-token-saver
python -m venv .venv
.venv\Scripts\pip install .
.venv\Scripts\inferni-token-saver --check
```

`--check` shows which folders it may read and whether it found a local model. The full path to
`inferni-token-saver.exe` (for example `C:\Users\you\inferni-token-saver\.venv\Scripts\inferni-token-saver.exe`)
is what you give your AI app.

## Set up a local model

### Ollama (recommended)

1. Install [Ollama](https://ollama.com/download). It runs quietly in the tray.
2. Download a model that fits your graphics card:

   | Graphics memory | Model to try | Command |
   |---|---|---|
   | 16 GB or more | Gemma 4 12B | `ollama pull gemma4:12b` |
   | 8–12 GB | a 7–9B model, e.g. Qwen 3.5 9B | `ollama pull qwen3.5:9b` |
   | No graphics card | a small model (slow, but works on the CPU) | `ollama pull gemma4:e4b` |

3. Run `inferni-token-saver --check` again. It should say `"ready": true`.

To keep models off your C: drive, set the `OLLAMA_MODELS` environment variable (for example
`E:\Ollama\models`) **before** pulling, then restart Ollama.

**Tuning:** on an RTX 5060 Ti (16 GB) with Ollama 0.40 and `gemma4:12b`, Ollama's own defaults were the
fastest. Flash attention (`OLLAMA_FLASH_ATTENTION=1`) and a compressed cache (`OLLAMA_KV_CACHE_TYPE=q8_0`)
saved up to 0.9 GB of graphics memory but read and wrote 10–25% slower. A bigger `context_tokens` (65536)
gave the same 20/20 on the test set but took 40% longer, because more text is read per question. So keep
the defaults and `context_tokens = 32768` unless your card is short of memory, in which case the compressed
cache is the setting to try first.

### One job at a time

All chats, hooks and Inferni AI share one queue for the local model, so the graphics card gets one job at a time.
Other programs that call Ollama themselves are not in that queue.

### LM Studio

Download a model in [LM Studio](https://lmstudio.ai), load it, and start the server on the **Developer** tab
(port 1234). Inferni Token Saver uses LM Studio if Ollama isn't running.

## Add it to your AI app

### Claude Desktop (free plan works)

1. Open **Settings → Developer → Edit Config**.
2. Add Inferni Token Saver under `mcpServers` (keep any servers already there):

   ```json
   {
     "mcpServers": {
       "inferni-token-saver": {
         "command": "C:\\Users\\you\\inferni-token-saver\\.venv\\Scripts\\inferni-token-saver.exe"
       }
     }
   }
   ```

3. Fully quit Claude Desktop (tray icon → Quit) and reopen it. It should appear under **+ → Plugins →
   Connectors**.

Store/MSIX installs of Claude Desktop read their config from
`%LOCALAPPDATA%\Claude-Data\claude_<id>\claude_desktop_config.json`, not `%APPDATA%\Claude\`. **Edit Config**
opens the right file.

### VS Code (Copilot Free), Gemini CLI, Cursor and others

Any MCP app works: run `inferni-token-saver.exe` as a **stdio** server. For example, `.vscode/mcp.json`:

```json
{ "servers": { "inferni-token-saver": { "type": "stdio", "command": "C:\\...\\inferni-token-saver.exe" } } }
```

## Config file

Everything is optional. Create an example with `inferni-token-saver --init`. It lives at
`%APPDATA%\inferni-token-saver\config.toml` (Windows) or `~/.config/inferni-token-saver/config.toml`.
A `config.toml` in the data folder (`~/.inferni-token-saver`) goes first: Windows tasks and Store apps all see that one.

```toml
# Folders the AI may search and read. Default: your home folder.
roots = ["C:/Users/you", "D:/projects"]

# "auto" picks Ollama, then LM Studio, and the first chat model found. Or name one.
model = "gemma4:12b"

# Where the local model runs.
ollama_url = "http://127.0.0.1:11434"
lmstudio_url = "http://127.0.0.1:1234"

# How much text the local model reads at once, in tokens. More needs more graphics memory.
# 32768 suits a 12-16 GB card with a 12B model; use 8192-16384 on 8 GB cards.
context_tokens = 32768

# The cost/saving limit (see "How answers are checked").
return_whole_below = 1500   # tokens: smaller texts come back whole
max_share = 0.15            # a result costs at most this share of reading the whole text...
max_result_tokens = 1500    # ...and never more than this
check_answers = true        # check the local model's answers before Claude sees them

# Automatic handoffs (see "Automatic handoffs").
auto_handoff = true
handoff_after_calls = 25    # remind Claude after this many tool calls since the last handoff...
handoff_after_tokens = 30000  # ...or this many tokens of results

# Claude Desktop has no hooks: estimate how full the chat is and remind Claude (see "Claude Desktop chats").
approx_context_reminder = true
context_window = 200000     # also used by the Claude Code new-chat hook
new_chat_at_percent = 85

# Read guard (see "Read guard (Claude Code)").
read_guard = true
read_guard_lines = 200      # turn down reading a file whole when it has more lines than this
page_text_max_chars = 8000  # turn down page text with no limit or over this many characters
doc_guard = true            # point PDFs, Office files and big pictures to the local model first

# Web pages and scans.
clean_web = true            # keep only a page's main text (extra: web)
render_js = true            # open pages that need JavaScript in a hidden Edge/Chrome (extra: js)
scan_max_pages = 10         # scanned PDF pages the vision model reads per call

# Output squasher (see "Output squasher (Claude Code)").
squash = true
squash_max_chars = 6000     # park output still bigger than this after tidying

# Chat start and end hooks (see "Chat start and end (Claude Code)").
terse = true                # short-answer rules and a CLAUDE.md size warning at chat start
auto_handoff_hooks = true   # automatic handoff before a summary and at the end; real usage log
unsaved_check = true        # ask Claude once to save changes that never reached the notes
notes_files = []            # your own notes files that count as saved too, e.g. ["C:/Users/me/map.md"]

# summarize_url refuses addresses on your own network unless you set this.
allow_private_urls = false
```

| Flag | Environment variable | Does |
|---|---|---|
| `--root PATH` (repeatable) | `INFERNI_TS_ROOTS` (`;`-separated) | Folders the AI may read |
| `--model NAME` | `INFERNI_TS_MODEL` | Local model to use |
| `--config PATH` | `INFERNI_TS_CONFIG` | Use a different config file |
| | `INFERNI_TS_DATA_DIR` | Where handoffs and the savings tally go (default `%USERPROFILE%\.inferni-token-saver`) |

## Tips for getting the most out of your usage

- **Start new chats often.** A long chat re-reads everything on every message. Claude keeps a handoff note up
  to date for you (see [Automatic handoffs](#automatic-handoffs)), so when a chat gets long, open a new one and
  say *"continue from my handoff"*.
- **Give Claude the file's path instead of attaching it.** An attached or pasted file goes into the chat in
  full before any tool can help; a path lets Claude search or summarise it.
- **Ask questions, not "read this".** *"Why did my bot crash? The log is C:\bots\mybot\bot.log"* lets
  Claude use `check_log` instead of reading the whole log.
- **Switch off connectors you don't need** in a chat (+ → Plugins → Connectors). Every connector that's on
  adds its tool descriptions to every message.
- **Ask Claude for `token_savings`** now and then to see what it's saving you.

## Safety

- **Only the folders you allow.** Files outside `roots` can't be read or searched.
- **Secret files are refused.** `.env`, private keys, `credentials*`, password databases and similar can't be
  read at all, and anything that looks like a token, password, API key or webhook is replaced with
  `[redacted]` before Claude or the local model sees it.
- **Your files are never changed.** The token saver only writes files of its own. In its data folder
  (`INFERNI_TS_DATA_DIR`): handoff notes, the savings tally and usage log, cached answers, cut command outputs,
  lessons, the search database and library manuals. If you set `workspace`: `PROJECTS.md` there.
- **Your own network stays private.** `summarize_url` won't fetch addresses on your own network (routers,
  local servers) unless you set `allow_private_urls = true`.
- **Local.** Summaries are made on your PC. It goes online only for pages you ask for (`summarize_url`, or a `url`
  given to `delegate`), for `--manuals` and `--missing-repos`, and for the chat's `web_search` and `status_url`,
  which are off until you set them.
- **Summaries are checked, but can still miss things.** Answers are checked against the text (see above), but
  a summary can leave out something that mattered. For anything important, have Claude read the cited lines
  with `read_lines`.

See [SECURITY.md](SECURITY.md) to report a problem.

## Development

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\pytest
.venv\Scripts\ruff check src tests
```

The tests use a fake local model, so they run without Ollama. See [CONTRIBUTING.md](CONTRIBUTING.md).

To measure answer quality with your real local model, write questions with known answers about your own files
(see `evals/cases.json` for the format) and run:

```powershell
.venv\Scripts\python evals\run_evals.py --base C:\path\to\your\projects --cases my_cases.json
```

It prints how many answers were right, how many tokens Claude would read, and the time taken.

## License

Licensed under [MIT](LICENSE).

Also by Inferni: [Inferni MCP](https://github.com/DiveDevil-oss/inferni-mcp-server), which lets your AI see and
manage the apps and bots on your PC.

---

Made by [Inferni](https://infernicantavit.com) · [Discord](https://discord.gg/WW8snzSW68)
