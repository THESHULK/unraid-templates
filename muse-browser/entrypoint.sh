#!/bin/bash
# Install SSH public key(s) from the environment and/or /home/browser/data/authorized_keys
# (never baked into the image), then run sshd in the foreground. Key-only auth, no root login.
set -e

mkdir -p /home/browser/.ssh
AUTH_KEYS="/home/browser/.ssh/authorized_keys"
TMP_KEYS="$(mktemp)"

if [ -n "$SSH_PUBLIC_KEY" ]; then
  # Support newline-separated keys as well as '|' or literal '\n' delimiters
  # for single-line UI fields (such as Unraid's dockerMan template editor).
  printf '%s\n' "$SSH_PUBLIC_KEY" | sed 's/|/\n/g; s/\\n/\n/g' >> "$TMP_KEYS"
fi

if [ -f /home/browser/data/authorized_keys ]; then
  cat /home/browser/data/authorized_keys >> "$TMP_KEYS"
  printf '\n' >> "$TMP_KEYS"
fi

if [ -s "$TMP_KEYS" ]; then
  # Strip CR, trim whitespace, drop blank lines, and deduplicate while preserving order.
  awk '{ gsub(/\r/, ""); gsub(/^[ \t]+|[ \t]+$/, ""); if (length($0) > 0 && !seen[$0]++) print }' "$TMP_KEYS" > "$AUTH_KEYS"
  chown -R browser:browser /home/browser/.ssh
  chmod 700 /home/browser/.ssh
  chmod 600 "$AUTH_KEYS"
fi
rm -f "$TMP_KEYS"

exec /usr/sbin/sshd -D -o PasswordAuthentication=no -o PermitRootLogin=no
