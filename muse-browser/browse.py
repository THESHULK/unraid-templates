#!/usr/bin/env python3
"""Headless browsing helper for the remy-browser container.

Commands:
  browse text <url> [--wait css] [--timeout 30000]
      Print the page's visible text after JS has run.
  browse html <url> [--wait css] [--timeout 30000]
      Print the rendered HTML.
  browse shot <url> [outfile] [--wait css] [--width 1280] [--height 900]
      Save a full-page screenshot (default: /home/browser/data/shot-<ts>.png)
      and print its path.
"""
import argparse
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

DATA = Path("/home/browser/data")
DATA.mkdir(parents=True, exist_ok=True)


def _open(p, url, wait, timeout):
    b = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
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
    return b, page


def cmd_text(args):
    with sync_playwright() as p:
        b, page = _open(p, args.url, args.wait, args.timeout)
        print(page.locator("body").inner_text())
        b.close()


def cmd_html(args):
    with sync_playwright() as p:
        b, page = _open(p, args.url, args.wait, args.timeout)
        print(page.content())
        b.close()


def cmd_shot(args):
    with sync_playwright() as p:
        b, page = _open(p, args.url, args.wait, args.timeout)
        page.set_viewport_size({"width": args.width, "height": args.height})
        out = Path(args.outfile) if args.outfile else DATA / f"shot-{int(time.time())}.png"
        page.screenshot(path=str(out), full_page=True)
        print(str(out))
        b.close()


def main():
    ap = argparse.ArgumentParser(prog="browse")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("text", "html"):
        s = sub.add_parser(name)
        s.add_argument("url")
        s.add_argument("--wait", default=None)
        s.add_argument("--timeout", type=int, default=30000)
    s = sub.add_parser("shot")
    s.add_argument("url")
    s.add_argument("outfile", nargs="?")
    s.add_argument("--wait", default=None)
    s.add_argument("--width", type=int, default=1280)
    s.add_argument("--height", type=int, default=900)
    s.add_argument("--timeout", type=int, default=30000)
    args = ap.parse_args()
    {"text": cmd_text, "html": cmd_html, "shot": cmd_shot}[args.cmd](args)


if __name__ == "__main__":
    main()
