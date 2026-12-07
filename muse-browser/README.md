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

## Useful commands

```
docker logs muse-browser     # check it started cleanly
docker stop muse-browser && docker rm muse-browser   # remove it
docker exec -it muse-browser bash   # shell inside (as root)
```
