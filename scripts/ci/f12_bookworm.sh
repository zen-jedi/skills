#!/bin/bash
# F12 fresh-root qualification bootstrap (CI, disposable job; runs as root inside the private
# mount+PID namespace created by the workflow). Builds a fresh signed Debian bookworm root under
# a root-owned /var/tmp scratch, provisions distro packages, a private pytest venv, the trusted
# Chrome package staged from the isolated provisioning account, the precreated root-owned pin and
# the narrow tee sudoers entry, then runs the unmodified qualification helpers, the exact pytest
# node and the JUnit parser as the unprivileged f12test user inside a loopback-only network
# namespace. All steps are echoed; only the two known receipt files leave the guest.
set -Eeuo pipefail

bundle="$1"; src_sha="$2"; out="$3"; provision_helper="$4"
[ -f "$bundle" ] && [ -f "$provision_helper" ]
step() { printf 'step %s\n' "$*"; }
die()  { printf 'fatal %s\n' "$*" >&2; exit 1; }
root() { chroot "$ROOTDIR" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root "$@"; }
guest() { # as f12test, minimal env, never root, never the host home
  chroot --userspec=f12test:f12test "$ROOTDIR" \
    /usr/bin/env -i HOME=/home/f12test LANG=C.UTF-8 PATH=/usr/sbin:/usr/bin:/sbin:/bin "$@"
}
fetch() { # as f12fetch, the isolated provisioning-only account
  chroot --userspec=f12fetch:f12fetch "$ROOTDIR" \
    /usr/bin/env -i HOME=/home/f12fetch F12_DISPOSABLE_GUEST=1 PATH=/usr/sbin:/usr/bin:/sbin:/bin "$@"
}

scratch="$(mktemp -d /var/tmp/f12-guest.XXXXXX)"   # 0700 from mktemp, never loosened
ROOTDIR="$scratch/root"
install -d -m 0755 "$ROOTDIR"   # only the guest root is 0755 root-owned
step "scratch $ROOTDIR"

# Jammy's default debian-archive-keyring (2021.1.1ubuntu1/2) yields zero valid bookworm InRelease signatures;
# Ubuntu's pinned 2025.1ubuntu1 package proved all three genuine signatures in this same Jammy environment
# (source: Ubuntu signed archive catalog, https://archive.ubuntu.com/ubuntu).
archive_deb="$scratch/debian-archive-keyring_2025.1ubuntu1_all.deb"
curl --fail --show-error --silent --location --output "$archive_deb" \
  https://archive.ubuntu.com/ubuntu/pool/universe/d/debian-archive-keyring/debian-archive-keyring_2025.1ubuntu1_all.deb
printf '%s  %s\n' b5f307b91c4491fc6f83d0a2dbd91a876244363a4910681db0177833656f6037 "$archive_deb" | sha256sum --check -
archive_dir="$scratch/debian-archive-keyring_2025.1ubuntu1"
install -d -o root -g root -m 0755 "$archive_dir"
dpkg-deb --extract "$archive_deb" "$archive_dir"
archive_keyring="$archive_dir/usr/share/keyrings/debian-archive-keyring.gpg"
test -r "$archive_keyring"

step "debootstrap bookworm"
debootstrap --variant=minbase --include=ca-certificates \
  --keyring="$archive_keyring" \
  bookworm "$ROOTDIR" https://deb.debian.org/debian

