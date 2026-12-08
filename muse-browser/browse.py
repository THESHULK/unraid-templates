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
  browse run <url> --steps <file|-|json> [--wait css] [--timeout 30000] [--profile name]
      Open the page, then run a JSON list of steps (click, fill, press,
      select, wait_for_selector, wait, goto, text, html, shot). `-` reads the
      steps from stdin. If no step prints output, the page text is printed
      at the end. See README for the step format.

Use --profile <name> to persist cookies and browser storage across runs under
/home/browser/data/profiles/<name>. `debug` defaults to profile "main".
"""
import argparse
import json
import os
import re
import select
import signal
import stat
import subprocess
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

# Desktop Chrome UA template. The version is filled in from the installed
# Chromium binary so User-Agent matches Sec-Ch-Ua across image rebuilds.
_UA_TEMPLATE = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version} Safari/537.36"
_FALLBACK_CHROME_VERSION = "131.0.0.0"
_VERSION_RE = re.compile(r"\b(\d+\.\d+\.\d+\.\d+)\b")
_CACHED_UA = None
# Use Playwright's full Chromium binary (`channel="chromium"`, i.e. new
# headless mode) instead of chromium_headless_shell, which leaks
# `Sec-Ch-Ua: "HeadlessChrome"` and trips bot interstitials (e.g. Amazon).
_CHANNEL = "chromium"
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


def _user_agent(p):
    global _CACHED_UA
    if _CACHED_UA is not None:
        return _CACHED_UA
    version = _FALLBACK_CHROME_VERSION
    try:
        out = subprocess.check_output(
            [p.chromium.executable_path, "--version"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        m = _VERSION_RE.search(out)
        if m:
            version = m.group(1)
    except Exception:
        pass
    _CACHED_UA = _UA_TEMPLATE.format(version=version)
    return _CACHED_UA


def _open(p, url, wait, timeout, profile=None):
    ua = _user_agent(p)
    if profile:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(_profile_dir(profile)),
            channel=_CHANNEL,
            args=_LAUNCH_ARGS,
            viewport={"width": 1280, "height": 900},
            user_agent=ua,
        )
        handle = ctx
    else:
        b = p.chromium.launch(channel=_CHANNEL, args=_LAUNCH_ARGS)
        ctx = b.new_context(viewport={"width": 1280, "height": 900}, user_agent=ua)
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
            channel=_CHANNEL,
            args=_LAUNCH_ARGS + [
                f"--remote-debugging-port={port}",
                "--remote-debugging-address=127.0.0.1",
            ],
            viewport={"width": 1280, "height": 900},
            user_agent=_user_agent(p),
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


# Allowlisted actions for `browse run`: name -> (required fields, optional fields).
_STEP_FIELDS = {
    "goto": (("url",), ("timeout",)),
    "click": (("selector",), ("timeout",)),
    "fill": (("selector", "value"), ("timeout",)),
    "press": (("key",), ("selector", "timeout")),
    "select": (("selector", "value"), ("timeout",)),
    "wait_for_selector": (("selector",), ("state", "timeout")),
    "wait": (("ms",), ()),
    "text": ((), ("selector",)),
    "html": ((), ("selector",)),
    "shot": ((), ("path", "selector", "full_page")),
}
_OUTPUT_ACTIONS = ("text", "html", "shot")
_WAIT_STATES = ("attached", "detached", "visible", "hidden")


class StepError(ValueError):
    pass


def _load_steps(spec):
    """Read steps from a file path, `-` (stdin), or an inline JSON array."""
    if spec == "-":
        raw = sys.stdin.read()
    elif spec.lstrip().startswith("["):
        raw = spec
    else:
        try:
            raw = Path(spec).read_text()
        except OSError as e:
            raise StepError(f"Cannot read steps file {spec!r}: {e}")
    try:
        steps = json.loads(raw)
    except json.JSONDecodeError as e:
        raise StepError(f"Steps are not valid JSON: {e}")
    return _validate_steps(steps)


def _validate_steps(steps):
    if not isinstance(steps, list) or not steps:
        raise StepError("Steps must be a non-empty JSON array of objects")
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise StepError(f"Step {i}: expected an object, got {type(step).__name__}")
        action = step.get("action")
        if action not in _STEP_FIELDS:
            raise StepError(f"Step {i}: unknown action {action!r}; allowed: {', '.join(_STEP_FIELDS)}")
        required, optional = _STEP_FIELDS[action]
        missing = [f for f in required if f not in step]
        if missing:
            raise StepError(f"Step {i} ({action}): missing {', '.join(missing)}")
        extra = set(step) - {"action", *required, *optional}
        if extra:
            raise StepError(f"Step {i} ({action}): unexpected field(s) {', '.join(sorted(extra))}")
        for f in ("url", "selector", "key", "path"):
            if f in step and not (isinstance(step[f], str) and step[f]):
                raise StepError(f"Step {i} ({action}): {f} must be a non-empty string")
        if action == "fill" and not isinstance(step["value"], str):
            raise StepError(f"Step {i} (fill): value must be a string")
        if action == "select":
            v = step["value"]
            if not (isinstance(v, str) or (isinstance(v, list) and v and all(isinstance(x, str) for x in v))):
                raise StepError(f"Step {i} (select): value must be a string or a list of strings")
        for f in ("ms", "timeout"):
            if f in step and (isinstance(step[f], bool) or not isinstance(step[f], int) or step[f] < 0):
                raise StepError(f"Step {i} ({action}): {f} must be a non-negative integer (milliseconds)")
        if action == "wait" and step["ms"] > 60000:
            raise StepError(f"Step {i} (wait): ms is capped at 60000")
        if "state" in step and step["state"] not in _WAIT_STATES:
            raise StepError(f"Step {i} ({action}): state must be one of {', '.join(_WAIT_STATES)}")
        if "full_page" in step and not isinstance(step["full_page"], bool):
            raise StepError(f"Step {i} (shot): full_page must be true or false")
    return steps


def _run_step(page, step, default_timeout):
    """Run one validated step. Returns text to print, or None."""
    action = step["action"]
    timeout = step.get("timeout", default_timeout)
    if action == "goto":
        page.goto(step["url"], wait_until="domcontentloaded", timeout=timeout)
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
    elif action == "click":
        page.locator(step["selector"]).first.click(timeout=timeout)
    elif action == "fill":
        page.locator(step["selector"]).first.fill(step["value"], timeout=timeout)
    elif action == "press":
        if "selector" in step:
            page.locator(step["selector"]).first.press(step["key"], timeout=timeout)
        else:
            page.keyboard.press(step["key"])
    elif action == "select":
        page.locator(step["selector"]).first.select_option(step["value"], timeout=timeout)
    elif action == "wait_for_selector":
        page.wait_for_selector(step["selector"], state=step.get("state", "visible"), timeout=timeout)
    elif action == "wait":
        page.wait_for_timeout(step["ms"])
    elif action == "text":
        return page.locator(step.get("selector", "body")).first.inner_text()
    elif action == "html":
        if "selector" in step:
            return page.locator(step["selector"]).first.evaluate("el => el.outerHTML")
        return page.content()
    elif action == "shot":
        out = Path(step["path"]) if "path" in step else DATA / f"shot-{int(time.time() * 1000)}.png"
        if "selector" in step:
            page.locator(step["selector"]).first.screenshot(path=str(out), timeout=default_timeout)
        else:
            page.screenshot(path=str(out), full_page=step.get("full_page", True))
        return str(out)
    return None


def cmd_run(args):
    """Open the URL, run an allowlisted list of steps, print the outputs.

    Several output steps are separated by `--- step N: <action> ---` lines.
    On failure the error goes to stderr with a screenshot of the page at that
    point, and the exit status is 1."""
    try:
        steps = _load_steps(args.steps)
    except StepError as e:
        print(f"browse run: {e}", file=sys.stderr)
        sys.exit(2)

    outputs = [i for i, s in enumerate(steps, 1) if s["action"] in _OUTPUT_ACTIONS]
    labelled = len(outputs) > 1
    with sync_playwright() as p:
        handle, page = _open(p, args.url, args.wait, args.timeout, args.profile)
        try:
            for i, step in enumerate(steps, 1):
                try:
                    result = _run_step(page, step, args.timeout)
                except Exception as e:
                    err_shot = DATA / f"run-error-{int(time.time() * 1000)}.png"
                    try:
                        page.screenshot(path=str(err_shot), full_page=True)
                        where = f" (page screenshot: {err_shot})"
                    except Exception:
                        where = ""
                    msg = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
                    print(f"browse run: step {i} ({step['action']}) failed: {msg}{where}", file=sys.stderr)
                    sys.exit(1)
                if result is not None:
                    if labelled:
                        print(f"--- step {i}: {step['action']} ---")
                    print(result)
            if not outputs:
                print(page.locator("body").inner_text())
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
    s = sub.add_parser("debug")
    s.add_argument("url")
    s.add_argument("--profile", default="main", help="Persistent profile name under /home/browser/data/profiles/ (default: main)")
    s.add_argument("--port", type=int, default=9222, help="Localhost-only CDP port for chrome://inspect (default: 9222)")
    s.add_argument("--timeout", type=int, default=30000)
    s = sub.add_parser("run")
    s.add_argument("url")
    s.add_argument("--steps", required=True, help="JSON array of steps: a file path, '-' for stdin, or inline JSON")
    s.add_argument("--wait", default=None)
    s.add_argument("--timeout", type=int, default=30000, help="Navigation and per-step timeout in ms (default: 30000)")
    s.add_argument("--profile", default=None, help="Persistent profile name under /home/browser/data/profiles/")
    args = ap.parse_args()
    {"text": cmd_text, "html": cmd_html, "shot": cmd_shot, "debug": cmd_debug, "run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    main()
