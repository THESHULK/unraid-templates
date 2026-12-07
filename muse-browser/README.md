# muse-browser — a small container that Muse SSHes into to browse the web

Why: Muse's cloud browser gets blocked by Amazon, Waveshare, AliExpress, etc.
A browser running on the home server goes out over the home internet connection,
so sites see a normal residential IP — same reason Safari on the Mac works.

This is an unofficial community project, not affiliated with Meta or Muse.

## What's in it

- Debian slim + OpenSSH server, key-only auth (no passwords, no root login)
- Playwright + headless Chromium, with a `browse` helper:
  - `browse text <url> [--profile <name>]` — print the page's visible text after JS runs
  - `browse html <url> [--profile <name>]` — print the rendered HTML
  - `browse shot <url> [file] [--profile <name>]` — save a full-page screenshot to /home/browser/data
  - `browse debug <url> [--profile <name>] [--port 9222]` — open the page in a persistent profile with a localhost-only CDP port, so a human can log in / complete verification from their own browser (see below)
  - `browse run <url> --steps <file|-|json> [--profile <name>]` — open the page, run a short list of clicks / form fills / waits, and print text, HTML or screenshots along the way (see below)
- No volume mounts except `./data` (screenshots/downloads/profiles). Nothing else on
  the array is visible to the container. By default each command runs in a fresh,
  ephemeral browser context; pass `--profile <name>` to persist cookies and browser
  storage under `/home/browser/data/profiles/<name>`.

## The SSH key is not in the image

No public key is baked in. Pass yours at runtime with `SSH_PUBLIC_KEY`
and the entrypoint installs it on start:

```
-e SSH_PUBLIC_KEY="ssh-ed25519 AAAA... you@example"
```

To authorize multiple clients (e.g., Muse plus a laptop or local agent), you can:
- Separate keys in `SSH_PUBLIC_KEY` with newlines or `|` (handy for Unraid's single-line UI field), **or**
- Place additional public keys (one per line) in `/mnt/user/appdata/muse-browser/data/authorized_keys` (mounted as `/home/browser/data/authorized_keys`).

## Install on Unraid

### Option A — Community Applications template

`muse-browser.xml` in this folder is the Unraid template. It pulls
`theshulk/muse-browser` from Docker Hub, maps SSH to host port 2222, mounts
`/home/browser/data` to `/mnt/user/appdata/muse-browser/data`, and asks for
your `SSH_PUBLIC_KEY` when you install it.

### Option B — build it yourself

```
docker build -t muse-browser .
docker run -d --name muse-browser --restart unless-stopped \
  --shm-size=1g -p 2222:22 \
  -e SSH_PUBLIC_KEY="ssh-ed25519 AAAA... you@example" \
  -v /mnt/user/appdata/muse-browser/data:/home/browser/data \
  muse-browser
```

The build downloads Playwright's Chromium (~200MB) once, so give it a few minutes.

To publish the image for the template (Option A), tag and push it:

```
docker tag muse-browser theshulk/muse-browser:latest
docker push theshulk/muse-browser:latest
```

## After it starts

Connect over SSH (from the tailnet, the LAN, or wherever the port is reachable):

```
ssh -p 2222 browser@<server-ip>
```

SSH is key-only and the port should only ever be on the LAN / tailnet —
nothing is exposed to the internet unless you port-forward on the router (don't).

## Logging in to a site (human-in-the-loop)

Headless fetches can't complete a login, 2FA prompt, or human verification.
Use `browse debug` to do that step by hand once, then reuse the saved session:

1. Start the debug session and forward the CDP port in one command (it stays
   open until Ctrl+C):
   ```
   ssh -t -p 2222 -L 9222:127.0.0.1:9222 browser@<server-ip> "browse debug https://www.amazon.com --profile main"
   ```
   Keep `-t`: it gives the session a terminal, so Ctrl+C reaches `browse` and
   the instructions print as they happen. (Without `-t`, `browse debug` still
   shuts down when the SSH session closes.)
2. Open `chrome://inspect` in your local Chrome and connect to the page.
   Log in / complete verification there.
3. Press Ctrl+C in the SSH terminal. Cookies and storage are saved into the
   profile, and the browser exits so the profile is free for the next run.
4. Later headless calls reuse the session:
   ```
   ssh -p 2222 browser@<server-ip> "browse text https://www.amazon.com --profile main"
   ```

CDP binds to 127.0.0.1 inside the container only — no new ports are exposed
on the host or LAN. The debug session defaults to profile "main".

## Multi-step pages (`browse run`)

For pages that need a few clicks before the content shows up (tabs,
accordions, search boxes, "next page" links), `browse run` opens the URL and
runs a JSON list of steps in the same browser session:

```
ssh -p 2222 browser@<server-ip> 'browse run https://example.com/search --steps -' <<'JSON'
[
  {"action": "fill", "selector": "input[name=q]", "value": "usb-c hub"},
  {"action": "press", "selector": "input[name=q]", "key": "Enter"},
  {"action": "wait_for_selector", "selector": ".results"},
  {"action": "text", "selector": ".results"}
]
JSON
```

`--steps` takes a file path (for example one saved under `/home/browser/data`),
`-` to read the steps from stdin as above, or the JSON array inline. Add
`--profile <name>` to run with a logged-in session.

| Action | Fields | What it does |
|---|---|---|
| `goto` | `url` | Navigate to another URL |
| `click` | `selector` | Click the first element matching the CSS selector |
| `fill` | `selector`, `value` | Type into an input (replaces its contents) |
| `press` | `key`, optional `selector` | Press a key such as `Enter` or `PageDown`, on the element or the page |
| `select` | `selector`, `value` | Choose a `<select>` option (string or list of strings) |
| `wait_for_selector` | `selector`, optional `state` | Wait until the element is `visible` (default), `hidden`, `attached` or `detached` |
| `wait` | `ms` | Pause, up to 60000 ms |
| `text` | optional `selector` | Print visible text (whole page by default) |
| `html` | optional `selector` | Print HTML (whole page, or the element's outer HTML) |
| `shot` | optional `path`, `selector`, `full_page` | Save a screenshot (default under `/home/browser/data`) and print its path |

Every step except `wait`, `text`, `html` and `shot` also accepts `timeout` in ms
(default: `--timeout`, 30000). Only these actions are accepted: the steps
cannot run JavaScript, and unknown actions or fields are rejected before the
browser starts (exit status 2).

Output: if one step prints, its output is printed as-is. If several do, each
block starts with a `--- step N: <action> ---` line. If no step prints, the
page text is printed at the end. If a step fails, the error goes to stderr
with the path of a screenshot taken at that point, and the exit status is 1.

## Useful commands

```
docker logs muse-browser     # check it started cleanly
docker stop muse-browser && docker rm muse-browser   # remove it
docker exec -it muse-browser bash   # shell inside (as root)
```
