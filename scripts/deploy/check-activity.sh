#!/bin/bash
# Called only by the explicit --activity-check mode after installing the socket.
set -euo pipefail
expected=$1
[[ $expected =~ ^[0-9a-f]{40}$ ]]
state=/var/lib/chat-deploy
base=/opt/projects/chat-bot
# Reuse the normal CI-gated release path and its rollback protection.
systemctl start chat-deploy.service
if [[ $(cat "$state/current") != "$expected" ]]; then
    echo "Expected release is not active. No test sent." >&2
    exit 1
fi
compose=(docker compose --project-directory "$base" --env-file "$base/.env.vps" -f "$state/compose.vps.yaml" --profile live)
cid=$("${compose[@]}" ps -q bot)
[[ $cid =~ ^[0-9a-f]{12,64}$ ]]
# An already deployed collector needs to discover the new socket.
if ! docker logs --tail 200 "$cid" 2>&1 | grep -F 'Activity alerts enabled.' >/dev/null; then
    "${compose[@]}" restart --no-deps bot
fi
for i in {1..60}; do
    logs=$(docker logs --tail 200 "$cid" 2>&1)
    if [[ $logs == *"Activity alerts enabled."* && $logs == *"Waiting for Telegram messages from group "* ]]; then
        [[ $(cat "$state/current") == "$expected" ]]
        [[ $("${compose[@]}" ps -q bot) == "$cid" ]]
        docker exec "$cid" python -c 'from src.librarian.usage.activity import notify
from src.librarian.settings import DATA_DIR
notify(DATA_DIR / "activity.sock", 0, [(600, 10, 0, 0, 0)])'
        echo "Activity notification confirmed for $expected"
        exit 0
    fi
    sleep 2
done
echo "Collector not ready. No test sent." >&2
exit 1
