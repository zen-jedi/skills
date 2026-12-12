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

ROOTDIR="$(mktemp -d /var/tmp/f12-guest.XXXXXX)"   # parent 0700 from mktemp, kept
chmod 0755 "$ROOTDIR"; chown 0:0 "$ROOTDIR"
step "scratch $ROOTDIR"

step "debootstrap bookworm"
debootstrap --variant=minbase --include=ca-certificates \
  --keyring=/usr/share/keyrings/debian-archive-keyring.gpg \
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

step "distro packages"
root apt-get -qq update
root apt-get -qq install -y --no-install-recommends ca-certificates git openssh-client \
  bubblewrap iproute2 sudo gnupg curl python3-venv procps util-linux
root python3 -m venv /opt/f12-venv
root /opt/f12-venv/bin/pip install 'pytest>=8'

step "guest accounts, staged source and helper"
root useradd -m -s /bin/bash f12fetch
root useradd -m -s /bin/bash f12test
install -o root -g root -m 0755 "$provision_helper" "$ROOTDIR/usr/local/libexec/f12-provision.py"
install -o root -g root -m 0444 "$bundle" "$ROOTDIR/usr/local/share/f12.bundle"

step "isolated provisioning download (as f12fetch, before any subject code)"
fetch /bin/sh -ec 'mkdir -p ~/packages && cd ~/packages && \
  python3 -I -B /usr/local/libexec/f12-provision.py --download-only' || die "download-only failed"
found="$(find "$ROOTDIR/home/f12fetch/packages" -maxdepth 1 -name '*.deb' -type f | wc -l)"
[ "$found" -eq 1 ] || die "expected exactly one regular .deb, found $found"
deb_rel="$(cd "$ROOTDIR/home/f12fetch/packages" && echo *.deb)"
install -o root -g root -m 0644 "$ROOTDIR/home/f12fetch/packages/$deb_rel" "$ROOTDIR/var/cache/f12/chrome.deb"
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

step "qualification (loopback-only netns, unprivileged)"
unshare --net chroot "$ROOTDIR" /bin/sh -ec 'ip link set lo up; exec "$@"' sh \
  /usr/sbin/runuser -u f12test -- /usr/bin/env -i \
  HOME=/home/f12test LANG=C.UTF-8 PATH=/usr/sbin:/usr/bin:/sbin:/bin \
  SRC_DIR=/home/f12test/src RECEIPTS=/home/f12test/receipts PY=/opt/f12-venv/bin/python \
  /bin/bash -euo pipefail -c '
    echo "guest identity $(id -u):$(id -g)"
    cd "$SRC_DIR"
    python3 scripts/ci/f12_browser_gh.py
    mkdir -p "$RECEIPTS"
    "$PY" -m pytest -v -p no:cacheprovider -o junit_family=xunit1 --junit-prefix= \
      --rootdir="$SRC_DIR" --junitxml="$RECEIPTS/junit.xml" \
      "tests/unit/test_service_profiles.py::test_browser_driver_render_runs_where_a_qualified_engine_is_pinned" \
      2>&1 | tee "$RECEIPTS/pytest-node.log"
    "$PY" scripts/ci/f12_browser_node.py "$RECEIPTS/junit.xml"
  ' || die "qualification failed"

step "receipts"
for name in junit.xml pytest-node.log; do
  f="$ROOTDIR/home/f12test/receipts/$name"
  [ -f "$f" ] && [ ! -L "$f" ] || die "missing or non-regular receipt $name"
  cp -f -- "$f" "$out/$name"
done
step "done"
