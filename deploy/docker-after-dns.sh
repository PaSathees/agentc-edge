#!/usr/bin/env bash
# Start Docker only once the hub's DNS is ready, so the containers copy a working DNS file.
# Why: each container keeps the /etc/resolv.conf it started with. On 30 Nov 2026 Docker
# started before Tailscale set the hub's DNS, the containers kept a file that did not answer,
# and every model call failed for 28 h. The jobs also exit after 15 min of failed lookups
# (wattsitter run), so Docker restarts them; this script stops it happening at boot at all.
# Safe to re-run. Run from a copy of deploy/: ssh -t YOUR_USER@HOST sudo bash deploy/docker-after-dns.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }

mkdir -p /etc/systemd/system/docker.service.d
cat > /etc/systemd/system/docker.service.d/after-dns.conf <<'EOF'
[Unit]
After=tailscaled.service network-online.target
Wants=tailscaled.service network-online.target

[Service]
# Wait up to 90 s for a name to resolve (Tailscale's DNS, or the router's). Then start anyway:
# the jobs' own check restarts them later if names still fail.
ExecStartPre=/bin/sh -c 'for i in $(seq 1 90); do getent ahosts api.anthropic.com >/dev/null && exit 0; sleep 1; done; echo "DNS not ready after 90 s, starting anyway"; exit 0'
EOF
systemctl daemon-reload
echo "Done. Docker now waits for DNS at boot. Check: systemctl cat docker.service | tail -8"
