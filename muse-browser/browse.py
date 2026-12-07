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
  browse debug <url> [--profile name] [--port 9222]
      Open the page in a persistent profile with a localhost-only CDP port
      so a human can log in / complete verification from their own browser
      (chrome://inspect) over an SSH port forward. Press Ctrl+C to close;
      cookies and storage are saved into the profile.

Use --profile <name> to persist cookies and browser storage across runs under
/home/browser/data/profiles/<name>. `debug` defaults to profile "main".
"""
import argparse
import os
import re
import select
import signal
import stat
import sys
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

# Over `ssh host "browse ..."` (no -t) stdout is a pipe, and Python would
# block-buffer it, so `browse debug` instructions only showed up after exit.
sys.stdout.reconfigure(line_buffering=True)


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


def cmd_debug(args):
    """Human-in-the-loop login: open the URL in a persistent profile with a
    localhost-only CDP port. The human forwards the port over SSH and drives
    the browser from their own Chrome (chrome://inspect) to log in or pass
    verification; the session is saved into the profile for later headless
    `browse ... --profile <name>` calls. No new ports are exposed on the
    host/LAN — CDP binds to 127.0.0.1 inside the container only."""
    port = args.port
    profile = args.profile or "main"
    pdir = _profile_dir(profile)
    print(f"Debug browser — profile {profile!r} ({pdir})")
    print(f"  CDP endpoint inside the container: http://127.0.0.1:{port}")
    print("  Forward the port from your own machine (one command, -t so Ctrl+C reaches this):")
    print(f"    ssh -t -p 2222 -L {port}:127.0.0.1:{port} browser@<server-ip> \"browse debug <url> --profile {profile}\"")
    print("  Then open chrome://inspect in your local Chrome (or visit")
    print(f"  http://127.0.0.1:{port}) and connect to the page.")
    print("  Log in / complete verification there. Press Ctrl+C here to")
    print("  close the browser — cookies and storage stay in the profile.")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(pdir),
            args=_LAUNCH_ARGS + [
                f"--remote-debugging-port={port}",
                "--remote-debugging-address=127.0.0.1",
            ],
            viewport={"width": 1280, "height": 900},
            user_agent=_UA,
            headless=True,
        )
        if _STEALTH is not None:
            _STEALTH.apply_stealth_sync(ctx)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(args.url, wait_until="domcontentloaded", timeout=args.timeout)
        except Exception as e:
            print(f"Note: initial navigation reported: {e}")
        print(f"Browser open at {args.url}. Press Ctrl+C to close.")

        # Without -t, Ctrl+C on the client only kills the local ssh: no SIGINT
        # or SIGHUP reaches us, so the browser kept running and the profile
        # stayed locked. Treat SIGTERM/SIGHUP like Ctrl+C, and when stdout is
        # the SSH session's pipe/socket, close once its reader goes away.
        def _stop(signum, frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGHUP, _stop)
        poller = None
        if _is_pipe_or_socket(sys.stdout):
            poller = select.poll()
            poller.register(sys.stdout.fileno(), select.POLLERR | select.POLLHUP)
        try:
            while ctx.browser.is_connected():
                if poller is None:
                    time.sleep(1)
                elif poller.poll(1000):
                    # Session gone: stop writing to the dead pipe.
                    devnull = os.open(os.devnull, os.O_WRONLY)
                    os.dup2(devnull, sys.stdout.fileno())
                    os.dup2(devnull, sys.stderr.fileno())
                    break
        except KeyboardInterrupt:
            try:
                print("\nClosing debug browser...")
            except OSError:
                pass
        finally:
            ctx.close()


def _is_pipe_or_socket(stream):
    """True when the stream is a pipe or socket (a non-TTY SSH session)."""
    try:
        mode = os.fstat(stream.fileno()).st_mode
    except (OSError, ValueError):
        return False
    return stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)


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
    s = sub.add_parser("debug")
    s.add_argument("url")
    s.add_argument("--profile", default="main", help="Persistent profile name under /home/browser/data/profiles/ (default: main)")
    s.add_argument("--port", type=int, default=9222, help="Localhost-only CDP port for chrome://inspect (default: 9222)")
    s.add_argument("--timeout", type=int, default=30000)
    args = ap.parse_args()
    {"text": cmd_text, "html": cmd_html, "shot": cmd_shot, "debug": cmd_debug}[args.cmd](args)


if __name__ == "__main__":
    main()
