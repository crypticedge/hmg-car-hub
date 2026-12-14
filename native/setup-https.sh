#!/usr/bin/env bash
# Turns on HTTPS + MFA for an install without Docker (see README). Run as root from the repository.
# Usage: native/setup-https.sh car.example.com [--grafana]
#   --grafana also puts the Grafana on this machine behind the same sign-in, on port 3000.
set -euo pipefail
cd "$(dirname "$0")/.."
here=$PWD
host=${1:?usage: native/setup-https.sh your.host.name [--grafana]}
[ "$(id -u)" = 0 ] || { echo "Run with sudo." >&2; exit 1; }
for p in caddy authelia; do command -v $p >/dev/null || { echo "Install $p first (see README)." >&2; exit 1; }; done
oldest=$(printf '2.8\n%s\n' "$(caddy version | sed 's/^v//; s/ .*//')" | sort -V | head -1)
[ "$oldest" = 2.8 ] || { echo "Caddy 2.8 or newer is needed (see README)." >&2; exit 1; }
id carhub >/dev/null || { echo "Install the car service first (see README)." >&2; exit 1; }

AUTHELIA=authelia AUTHELIA_DIR="$here/deploy/authelia" deploy/setup-mfa.sh "$host"
# the car service reads the one-time codes, so the sign-in service runs as the same user
chown -R carhub:carhub deploy/authelia

secret=$(sed -n 's/^PROXY_SECRET=//p' .env)
install -d -m 755 /etc/car-hub
printf 'CAR_HOST=%s\nPROXY_SECRET=%s\n' "$host" "$secret" > /etc/car-hub/https.env
chown root:carhub /etc/car-hub/https.env
chmod 640 /etc/car-hub/https.env

cat > /etc/systemd/system/car-hub-authelia.service <<UNIT
[Unit]
Description=Sign-in (Authelia) for hmg-car-hub
After=network-online.target
Wants=network-online.target

[Service]
User=carhub
ExecStart=$(command -v authelia) --config $here/deploy/authelia/configuration.yml
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT

install -d /etc/systemd/system/car-hub.service.d /etc/systemd/system/caddy.service.d
cat > /etc/systemd/system/car-hub.service.d/https.conf <<UNIT
[Service]
EnvironmentFile=/etc/car-hub/https.env
Environment=HOST=127.0.0.1
Environment=AUTHELIA_URL=http://127.0.0.1:9091/authelia
Environment=AUTHELIA_NOTICE=$here/deploy/authelia/notification.txt
UNIT
cat > /etc/systemd/system/caddy.service.d/car-hub.conf <<UNIT
[Service]
EnvironmentFile=/etc/car-hub/https.env
Environment=HUB_UPSTREAM=127.0.0.1:8082
Environment=AUTH_UPSTREAM=127.0.0.1:9091
Environment=CADDY_EXTRA=/etc/car-hub/caddy
ExecStart=
ExecStart=$(command -v caddy) run --config $here/deploy/Caddyfile --adapter caddyfile
ExecReload=
ExecReload=$(command -v caddy) reload --config $here/deploy/Caddyfile --adapter caddyfile --force
UNIT
install -d -m 755 /etc/car-hub/caddy

if [ "${2:-}" = --grafana ]; then
    install -m 644 deploy/grafana.caddy /etc/car-hub/caddy/grafana.caddy
    echo "Environment=GRAFANA_UPSTREAM=127.0.0.1:3001" >> /etc/systemd/system/caddy.service.d/car-hub.conf
    cat >> /etc/systemd/system/car-hub.service.d/https.conf <<UNIT
Environment=GRAFANA_URL=http://127.0.0.1:3001
Environment=GRAFANA_PUBLIC_URL=https://$host:3000
UNIT
    install -d /etc/systemd/system/grafana-server.service.d
    cat > /etc/systemd/system/grafana-server.service.d/car-hub.conf <<UNIT
[Service]
Environment=GF_SERVER_HTTP_ADDR=127.0.0.1
Environment=GF_SERVER_HTTP_PORT=3001
Environment=GF_SERVER_ROOT_URL=https://$host:3000
Environment=GF_SECURITY_COOKIE_SECURE=true
Environment=GF_AUTH_PROXY_ENABLED=true
Environment=GF_AUTH_PROXY_HEADER_NAME=X-Webauth-User
Environment=GF_AUTH_PROXY_AUTO_SIGN_UP=false
Environment=GF_AUTH_PROXY_WHITELIST=127.0.0.1
UNIT
else
    rm -f /etc/car-hub/caddy/grafana.caddy
fi

systemctl daemon-reload
# the packaged Authelia service uses its own configuration; ours replaces it
systemctl disable --now authelia.service 2>/dev/null || true
if [ "${2:-}" = --grafana ]; then systemctl restart grafana-server; fi
systemctl restart car-hub
systemctl enable car-hub-authelia caddy
systemctl restart car-hub-authelia caddy
echo "Done: https://$host"
