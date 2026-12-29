#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
files=(deploy.py chat-deploy.service chat-deploy.timer)
digest=$(shasum -a 256 "${files[@]}" | shasum -a 256 | cut -d' ' -f1)
stage=$(ssh -o StrictHostKeyChecking=yes vps 'umask 077; mktemp -d /tmp/chat-deploy.XXXXXXXX')
[[ $stage =~ ^/tmp/chat-deploy\.[a-zA-Z0-9]{8}$ ]] || exit 1
trap 'ssh -o StrictHostKeyChecking=yes vps "rm -f -- $stage/deploy.py $stage/chat-deploy.service $stage/chat-deploy.timer; rmdir $stage"' EXIT
scp -o StrictHostKeyChecking=yes -q "${files[@]}" "vps:$stage/"
echo "Введите пароль sudo для VPS. После проверки CI бот будет обновлён и перезапущен."
ssh -o StrictHostKeyChecking=yes -t vps "sudo /bin/bash -c 'set -euo pipefail
umask 077
work=\$(mktemp -d /run/chat-deploy.XXXXXXXX)
trap \"rm -rf -- \$work\" EXIT
cd \"\$work\"
for file in ${files[*]}; do cp --no-dereference $stage/\$file .; test -f \"\$file\"; test ! -L \"\$file\"; done
test \"\$(sha256sum ${files[*]} | sha256sum | cut -d\" \" -f1)\" = $digest
systemd-analyze verify chat-deploy.service chat-deploy.timer
install -D -m 0644 deploy.py /usr/local/lib/chat-deploy/deploy.py
install -m 0644 chat-deploy.service chat-deploy.timer /etc/systemd/system/
systemctl daemon-reload
systemctl start chat-deploy.service || { journalctl -u chat-deploy.service -n 12 --no-pager; exit 1; }
systemctl enable --now chat-deploy.timer
systemctl is-active chat-deploy.timer
echo Current release:
cat /var/lib/chat-deploy/current
echo
docker ps --filter label=com.docker.compose.project=telegram-chat-production --format \"{{.Names}} {{.Status}}\"
journalctl -u chat-deploy.service -n 8 --no-pager
'"
echo "Таймер установлен."