step "guest mounts"
mount -t proc proc "$ROOTDIR/proc"
mount -t tmpfs tmpfs "$ROOTDIR/dev"
mkdir -p "$ROOTDIR/dev/shm"; chmod 1777 "$ROOTDIR/dev/shm"
mknod -m 666 "$ROOTDIR/dev/null" c 1 3
mknod -m 666 "$ROOTDIR/dev/zero" c 1 5
mknod -m 666 "$ROOTDIR/dev/random" c 1 8
mknod -m 666 "$ROOTDIR/dev/urandom" c 1 9
mknod -m 666 "$ROOTDIR/dev/tty" c 5 0
ln -sf /proc/self/fd "$ROOTDIR/dev/fd"
ln -sf /proc/self/fd/0 "$ROOTDIR/dev/stdin"
ln -sf /proc/self/fd/1 "$ROOTDIR/dev/stdout"
ln -sf /proc/self/fd/2 "$ROOTDIR/dev/stderr"
mkdir -p "$ROOTDIR/dev/pts"
mount -t devpts -o newinstance,gid=5,mode=0620,ptmxmode=0666 devpts "$ROOTDIR/dev/pts"
ln -sf pts/ptmx "$ROOTDIR/dev/ptmx"   # distro sudo use_pty needs a private devpts with ptmx

step "distro packages"
root apt-get -qq update
root apt-get -qq install -y --no-install-recommends ca-certificates git openssh-client \
  bubblewrap iproute2 sudo gnupg curl python3-venv procps util-linux
root python3 -m venv /opt/f12-venv
root /opt/f12-venv/bin/pip install 'pytest>=8'

step "guest accounts, staged source and helper"
root useradd -m -s /bin/bash f12fetch
root useradd -m -s /bin/bash f12test
install -D -o root -g root -m 0755 "$provision_helper" "$ROOTDIR/usr/local/libexec/f12-provision.py"
install -o root -g root -m 0444 "$bundle" "$ROOTDIR/usr/local/share/f12.bundle"

step "isolated provisioning download (as f12fetch, before any subject code)"
fetch /bin/sh -ec 'mkdir -p ~/packages && cd ~/packages && \
  python3 -I -B /usr/local/libexec/f12-provision.py --download-only' || die "download-only failed"
pkgs="$ROOTDIR/home/f12fetch/packages"
debs=()
shopt -s nullglob
for f in "$pkgs"/google-chrome-stable_*.deb; do
  [ -f "$f" ] && [ ! -L "$f" ] && debs+=("$f")
done
shopt -u nullglob
[ "${#debs[@]}" -eq 1 ] || die "expected exactly one regular google-chrome-stable .deb, found ${#debs[@]}"
install -D -o root -g root -m 0644 "${debs[0]}" "$ROOTDIR/var/cache/f12/chrome.deb"
deb_rel="$(basename "${debs[0]}")"
step "staged $(basename "$deb_rel")"

step "signed distro install of the staged package"
root apt-get -y --no-install-recommends install /var/cache/f12/chrome.deb
root dpkg-query -W -f='${Package} ${Version} ${Architecture}\n' google-chrome-stable

step "post-install verification (as f12fetch, same working dir)"
fetch /bin/sh -ec 'cd ~/packages && python3 -I -B /usr/local/libexec/f12-provision.py --verify-only' \
  || die "verify-only failed"

step "precreated pin and narrow tee sudoers"
root mkdir -p /etc/lcb
pin_digest="$(sha256sum "$ROOTDIR/opt/google/chrome/chrome" | cut -d' ' -f1)"
printf '{"path": "/opt/google/chrome/chrome", "sha256": "%s"}\n' "$pin_digest" > "$ROOTDIR/etc/lcb/browser-engine.json"
chown 0:0 "$ROOTDIR/etc/lcb" "$ROOTDIR/etc/lcb/browser-engine.json"
chmod 0755 "$ROOTDIR/etc/lcb"; chmod 0644 "$ROOTDIR/etc/lcb/browser-engine.json"
printf 'f12test ALL=(root) NOPASSWD: /usr/bin/tee /etc/lcb/browser-engine.json\n' \
  > "$ROOTDIR/etc/sudoers.d/f12-pin"
chmod 0440 "$ROOTDIR/etc/sudoers.d/f12-pin"

