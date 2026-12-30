#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
units=(chat-voyage-alert.service chat-voyage-alert.path)
scripts=(voyage_alert.py ../../src/librarian/usage/budget_alerts.py)
triggers=(chat-voyage-alert.path)
activity_units=(chat-activity.socket chat-activity@.service)
check=
health=
case "${1:-}" in
  --activity-only|--activity-check)
    units=("${activity_units[@]}")
    scripts=(activity_alert.py)
    triggers=(chat-activity.socket)
    if [[ $1 == --activity-check ]]; then
        [[ ${2:-} =~ ^[0-9a-f]{40}$ ]] || exit 2
        check=$2
        scripts+=(check-activity.sh)
    fi
    ;;
  --health-only)
    [[ ${2:-} =~ ^[0-9a-f]{40}$ ]] || exit 2
    health=$2
    units=(chat-health.service chat-health.timer)
    scripts=(bot_health.py)
    triggers=(chat-health.timer)
    ;;
  --voyage-only) ;;
  "")
    units+=(chat-knowledge.service chat-knowledge-alert.service chat-knowledge.timer chat-discovery.service)
    units+=("${activity_units[@]}")
    scripts+=(discovery.py activity_alert.py)
    triggers+=(chat-activity.socket)
    triggers+=(chat-knowledge.timer)
    ;;
  *) exit 2 ;;
esac
paths=("${units[@]}" "${scripts[@]}")
files=("${paths[@]##*/}")
digest=$(shasum -a 256 "${paths[@]}" | sed 's@  .*/@  @' | shasum -a 256 | cut -d' ' -f1)
remote=(ssh -o StrictHostKeyChecking=yes)
stage=$("${remote[@]}" vps 'set -e; test -s ~/.config/vps-backup/telegram.json; test -r /usr/local/lib/vps-backup/notify.py; umask 077; mktemp -d /tmp/chat-knowledge.XXXXXXXX')
[[ $stage =~ ^/tmp/chat-knowledge\.[a-zA-Z0-9]{8}$ ]] || exit 1
trap '"${remote[@]}" vps "cd $stage && rm -f -- ${files[*]} && rmdir $stage"' EXIT
scp -o StrictHostKeyChecking=yes -q "${paths[@]}" "vps:$stage/"
echo "Введите пароль sudo на VPS для установки служб ${triggers[*]}"
if [[ ${#triggers[@]} -gt 1 ]]; then echo "После установки начнётся обновление документов."; fi
"${remote[@]}" -t vps "sudo /bin/bash -c 'set -euo pipefail
umask 077
work=\$(mktemp -d /run/chat-knowledge.XXXXXXXX)
trap \"rm -rf -- \$work\" EXIT
cd \"\$work\"
for file in ${files[*]}; do cp --no-dereference $stage/\$file .; test -f \"\$file\"; test ! -L \"\$file\"; done
test \"\$(sha256sum ${files[*]} | sha256sum | cut -d\" \" -f1)\" = $digest
sed -i \"s/^User=@OPERATOR@\$/User=\$SUDO_UID/\" ${units[*]}
systemd-analyze verify ${units[*]}
install -d -m 0755 /usr/local/lib/chat-knowledge
install -m 0644 ${scripts[*]##*/} /usr/local/lib/chat-knowledge/
install -m 0644 ${units[*]} /etc/systemd/system/
if [[ ${triggers[0]} == chat-voyage-alert.path && -f /etc/systemd/system/chat-voyage-alert.timer ]]; then
    systemctl disable --now chat-voyage-alert.timer
    rm -f /etc/systemd/system/chat-voyage-alert.timer
fi
systemctl daemon-reload
if [[ -n \"$health\" ]]; then
    systemctl start chat-deploy.service
    test \"\$(cat /var/lib/chat-deploy/current)\" = \"$health\"
fi
systemctl enable --now ${triggers[*]}
systemctl is-active ${triggers[*]}
if [[ -n \"$health\" ]]; then
    systemctl start chat-health.service
    cat /run/chat-bot-health.json
    echo
    echo Health monitor active for $health
fi
echo Active release:
cat /var/lib/chat-deploy/current
echo
if [[ -n \"$check\" ]]; then /bin/bash ./check-activity.sh $check; fi
if [[ ${#triggers[@]} -gt 1 ]]; then systemctl start --no-block chat-knowledge.service; fi
'"
