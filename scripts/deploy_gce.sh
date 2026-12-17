#!/usr/bin/env bash
# Deploy to a Google Compute Engine VM (works on the free e2-micro) with
# Docker Compose and automatic HTTPS. Run from your machine, after
# `gcloud auth login`; safe to re-run for every update:
#
#   GCE_INSTANCE=my-vm GCE_ZONE=us-central1-f bash scripts/deploy_gce.sh
#
# - Prepares the VM once: 2 GB swap, Docker, log rotation.
# - Builds the image here (for linux/amd64) and copies it to the VM, so the
#   small VM never builds.
# - Creates the server .env on the VM, with secrets generated there: they
#   never leave the VM. Existing values are kept on later deploys.
# - DOMAIN defaults to <ip>.sslip.io, a free name for the VM's IP address.
set -euo pipefail
cd "$(dirname "$0")/.."

: "${GCE_INSTANCE:?Set GCE_INSTANCE to the VM name}"
: "${GCE_ZONE:?Set GCE_ZONE to the VM zone, e.g. us-central1-f}"
APP_DIR=${APP_DIR:-/opt/running-performance}
IMAGE=running-performance-backend:deploy
COMPOSE="docker compose -f compose.yml -f compose.deploy.yml"

vm() {
  gcloud compute ssh "$GCE_INSTANCE" --zone "$GCE_ZONE" --quiet --command "$1"
}

IP=$(gcloud compute instances describe "$GCE_INSTANCE" --zone "$GCE_ZONE" \
  --format='get(networkInterfaces[0].accessConfigs[0].natIP)')
DOMAIN=${DOMAIN:-${IP//./-}.sslip.io}
echo "==> Deploying to https://$DOMAIN"

echo "==> Preparing the VM"
vm "sudo APP_DIR='$APP_DIR' bash -s" <<'SETUP'
set -euo pipefail
if ! swapon --show=NAME --noheadings | grep -qx /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
  echo "Added 2 GB of swap"
fi
if ! docker compose version >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -y -q docker.io docker-compose-v2 ||
    apt-get install -y -q docker.io docker-compose
fi
if [ ! -f /etc/docker/daemon.json ]; then
  echo '{"log-driver": "local", "log-opts": {"max-size": "10m", "max-file": "3"}}' \
    >/etc/docker/daemon.json
  systemctl restart docker
fi
systemctl enable --now docker >/dev/null
mkdir -p "$APP_DIR/scripts"
docker compose version
SETUP

echo "==> Building the image (linux/amd64)"
docker buildx build --platform linux/amd64 -f backend/Dockerfile -t "$IMAGE" --load .

echo "==> Copying the image and the Compose files"
docker save "$IMAGE" | gzip -1 |
  vm "gunzip | sudo docker load && sudo docker tag $IMAGE backend:latest"
tar -cz compose.yml compose.deploy.yml scripts/generate_env.py |
  vm "sudo tar -xz -C '$APP_DIR'"

echo "==> Starting"
vm "cd '$APP_DIR' && sudo python3 scripts/generate_env.py --domain '$DOMAIN' &&
  sudo $COMPOSE up -d --no-build --remove-orphans --wait proxy backend &&
  sudo docker image prune -f >/dev/null && sudo $COMPOSE ps"

echo "==> Checking https://$DOMAIN"
for _ in $(seq 1 30); do
  if curl -fsS "https://$DOMAIN/api/v1/utils/health-check/" >/dev/null 2>&1; then
    echo "Live: https://$DOMAIN"
    exit 0
  fi
  sleep 5
done
echo "Not reachable over HTTPS yet: check the proxy log with"
echo "  gcloud compute ssh $GCE_INSTANCE --zone $GCE_ZONE --command 'cd $APP_DIR && sudo $COMPOSE logs proxy'"
exit 1
