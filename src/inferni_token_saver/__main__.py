"""Command line: ``inferni-token-saver`` runs the server; ``--check`` shows what it found."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import ConfigError, default_config_path, load_config, log

EXAMPLE_CONFIG = """\
# Inferni Token Saver settings. Everything is optional.

# Folders the AI may search and read. Default: your home folder.
# roots = ["C:/Users/you/projects", "D:/logs"]

# Local model for summaries: "auto" picks Ollama, then LM Studio, and the first chat model found.
# model = "gemma4:12b"
# ollama_url = "http://127.0.0.1:11434"
# lmstudio_url = "http://127.0.0.1:1234"

# How much text the local model reads at once, in tokens. More needs more graphics memory.
# 32768 suits a 12-16 GB card with a 12B model; use 8192-16384 on 8 GB cards.
# context_tokens = 32768

# Let summarize_url fetch addresses on your own network (routers, local servers). Off by default.
# allow_private_urls = false
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="inferni-token-saver",
                                 description="MCP server that keeps big files and pages out of Claude's chats.")
    ap.add_argument("--config", type=Path, help=f"config file (default: {default_config_path()})")
    ap.add_argument("--root", action="append", help="folder the AI may read (repeatable; overrides the config)")
    ap.add_argument("--model", help="local model to use, e.g. gemma4:12b (overrides the config)")
    ap.add_argument("--check", action="store_true", help="print the settings and local model status, then exit")
    ap.add_argument("--init", action="store_true", help="create an example config file, then exit")
    ap.add_argument("--version", action="version", version=f"inferni-token-saver {__version__}")
    args = ap.parse_args(argv)

    if args.init:
        path = args.config or default_config_path()
        if path.exists():
            print(f"Config already exists: {path}")
            return 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(EXAMPLE_CONFIG, encoding="utf-8")
        print(f"Created {path}")
        return 0

    try:
        cfg = load_config(args.config, roots=args.root, model=args.model)
    except ConfigError as e:
        log(str(e))
        return 2

    if args.check:
        from .model import LocalModel, ModelError
        report: dict[str, object] = {
            "version": __version__,
            "config_file": str(cfg.source) if cfg.source else f"none (looked for {default_config_path()})",
            "roots": [str(r) for r in cfg.roots],
            "data_dir": str(cfg.data_dir),
            "context_tokens": cfg.context_tokens,
        }
        try:
            b = LocalModel(cfg).backend()
            report["local_model"] = {"ready": True, "using": b.label, "available": b.models}
        except ModelError as e:
            report["local_model"] = {"ready": False, "problem": str(e)}
        print(json.dumps(report, indent=2))
        return 0

    import logging

    from .server import build_server
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    log(f"{__version__} starting (reading under: {', '.join(str(r) for r in cfg.roots)})")
    build_server(cfg).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
