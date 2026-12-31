#!/bin/sh
# lanxang-updates-setup.sh - set a machine up for Lanxang's Updates section. Run as root, once per machine;
# safe to run again (keys are replaced, nothing is added twice).
#
#   --read-key 'ssh-ed25519 AAAA... lanxang-updates'   see updates: user lanxang-updates, whose key may run only
#                                                     /usr/local/bin/lanxang-update-status (read-only, no root)
#   --apply-key 'ssh-ed25519 AAAA... lanxang-apply'    also install updates and restart: user lanxang-apply, whose
#                                                     key may run only /usr/local/sbin/lanxang-apply, and one sudo
#                                                     rule for that one root-owned script
#   --drives                                           also show the drives: installs smartmontools if it is missing and
#                                                     a root timer that runs /usr/local/sbin/lanxang-drives every 15
#                                                     minutes (it only reads; works alone on a machine already set up)
#   --remove-drives                                    undo the drives part
#   --remove-apply                                     undo the apply part (the read-only part stays)
#   --from <folder>                                    take the scripts from this folder instead of downloading them
#
# Lanxang's Setup tab shows this command with its keys filled in:
#   curl -fsSL https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/v<your version>/tools/lanxang-updates-setup.sh \
#     | sudo sh -s -- --read-key '...' --apply-key '...'
set -eu
[ -z "${LANXANG_TEST_BIN:-}" ] || PATH=$LANXANG_TEST_BIN
REF=v2.10.0                               # this release (a test keeps it equal to lanxang.__version__)
BASE=https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/$REF/tools
read_key='' apply_key='' remove='' from='' drives='' remove_drives=''

die() {
    echo "lanxang setup: $1" >&2
    exit 2
}

valid_key() {                            # one ed25519 public key; nothing that could add key options or lines
    printf '%s' "$1" | grep -Eqx 'ssh-ed25519 [A-Za-z0-9+/=]+( [A-Za-z0-9@._-]+)?' && [ "$(printf '%s' "$1" | wc -l)" -eq 0 ]
}

while [ $# -gt 0 ]; do
    case $1 in
        --read-key) [ $# -ge 2 ] || die "--read-key needs a key"; read_key=$2; shift 2 ;;
        --apply-key) [ $# -ge 2 ] || die "--apply-key needs a key"; apply_key=$2; shift 2 ;;
        --remove-apply) remove=1; shift ;;
        --drives) drives=1; shift ;;
        --remove-drives) remove_drives=1; shift ;;
        --from) [ $# -ge 2 ] || die "--from needs a folder"; from=$2; shift 2 ;;
        *) die "unknown option: $1" ;;
    esac
done
[ -z "$apply_key" ] || [ -n "$read_key" ] || die "--apply-key needs --read-key too"
[ -n "$read_key$remove$drives$remove_drives" ] || die "give --read-key (and --apply-key to allow installing), --drives, or --remove-apply"
[ -z "$drives" ] || [ -z "$remove_drives" ] || die "--drives and --remove-drives don't go together"
[ -z "$read_key" ] || valid_key "$read_key" || die "--read-key isn't one ssh-ed25519 public key"
[ -z "$apply_key" ] || valid_key "$apply_key" || die "--apply-key isn't one ssh-ed25519 public key"
[ -z "${LANXANG_TEST_CHECK_ONLY:-}" ] || { echo "arguments ok"; exit 0; }
[ "$(id -u)" = 0 ] || die "run this as root (sudo)"

fetch() {                                # fetch <script> <destination>: root-owned, mode 755
    if [ -n "$from" ]; then
        install -m 755 -o root -g root "$from/$1" "$2"
    else
        curl -fsSL "$BASE/$1" -o "$2.new"
        chown root:root "$2.new"
        chmod 755 "$2.new"
        mv "$2.new" "$2"
    fi
}

user_with_key() {                        # user_with_key <user> <forced command> <key>
    id "$1" >/dev/null 2>&1 || useradd --system --create-home --shell /bin/sh "$1"   # sshd runs the command via its shell
    passwd -l "$1" >/dev/null 2>&1 || true
    home=$(getent passwd "$1" | cut -d: -f6)
    group=$(id -gn "$1")
    install -d -m 700 -o "$1" -g "$group" "$home/.ssh"
    printf 'command="%s",restrict %s\n' "$2" "$3" > "$home/.ssh/authorized_keys"
    chown "$1:$group" "$home/.ssh/authorized_keys"
    chmod 600 "$home/.ssh/authorized_keys"
}

