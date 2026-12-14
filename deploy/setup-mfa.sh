#!/usr/bin/env bash
# Usage: deploy/setup-mfa.sh car.example.com
# Creates the sign-in (user "admin") and secrets for the HTTPS setup. Nothing here goes into git.
set -euo pipefail
cd "$(dirname "$0")/.."
host=${1:?usage: deploy/setup-mfa.sh your.host.name}
out=deploy/authelia
inside=${AUTHELIA_DIR:-/config}   # where Authelia sees that folder; set it when not using Docker
if [[ $host != *.* || $host =~ ^[0-9.]+$ || $host == *:* ]]; then
    echo "Use a name with a dot, such as car.example.com or car.home.arpa (not an IP address)." >&2; exit 1
fi
[ ! -e $out/configuration.yml ] || { echo "$out already exists; delete it to start again." >&2; exit 1; }
password=${MFA_PASSWORD:-}
[ -n "$password" ] || { read -rsp "New password (12 or more characters): " password; echo; }
[ ${#password} -ge 12 ] || { echo "Too short." >&2; exit 1; }
hash=$(${AUTHELIA:-docker run --rm authelia/authelia:4.39 authelia} crypto hash generate argon2 --password "$password" | sed -n 's/^Digest: //p')
[ -n "$hash" ] || { echo "Could not hash the password." >&2; exit 1; }
random() { head -c 48 /dev/urandom | od -An -tx1 | tr -d ' \n'; }

umask 077
mkdir -p $out
sed -e "s|__HOST__|$host|g" -e "s|__DIR__|$inside|g" -e "s|__SESSION__|$(random)|" \
    -e "s|__STORAGE__|$(random)|" deploy/authelia.yml.template > $out/configuration.yml
printf "users:\n  admin:\n    displayname: admin\n    email: admin@%s\n    password: '%s'\n" "$host" "$hash" > $out/users.yml
touch .env
sed -i -e '/^CAR_HOST=/d' -e '/^PROXY_SECRET=/d' .env
printf 'CAR_HOST=%s\nPROXY_SECRET=%s\n' "$host" "$(random)" >> .env
echo "Done. Sign in as admin, then register your authenticator app when asked."
