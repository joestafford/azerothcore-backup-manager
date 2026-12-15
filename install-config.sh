#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
user=${SUDO_USER:?Run with sudo from the game account}
[[ $user != root && $(uname -m) == x86_64 ]]
echo '63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd  age-linux.tar.gz' | sha256sum -c -
cmp -s export.py /usr/local/sbin/wow-export || echo '2271d08b4d24d0bec5157f398afec87cc1debdc2ef31047e1abecbbc4bc1c211  /usr/local/sbin/wow-export' | sha256sum -c -
lib=/usr/local/lib/wow-config
units=/etc/systemd/system
for path in "$lib" /usr/local/sbin/wow-config "$units"/wow-config.{service,timer}; do
    if [[ -e $path || -L $path ]]; then echo "Already exists: $path"; exit 1; fi
done
install -d -m 755 "$lib"
tar -xOzf age-linux.tar.gz age/age > "$lib/age"
chmod 755 "$lib/age"
install -m 600 recipient.txt "$lib/"
printf '%s\n' "$user" > "$lib/user"
install -m 755 config_capture.py "$lib/"
install -m 755 wow-config /usr/local/sbin/
install -m 644 wow-config.service wow-config.timer "$units/"
install -m 700 /usr/local/sbin/wow-export "$lib/previous-export"
systemctl daemon-reload
systemctl start wow-config.service
install -m 755 export.py "$lib/new-export"
mv "$lib/new-export" /usr/local/sbin/wow-export
sudo -u wowpull sudo -n /usr/local/sbin/wow-export list | awk '{print $2}'
systemctl enable --now wow-config.timer
systemctl list-timers wow-config.timer --all
