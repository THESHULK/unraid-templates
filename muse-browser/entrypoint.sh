#!/bin/bash
# Install the SSH public key from the environment (never baked into the image),
# then run sshd in the foreground. Key-only auth, no root login.
set -e

if [ -n "$SSH_PUBLIC_KEY" ]; then
  mkdir -p /home/browser/.ssh
  echo "$SSH_PUBLIC_KEY" > /home/browser/.ssh/authorized_keys
  chown -R browser:browser /home/browser/.ssh
  chmod 700 /home/browser/.ssh
  chmod 600 /home/browser/.ssh/authorized_keys
fi

exec /usr/sbin/sshd -D -o PasswordAuthentication=no -o PermitRootLogin=no
