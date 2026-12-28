#!/usr/bin/env bash
# SupportBot: one-command deploy on a Linux server (Ubuntu/Debian tested), first install and every update.
#
#   ./deploy.sh --domain bot.example.com --email you@example.com   # first time, with HTTPS (needed for phone calls)
#   ./deploy.sh                                                    # later updates: pull, back up, rebuild, restart
#
# Options:
#   --domain NAME     Public domain pointing at this server. Adds Caddy for HTTPS on ports 80/443
#                     (automatic Let's Encrypt certificate; WebSockets for phone calls work through it).
#   --behind-proxy    Your server already runs a web server (nginx) on ports 80/443: skip Caddy, keep the app on
#                     127.0.0.1 and write nginx-supportbot.conf for it (HTTPS via certbot). Remembered in .env.
#   --email ADDRESS   Super admin login email on the first run (also used for the certificate).
#   --port N          Port for the app on this server (default 8080; written to .env as WEB_PORT).
#   --no-pull         Deploy the code as it is; skip `git pull`.
#   --no-backup       Skip the database backup taken before an update.
#   --install-docker  Install Docker Engine + compose plugin if missing (uses get.docker.com; needs root/sudo).
#   -h, --help        Show this help.
#
# The database needs no manual step: on the first start Postgres creates the database, its extensions and the
# app's own (non-superuser) role from docker/postgres/init.sh, the API then creates every table (alembic
# upgrade head) and the super admin, and this script checks all three before it reports success.
# First run creates .env with random secrets (JWT_SECRET, APP_MASTER_KEY, database passwords, super admin
# password) and APP_ENV=production. Keep .env safe and backed up: APP_MASTER_KEY decrypts stored secrets.
# Later runs never overwrite .env; edit it by hand and run ./deploy.sh again.
set -Eeuo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"

DOMAIN="" EMAIL="" PORT_ARG="" PROXY=0 PULL=1 BACKUP=1 INSTALL_DOCKER=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="${2:-}"; shift 2 ;;
    --email) EMAIL="${2:-}"; shift 2 ;;
    --port) PORT_ARG="${2:-}"; shift 2 ;;
    --behind-proxy) PROXY=1; shift ;;
    --no-pull) PULL=0; shift ;;
    --no-backup) BACKUP=0; shift ;;
    --install-docker) INSTALL_DOCKER=1; shift ;;
    -h|--help) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)"; exit 1 ;;
  esac
done

say()  { printf '\n\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }
trap 'die "Deploy failed on line $LINENO (see the message above). Logs: docker compose logs --tail=100"' ERR

rand() { local s; s="$(openssl rand -base64 96 | tr -dc 'A-Za-z0-9')"; printf '%s' "${s:0:${1:-32}}"; }
fernet() { openssl rand -base64 32 | tr '+/' '-_'; }
setenv() {  # setenv KEY VALUE: replace the line or append it
  local k="$1" v="$2"
  if grep -qE "^#? *${k}=" .env; then
    awk -v k="$k" -v v="$v" 'BEGIN{done=0} $0 ~ "^#? *"k"=" && !done {print k"="v; done=1; next} {print}' .env > .env.tmp
    cat .env.tmp > .env && rm -f .env.tmp   # rewrite in place so .env keeps its 600 permissions
  else
    printf '%s=%s\n' "$k" "$v" >> .env
  fi
}
getenv() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true; }

# ---- 1. Docker ---------------------------------------------------------------------------------------
say "Checking Docker"
if ! command -v docker >/dev/null 2>&1; then
  if [[ $INSTALL_DOCKER -eq 1 ]]; then
    command -v curl >/dev/null || die "curl is needed to install Docker"
    curl -fsSL https://get.docker.com | sh
    command -v systemctl >/dev/null && sudo systemctl enable --now docker || true
  else
    die "Docker is not installed. Run again with --install-docker, or install Docker Engine + compose plugin."
  fi
fi
DOCKER=(docker)
if ! docker info >/dev/null 2>&1; then
  if sudo -n docker info >/dev/null 2>&1 || sudo docker info >/dev/null 2>&1; then DOCKER=(sudo docker)
  else die "Cannot talk to Docker. Is the service running? (sudo systemctl start docker)"; fi
fi
"${DOCKER[@]}" compose version >/dev/null 2>&1 || die "The docker compose plugin is missing (apt install docker-compose-plugin)."
command -v openssl >/dev/null || die "openssl is needed (apt install openssl)."