if [ -n "$remove" ]; then
    rm -f /etc/sudoers.d/lanxang-apply /usr/local/sbin/lanxang-apply
    rm -rf /var/lib/lanxang-apply
    tries=0
    while id lanxang-apply >/dev/null 2>&1; do         # a session that is still ending keeps the user busy a moment
        pkill -u lanxang-apply 2>/dev/null || true
        userdel -r lanxang-apply 2>/dev/null && break
        tries=$((tries + 1))
        [ "$tries" -lt 10 ] || { pkill -KILL -u lanxang-apply 2>/dev/null || true; userdel -r -f lanxang-apply; break; }
        sleep 1
    done
    echo "lanxang setup: install rights removed on $(uname -n)"
fi

if [ -n "$read_key" ]; then
    fetch lanxang-update-status /usr/local/bin/lanxang-update-status
    user_with_key lanxang-updates /usr/local/bin/lanxang-update-status "$read_key"
    echo "lanxang setup: read-only access ready on $(uname -n)"
fi

if [ -n "$apply_key" ]; then
    if ! command -v sudo >/dev/null 2>&1; then      # Proxmox and minimal installs come without it
        if command -v apt-get >/dev/null 2>&1; then
            apt-get install -y sudo >/dev/null
        elif command -v dnf >/dev/null 2>&1; then
            dnf -y install sudo >/dev/null
        else
            die "install sudo first"
        fi
    fi
    install -d -m 755 /usr/local/sbin
    fetch lanxang-apply /usr/local/sbin/lanxang-apply
    user_with_key lanxang-apply /usr/local/sbin/lanxang-apply "$apply_key"
    rule=/etc/sudoers.d/lanxang-apply
    printf 'lanxang-apply ALL=(root) NOPASSWD: /usr/local/sbin/lanxang-apply\n' > "$rule.new"
    chmod 440 "$rule.new"
    if visudo -cf "$rule.new" >/dev/null; then
        mv "$rule.new" "$rule"
    else
        rm -f "$rule.new"
        die "sudo refused the rule - nothing else changed"
    fi
    echo "lanxang setup: installing updates allowed on $(uname -n) (one sudo rule, one script)"
fi

unit=/etc/systemd/system/lanxang-drives
store=/var/lib/lanxang-drives
if [ -n "$remove_drives" ]; then
    systemctl disable --now lanxang-drives.timer >/dev/null 2>&1 || true
    rm -f "$unit.timer" "$unit.service" /usr/local/sbin/lanxang-drives
    rm -rf "$store"
    systemctl daemon-reload
    echo "lanxang setup: drives helper removed on $(uname -n)"
fi

if [ -n "$drives" ]; then
    id lanxang-updates >/dev/null 2>&1 || die "--drives needs the read-only part first (--read-key)"
    command -v systemctl >/dev/null 2>&1 || die "--drives needs systemd"
    if ! command -v smartctl >/dev/null 2>&1; then
        if command -v apt-get >/dev/null 2>&1; then
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends smartmontools >/dev/null </dev/null
        elif command -v dnf >/dev/null 2>&1; then
            dnf -y install smartmontools >/dev/null </dev/null
        else
            die "install smartmontools first"
        fi
    fi
    install -d -m 755 /usr/local/sbin
    fetch lanxang-drives /usr/local/sbin/lanxang-drives
    [ -n "$read_key" ] || fetch lanxang-update-status /usr/local/bin/lanxang-update-status
    install -d -m 750 -o root -g "$(id -gn lanxang-updates)" "$store"       # serial numbers: for Lanxang's user only
    cat > "$unit.service" <<'EOF_SERVICE'
[Unit]
Description=Read drive health for Lanxang (read-only)

[Service]
Type=oneshot
ExecStart=/bin/sh -c '/usr/local/sbin/lanxang-drives > /var/lib/lanxang-drives/new && mv /var/lib/lanxang-drives/new /var/lib/lanxang-drives/drives.json'
TimeoutStartSec=10min
Nice=10
ProtectSystem=strict
ReadWritePaths=/var/lib/lanxang-drives
ProtectHome=read-only
PrivateTmp=yes
PrivateNetwork=yes
NoNewPrivileges=yes
EOF_SERVICE
    cat > "$unit.timer" <<'EOF_TIMER'
[Unit]
Description=Read drive health for Lanxang every 15 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=15min

[Install]
WantedBy=timers.target
EOF_TIMER
    systemctl daemon-reload
    systemctl enable --now lanxang-drives.timer >/dev/null 2>&1
    systemctl start lanxang-drives.service || die "the drives helper didn't run - see: journalctl -u lanxang-drives"
    echo "lanxang setup: drives are read every 15 minutes on $(uname -n)"
fi