step "guest source clone (as f12test)"
guest git clone --quiet /usr/local/share/f12.bundle /home/f12test/src || die "clone failed"
guest git -C /home/f12test/src remote remove origin
guest git -C /home/f12test/src rev-parse HEAD | grep -qx "$src_sha" || die "SHA mismatch"
guest git -C /home/f12test/src rev-parse --is-shallow-repository | grep -qx false || die "shallow clone"
step "guest source verified $src_sha"

step "qualification (private child namespaces, pivot_root into the fresh guest, unprivileged)"
# bwrap --unshare-all creates a NEW USER namespace, which Linux refuses for a chrooted process
# (the rc5 isolation_unavailable on the real guest, 1d8903a). The deployment fix: run the final
# qualification in a standard private CHILD mount/net/pid namespace, pivot_root into the fresh
# distro so it is the ACTUAL root (own proc/dev submounts), detach and remove the old runner
# root, and close the inherited non-stdio descriptors before any guest code runs — then bring
# the fresh loopback up and drop to the unprivileged f12test user with a clean env. The pivot
# happens inside the child only: this parent keeps its own mount namespace and the original
# $ROOTDIR/$out paths, so it collects the receipts after the child exits. No setuid or
# capability elevation is used for the subject and no shared directory permission is changed.
payload=/home/f12test/src/scripts/ci/f12_qualify_payload.sh
[ -f "$ROOTDIR$payload" ] && [ ! -L "$ROOTDIR$payload" ] \
  || die "qualification payload missing or not a regular file in the verified checkout"
[ -n "$bundle" ] && [ -n "$src_sha" ] && [ -n "$out" ] && [ -d "$out" ] || die "bad bootstrap arguments"
unshare --mount /bin/sh -ec '
  root="$1"; payload="$2"
  mount --make-rprivate / || exit 1
  mount --rbind "$root" "$root" || exit 1   # the guest root becomes a mount, as pivot_root requires
  mkdir -p "$root/runner-root" || exit 1
  cd "$root" || exit 1
  pivot_root . runner-root || exit 1
  cd / || exit 1
  # Detach the whole old runner root (its workflow /proc submount included) and remove it:
  # recursive first, lazy only as the explicit fallback, and any remaining failure is fatal.
  umount -R /runner-root || umount -l /runner-root || exit 1
  rmdir /runner-root || exit 1
  # Close every inherited descriptor except stdio in one trusted fixed Python subprocess
  # (close_fds=True) that starts the fixed shell script below: guest code never receives a
  # runner fd, and root never runs subject Python or the checkout — only this constant -c.
  /usr/bin/python3 -c "
import subprocess, sys
sys.exit(subprocess.call(sys.argv[1:], close_fds=True))
" /usr/bin/unshare --net --pid --fork --mount-proc=/proc \
    /bin/sh -ec "ip link set lo up; exec \"\$@\"" sh \
    /usr/sbin/runuser -u f12test -- /usr/bin/env -i \
      HOME=/home/f12test LANG=C.UTF-8 PATH=/usr/sbin:/usr/bin:/sbin:/bin \
      LCB_F12_LOOPBACK_GUEST=1 SRC_DIR=/home/f12test/src \
      RECEIPTS=/home/f12test/receipts PY=/opt/f12-venv/bin/python \
      /bin/bash -euo pipefail "$payload"
' sh "$ROOTDIR" "$payload" || die "qualification failed"

step "receipts"
for name in junit.xml pytest-node.log; do
  f="$ROOTDIR/home/f12test/receipts/$name"
  [ -f "$f" ] && [ ! -L "$f" ] || die "missing or non-regular receipt $name"
  cp -f -- "$f" "$out/$name"
done
# The optional namespace-preflight receipt (present exactly when the product probe failed).
pf="$ROOTDIR/home/f12test/receipts/preflight.log"
[ -f "$pf" ] && [ ! -L "$pf" ] && cp -f -- "$pf" "$out/preflight.log" || true
step "done"