# ---- 2. Code -----------------------------------------------------------------------------------------
if [[ $PULL -eq 1 && -d .git ]]; then
  say "Pulling the latest code"
  if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
    warn "Local changes in tracked files; skipping git pull (use --no-pull to silence this)."
  else
    git pull --ff-only
  fi
fi

# ---- 3. .env (DEPLOY_DOMAIN remembers --domain for later runs) -----------------------------------------------------------------------------------------
FIRST_RUN=0
if [[ ! -f .env ]]; then
  FIRST_RUN=1
  say "Creating .env with fresh secrets"
  [[ -f .env.example ]] || die ".env.example is missing"
  cp .env.example .env
  chmod 600 .env
  if [[ -z "$EMAIL" ]]; then
    if [[ -t 0 ]]; then read -rp "Super admin email: " EMAIL; fi
    [[ -n "$EMAIL" ]] || die "Pass --email you@example.com (the super admin login)."
  fi
  SUPER_PW="$(rand 20)"
  setenv APP_ENV production
  setenv JWT_SECRET "$(rand 64)"
  setenv APP_MASTER_KEY "$(fernet)"
  setenv SUPERADMIN_EMAIL "$EMAIL"
  setenv SUPERADMIN_PASSWORD "$SUPER_PW"
  setenv ALLOW_FAKE_LLM false
  setenv POSTGRES_PASSWORD "$(rand 32)"
  setenv APP_DB_PASSWORD "$(rand 32)"
  setenv LOG_FORMAT json
  [[ -n "$DOMAIN" ]] && setenv PUBLIC_BASE_URL "https://$DOMAIN"
  [[ -n "$DOMAIN" ]] && setenv CORS_ORIGINS "[\"https://$DOMAIN\"]"
else
  say "Using the existing .env"
  OLD_DOMAIN="$(getenv DEPLOY_DOMAIN)"
  if [[ -n "$DOMAIN" && "$DOMAIN" != "$OLD_DOMAIN" ]]; then
    # New or changed domain: switch every setting that holds it (webhook address, allowed origin).
    [[ -n "$OLD_DOMAIN" ]] && warn "Changing the domain from $OLD_DOMAIN to $DOMAIN."
    setenv PUBLIC_BASE_URL "https://$DOMAIN"
    setenv CORS_ORIGINS "[\"https://$DOMAIN\"]"
  fi
  [[ "$(getenv APP_ENV)" == "production" ]] || warn "APP_ENV is not 'production' in .env."
fi
[[ -n "$PORT_ARG" ]] && setenv WEB_PORT "$PORT_ARG"
[[ -z "$EMAIL" ]] && EMAIL="$(getenv SUPERADMIN_EMAIL)"

# ---- 4. HTTPS (Caddy) --------------------------------------------------------------------------------
COMPOSE=("${DOCKER[@]}" compose -f docker-compose.yml)
if [[ -n "$DOMAIN" ]]; then setenv DEPLOY_DOMAIN "$DOMAIN"; else DOMAIN="$(getenv DEPLOY_DOMAIN)"; fi
if [[ $PROXY -eq 1 ]]; then setenv DEPLOY_PROXY 1; elif [[ "$(getenv DEPLOY_PROXY)" == "1" ]]; then PROXY=1; fi
if [[ $PROXY -eq 1 ]]; then
  say "Behind your existing web server: the app listens on 127.0.0.1 only"
  setenv WEB_HOST 127.0.0.1
  rm -rf docker/caddy
elif [[ -n "$DOMAIN" ]]; then
  say "HTTPS for $DOMAIN (Caddy)"
  mkdir -p docker/caddy
  {
    [[ -n "$EMAIL" ]] && printf '{\n\temail %s\n}\n\n' "$EMAIL"
    cat <<EOF
$DOMAIN {
	encode gzip
	reverse_proxy web:80
}
EOF
  } > docker/caddy/Caddyfile
  cat > docker/caddy/compose.yml <<EOF
# Written by deploy.sh: HTTPS in front of the web container. Certificates live in the caddy_data volume.
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443", "443:443/udp"]
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    depends_on: [web]
    restart: unless-stopped
volumes:
  caddy_data:
  caddy_config:
EOF
  COMPOSE+=(-f docker/caddy/compose.yml)
  setenv WEB_HOST 127.0.0.1
