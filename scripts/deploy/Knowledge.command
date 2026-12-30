#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
units=(chat-voyage-alert.service chat-voyage-alert.path)
scripts=(voyage_alert.py ../../src/librarian/usage/budget_alerts.py)
triggers=(chat-voyage-alert.path)
case "${1:-}" in
  --voyage-only) ;;
  "")
    units+=(chat-knowledge.service chat-knowledge-alert.service chat-knowledge.timer chat-discovery.service)
    scripts+=(discovery.py)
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
if [[ -f /etc/systemd/system/chat-voyage-alert.timer ]]; then
    systemctl disable --now chat-voyage-alert.timer
    rm -f /etc/systemd/system/chat-voyage-alert.timer
fi
systemctl daemon-reload
systemctl enable --now ${triggers[*]}
systemctl is-active ${triggers[*]}
echo Active release:
cat /var/lib/chat-deploy/current
echo
if [[ ${#triggers[@]} -gt 1 ]]; then systemctl start --no-block chat-knowledge.service; fi
'"
