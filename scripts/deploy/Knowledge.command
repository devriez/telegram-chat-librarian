#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
files=(chat-knowledge.service chat-knowledge-alert.service chat-knowledge.timer)
digest=$(shasum -a 256 "${files[@]}" | shasum -a 256 | cut -d' ' -f1)
remote=(ssh -o StrictHostKeyChecking=yes)
stage=$("${remote[@]}" vps 'set -e; test -s ~/.config/vps-backup/telegram.json; test -r /usr/local/lib/vps-backup/notify.py; umask 077; mktemp -d /tmp/chat-knowledge.XXXXXXXX')
[[ $stage =~ ^/tmp/chat-knowledge\.[a-zA-Z0-9]{8}$ ]] || exit 1
trap '"${remote[@]}" vps "rm -f -- $stage/chat-knowledge.service $stage/chat-knowledge-alert.service $stage/chat-knowledge.timer; rmdir $stage"' EXIT
scp -o StrictHostKeyChecking=yes -q "${files[@]}" "vps:$stage/"
echo "Введите пароль sudo на VPS для установки еженедельного обновления и запуска первой проверки."
"${remote[@]}" -t vps "sudo /bin/bash -c 'set -euo pipefail
umask 077
work=\$(mktemp -d /run/chat-knowledge.XXXXXXXX)
trap \"rm -rf -- \$work\" EXIT
cd \"\$work\"
for file in ${files[*]}; do cp --no-dereference $stage/\$file .; test -f \"\$file\"; test ! -L \"\$file\"; done
test \"\$(sha256sum ${files[*]} | sha256sum | cut -d\" \" -f1)\" = $digest
sed -i \"s/^User=@OPERATOR@\$/User=\$SUDO_UID/\" chat-knowledge-alert.service
systemd-analyze verify ${files[*]}
install -m 0644 ${files[*]} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now chat-knowledge.timer
systemctl list-timers chat-knowledge.timer --no-pager
echo Active release:
cat /var/lib/chat-deploy/current
echo
systemctl start --no-block chat-knowledge.service
'"