fi

# ---- 4b. Ports: never collide with something else already running on this server ----------------------
in_use() {  # in_use PORT: something listens on it (and it is not one of this install's containers)
  local p="$1"
  if command -v ss >/dev/null 2>&1; then ss -ltnH "sport = :$p" 2>/dev/null | grep -q . || return 1
  else (exec 3<>"/dev/tcp/127.0.0.1/$p") 2>/dev/null || return 1; fi
  "${COMPOSE[@]}" ps --format '{{.Ports}}' 2>/dev/null | grep -qE "(:|^)$p->" && return 1
  return 0
}
PORT="$(getenv WEB_PORT)"; PORT="${PORT:-8080}"
if in_use "$PORT"; then
  [[ -n "$PORT_ARG" ]] && die "Port $PORT is already used by another program on this server. Pick another with --port."
  for try in $(seq 8081 8199); do in_use "$try" || { NEWPORT="$try"; break; }; done
  [[ -n "${NEWPORT:-}" ]] || die "No free port found between 8081 and 8199; pass one with --port."
  warn "Port $PORT is already used by another program; using $NEWPORT instead (saved as WEB_PORT in .env)."
  PORT="$NEWPORT"; setenv WEB_PORT "$PORT"
fi
if [[ -n "$DOMAIN" && $PROXY -eq 0 ]]; then
  for p in 80 443; do
    in_use "$p" && die "Port $p is used by another program (often nginx or apache), so HTTPS cannot start here.
   Either stop that program, or run without --domain and point your existing web server at http://127.0.0.1:$PORT
   (with WebSocket upgrade enabled). For nginx, run:  ./deploy.sh --behind-proxy"
  done
fi

# ---- 5. Database: a new .env must start with a new database -------------------------------------------
# The database passwords are set only when the data volume is first created. A volume left from an earlier
# install would not accept the new passwords in a freshly generated .env, so stop with a clear message.
PROJECT="$("${COMPOSE[@]}" config 2>/dev/null | awk '/^name:/{print $2; exit}')"
PROJECT="${PROJECT:-$(basename "$ROOT" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')}"
if [[ $FIRST_RUN -eq 1 ]] && "${DOCKER[@]}" volume inspect "${PROJECT}_pgdata" >/dev/null 2>&1; then
  mv .env ".env.new-$(date +%s)"
  die "A database from an earlier install exists (volume ${PROJECT}_pgdata) and would not match the new passwords.
   Either put that install's old .env back here and rerun, or delete the old data for a clean start:
     ${DOCKER[*]} compose down -v      # deletes ALL data of that install
   then rerun ./deploy.sh."
fi

# ---- 6. Backup before an update ----------------------------------------------------------------------
if [[ $FIRST_RUN -eq 0 && $BACKUP -eq 1 ]] && "${COMPOSE[@]}" ps --status running postgres 2>/dev/null | grep -q postgres; then
  say "Backing up the database before the update"
  mkdir -p backups
  F="backups/pre-deploy-$(date +%Y%m%d-%H%M%S).sql.gz"
  "${COMPOSE[@]}" exec -T postgres pg_dump -U postgres -d supportbot | gzip > "$F"
  echo "Saved $F ($(du -h "$F" | cut -f1))"
fi

# ---- 7. Build and start ------------------------------------------------------------------------------
say "Building images (a few minutes the first time)"
"${COMPOSE[@]}" build --pull

say "Starting services (database migrations run automatically)"
"${COMPOSE[@]}" up -d --remove-orphans

say "Waiting for the API to be healthy"
for i in $(seq 1 60); do
  state="$("${DOCKER[@]}" inspect -f '{{.State.Health.Status}}' "$("${COMPOSE[@]}" ps -q api)" 2>/dev/null || echo starting)"
  [[ "$state" == "healthy" ]] && break
  [[ $i -eq 60 ]] && { "${COMPOSE[@]}" logs --tail=60 api; die "API did not become healthy."; }
  sleep 3
done
# nginx resolves the api address at start; restart it so it never points at an old container.
"${COMPOSE[@]}" restart web >/dev/null

sleep 2
code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/health" || true)"
[[ "$code" == "200" ]] || die "Health check on port $PORT returned '$code'."
"${DOCKER[@]}" image prune -f >/dev/null 2>&1 || true

