#!/usr/bin/env python3
"""Headless browsing helper for the muse-browser container.

Commands:
  browse text <url> [--wait css] [--timeout 30000] [--profile name]
      Print the page's visible text after JS has run.
  browse html <url> [--wait css] [--timeout 30000] [--profile name]
      Print the rendered HTML.
  browse shot <url> [outfile] [--wait css] [--width 1280] [--height 900] [--profile name]
      Save a full-page screenshot (default: /home/browser/data/shot-<ts>.png)
      and print its path.

Use --profile <name> to persist cookies and browser storage across runs under
/home/browser/data/profiles/<name>.
"""
import argparse
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

# Stealth evasions so bot-sensitive sites (notably Amazon) don't flag the
# headless browser. Optional: browse still works without it, just with a
# higher chance of being blocked. Installed via `pip install playwright-stealth`.
try:
    from playwright_stealth import Stealth
    _STEALTH = Stealth()
except ImportError:
    _STEALTH = None

# A current desktop Chrome UA; the Playwright default can itself be a tell.
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
_LAUNCH_ARGS = ["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"]
_PROFILE_RE = re.compile(r"^[A-Za-z0-9._-]+$")

DATA = Path("/home/browser/data")
DATA.mkdir(parents=True, exist_ok=True)


def _profile_dir(name):
    if not _PROFILE_RE.match(name) or name in (".", ".."):
        raise ValueError(f"Invalid profile name {name!r}: use letters, digits, '.', '_' or '-'")
    path = DATA / "profiles" / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _open(p, url, wait, timeout, profile=None):
    if profile:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(_profile_dir(profile)),
            args=_LAUNCH_ARGS,
            viewport={"width": 1280, "height": 900},
            user_agent=_UA,
        )
        handle = ctx
    else:
        b = p.chromium.launch(args=_LAUNCH_ARGS)
        ctx = b.new_context(viewport={"width": 1280, "height": 900}, user_agent=_UA)
        handle = b

    if _STEALTH is not None:
        _STEALTH.apply_stealth_sync(ctx)

    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
        if wait:
            try:
                page.wait_for_selector(wait, timeout=10000)
            except Exception:
                pass
    except Exception:
        handle.close()
        raise
    return handle, page


def cmd_text(args):
    with sync_playwright() as p:
        handle, page = _open(p, args.url, args.wait, args.timeout, args.profile)
        try:
            print(page.locator("body").inner_text())
        finally:
            handle.close()


def cmd_html(args):
    with sync_playwright() as p:
        handle, page = _open(p, args.url, args.wait, args.timeout, args.profile)
        try:
            print(page.content())
        finally:
            handle.close()


def cmd_shot(args):
    with sync_playwright() as p:
        handle, page = _open(p, args.url, args.wait, args.timeout, args.profile)
        try:
            page.set_viewport_size({"width": args.width, "height": args.height})
            out = Path(args.outfile) if args.outfile else DATA / f"shot-{int(time.time())}.png"
            page.screenshot(path=str(out), full_page=True)
            print(str(out))
        finally:
            handle.close()


def main():
    ap = argparse.ArgumentParser(prog="browse")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("text", "html"):
        s = sub.add_parser(name)
        s.add_argument("url")
        s.add_argument("--wait", default=None)
        s.add_argument("--timeout", type=int, default=30000)
        s.add_argument("--profile", default=None, help="Persistent profile name under /home/browser/data/profiles/")
    s = sub.add_parser("shot")
    s.add_argument("url")
    s.add_argument("outfile", nargs="?")
    s.add_argument("--wait", default=None)
    s.add_argument("--width", type=int, default=1280)
    s.add_argument("--height", type=int, default=900)
    s.add_argument("--timeout", type=int, default=30000)
    s.add_argument("--profile", default=None, help="Persistent profile name under /home/browser/data/profiles/")
    args = ap.parse_args()
    {"text": cmd_text, "html": cmd_html, "shot": cmd_shot}[args.cmd](args)


if __name__ == "__main__":
    main()
