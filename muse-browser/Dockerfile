FROM debian:bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive

# SSH server, Python, curl. Playwright for real browser automation.
# libatomic1 is required by Playwright's bundled Node.js binary — without it
# the `playwright` CLI itself fails to start (libatomic.so.1 not found).
RUN apt-get update && apt-get install -y --no-install-recommends \
      openssh-server python3 python3-pip curl ca-certificates libatomic1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --break-system-packages playwright playwright-stealth \
    && playwright install-deps chromium

# Non-root user that SSH connects as. No password, key only.
# The public key is NOT baked into the image: pass it at runtime with
# -e SSH_PUBLIC_KEY="ssh-ed25519 AAAA..." and entrypoint.sh installs it.
RUN useradd -m -s /bin/bash browser \
    && mkdir -p /home/browser/.ssh /home/browser/data /var/run/sshd \
    && chown -R browser:browser /home/browser \
    && su browser -c "playwright install chromium"

COPY browse.py /usr/local/bin/browse
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /usr/local/bin/browse /entrypoint.sh && ssh-keygen -A

EXPOSE 22
ENTRYPOINT ["/entrypoint.sh"]