# ---- 8. Check the database -----------------------------------------------------------------------------
say "Checking the database"
psqlq() { "${COMPOSE[@]}" exec -T postgres psql -U postgres -d supportbot -Atc "$1"; }
MIG="$(psqlq "select version_num from alembic_version" 2>/dev/null || true)"
TABLES="$(psqlq "select count(*) from information_schema.tables where table_schema='public'" 2>/dev/null || true)"
APPROLE="$(psqlq "select rolname from pg_roles where rolname='$(getenv APP_DB_USER || true)' and not rolsuper" 2>/dev/null || true)"
VECTOR="$(psqlq "select extversion from pg_extension where extname='vector'" 2>/dev/null || true)"
SUPERS="$(psqlq "select count(*) from users where is_super_admin" 2>/dev/null || true)"
[[ -n "$MIG" && "${TABLES:-0}" -gt 10 ]] || die "Database tables are missing (migration '${MIG:-none}', ${TABLES:-0} tables). See: docker compose logs api"
[[ -n "$VECTOR" ]] || die "The pgvector extension is missing in the database."
[[ -n "$APPROLE" ]] || warn "App database role not found or is a superuser; row-level security needs a non-superuser role."
[[ "${SUPERS:-0}" -ge 1 ]] || die "No super admin was created. Check SUPERADMIN_EMAIL / SUPERADMIN_PASSWORD in .env."
echo "   Migration $MIG, $TABLES tables, pgvector $VECTOR, app role ${APPROLE:-?}, super admin ready."

# ---- 9. Done -----------------------------------------------------------------------------------------
IP="$( (hostname -I 2>/dev/null || true) | awk '{print $1}')"
URL="http://${IP:-your-server-ip}:$PORT"
[[ -n "$DOMAIN" && $PROXY -eq 0 ]] && URL="https://$DOMAIN"
[[ $PROXY -eq 1 ]] && URL="http://127.0.0.1:$PORT"
say "SupportBot is running: $URL"
echo "   Admin:    $URL/login"
echo "   API docs: $URL/api/docs"
if [[ -z "$(getenv DEPLOY_DONE)" ]]; then   # until the first successful deploy (a failed first run printed nothing)
  echo
  echo "   Super admin: $(getenv SUPERADMIN_EMAIL)"
  echo "   Password:    $(getenv SUPERADMIN_PASSWORD)"
  echo "   (Shown once; it is also in .env as SUPERADMIN_PASSWORD. Change it under My account after signing in.)"
  echo "   Back up .env somewhere safe: APP_MASTER_KEY is needed to read stored secrets."
fi
if [[ $PROXY -eq 1 ]]; then
  NAME="${DOMAIN:-_}"
  cat > nginx-supportbot.conf <<EOF
# Written by deploy.sh: nginx site for SupportBot. Install it with the commands deploy.sh printed.
server {
    listen 80;
    server_name $NAME;
    client_max_body_size 50m;

    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;          # WebSockets: chat widget and phone call audio
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 3600s;                         # long phone calls
        proxy_send_timeout 3600s;
        proxy_buffering off;
    }
}
EOF
  echo
  echo "   Your web server must send $NAME to http://127.0.0.1:$PORT. For nginx (once):"
  echo "     sudo cp $ROOT/nginx-supportbot.conf /etc/nginx/sites-available/supportbot"
  echo "     sudo ln -sf /etc/nginx/sites-available/supportbot /etc/nginx/sites-enabled/supportbot"
  echo "     sudo nginx -t && sudo systemctl reload nginx"
  echo "     sudo certbot --nginx -d $NAME        # free HTTPS certificate (apt install certbot python3-certbot-nginx)"
  echo "   Rerun the cp + reload lines if the port above ever changes."
  [[ -n "$DOMAIN" ]] && echo "   Phone webhooks then use https://$DOMAIN, e.g. Twilio voice: https://$DOMAIN/api/v1/webhooks/twilio/voice"
elif [[ -n "$DOMAIN" ]]; then
  echo
  echo "   Phone webhooks use $URL, e.g. Twilio voice: $URL/api/v1/webhooks/twilio/voice"
  echo "   DNS for $DOMAIN must point at this server and ports 80/443 must be open for the certificate."
else
  echo
  warn "No --domain given: plain HTTP only. Phone providers need HTTPS; run again with --domain your.domain."
fi
setenv DEPLOY_DONE "$(date +%Y-%m-%dT%H:%M:%S)"
