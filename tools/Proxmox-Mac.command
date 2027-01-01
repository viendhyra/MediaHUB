#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
echo 'Прямое подключение только для чтения. Нужен адрес узла Proxmox, НЕ Debian.'
read -rp 'IPv4 узла Proxmox: ' host
[[ "$host" =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.) ]] && [[ "$host" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || exit 1
umask 077
dir=$(mktemp -d /tmp/mh-pve.XXXXXXXX)
sock="$dir/ssh"
target="root@$host"
trap 'ssh -S "$sock" -O exit "$target" 2>/dev/null || true; rmdir "$dir" || true' EXIT
ssh -o ForwardAgent=no -o StrictHostKeyChecking=ask -o ConnectTimeout=8 -MS "$sock" -fN "$target"
remote=$(ssh -S "$sock" "$target" 'test -x /usr/sbin/qm && mktemp -d /root/mh-disk.XXXXXXXX')
[[ "$remote" =~ ^/root/mh-disk\.[a-zA-Z0-9]+$ ]] || exit 1
ssh -S "$sock" "$target" "umask 077; cat > '$remote/pve_disk.py'" < pve_disk.py
if [[ -x /usr/bin/ruby && -f choose.rb ]]; then
  /usr/bin/ruby choose.rb "$sock" "$target" "$remote"
  exit $?
fi
ssh -t -S "$sock" "$target" "cd '$remote' && python3 pve_disk.py"
