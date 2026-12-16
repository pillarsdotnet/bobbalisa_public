#!/bin/bash
# Copyright (c) 2026 Robert August Vincent II <pillarsdotnet@gmail.com>
# Build a bootable image that enables the ext4 "project" and "quota" features
# on one named filesystem and then powers the machine off.
#
# WHY THIS EXISTS: tune2fs refuses both features on a mounted filesystem and a
# root filesystem cannot be unmounted on a running host, so enabling them on a
# root filesystem means booting something else. Every general-purpose rescue
# distribution is two orders of magnitude larger than the job and brings a
# network stack, a service manager and a login prompt with it. This builds an
# image holding busybox, four e2fsprogs binaries, optionally lvm, and the
# payload in tools/quota-iso-init.sh - nothing else.
#
# WHAT IT PRODUCES is an isohybrid image: write it to a USB stick with dd, or
# attach it as a CD-ROM to a virtual machine. Both work from the same file.
#
# ALWAYS TEST THE RESULT BEFORE TRUSTING IT. QEMU can reproduce the target's
# storage stack closely enough to be worth the few minutes: see the examples at
# the foot of this file. The one test that matters most is the one where the
# UUID is absent, which must leave every disk byte-for-byte unchanged.

set -euo pipefail

PROGRAM="${0##*/}"
HERE="$(cd "$(dirname "$0")" && pwd)"

die() {
    printf '%s: %s\n' "$PROGRAM" "$*" >&2
    exit 1
}

note() { printf '%s: %s\n' "$PROGRAM" "$*"; }

usage() {
    cat <<USAGE
Usage: $PROGRAM --uuid UUID --output FILE [options]

  --uuid UUID        The ONE filesystem to act on. Required.
  --output FILE      Where to write the image. Required.
  --label TEXT       What to call the target on the console. Default: the UUID.
  --kernel VERSION   Kernel to ship. Default: the running one.
  --lvm              Include lvm and activate volume groups before looking.
  --module NAME      A kernel module to load; repeatable. Dependencies come
                     along in load order, so name only what you want.
                     Only needed for a driver this kernel builds as a module.
  --firmware WHICH   bios, uefi or both. Default: both.
  --help             This.

Examples:

  # A KVM guest on virtio: no modules, no LVM, BIOS firmware.
  $PROGRAM --uuid 3829960b-... --output vps.iso --firmware bios \\
      --label 'the VPS, /dev/vda2'

  # A machine whose root is ext4 on LVM across four NVMe drives, booting UEFI.
  $PROGRAM --uuid ceefb970-... --output server.iso --lvm \\
      --module nvme --module parport_serial \\
      --label 'the home server, /dev/mapper/lab-root'
USAGE
}

uuid=""
output=""
label=""
kernel="$(uname -r)"
use_lvm="no"
firmware="both"
modules=()

while [ $# -gt 0 ]; do
    case "$1" in
        --uuid) uuid="${2:-}"; shift 2 ;;
        --output) output="${2:-}"; shift 2 ;;
        --label) label="${2:-}"; shift 2 ;;
        --kernel) kernel="${2:-}"; shift 2 ;;
        --lvm) use_lvm="yes"; shift ;;
        --module) modules+=("${2:-}"); shift 2 ;;
        --firmware) firmware="${2:-}"; shift 2 ;;
        --help|-h) usage; exit 0 ;;
        *) usage >&2; die "unknown argument: $1" ;;
    esac
done

[ -n "$uuid" ] || { usage >&2; die "--uuid is required"; }
[ -n "$output" ] || { usage >&2; die "--output is required"; }
[ -n "$label" ] || label="$uuid"

# A typo in a UUID produces an image that silently does nothing, which is the
# one failure this tool cannot report from the console of the machine it was
# meant to fix.
[[ "$uuid" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]] ||
    die "that does not look like a filesystem UUID: $uuid"

case "$firmware" in
    bios|uefi|both) ;;
    *) die "--firmware takes bios, uefi or both" ;;
esac

# Existence, not readability: /boot/vmlinuz-* is mode 0600 on this
# distribution, so the copy below falls back to sudo rather than failing here.
[ -e "/boot/vmlinuz-$kernel" ] || die "there is no /boot/vmlinuz-$kernel"
[ -r "$HERE/quota-iso-init.sh" ] || die "cannot find quota-iso-init.sh beside me"

for tool in busybox tune2fs e2fsck dumpe2fs blkid; do
    command -v "$tool" > /dev/null || die "$tool is not installed"
done
command -v grub-mkrescue > /dev/null || die "grub-mkrescue is not installed (grub-common)"
command -v xorriso > /dev/null || die "xorriso is not installed"
if [ "$use_lvm" = "yes" ]; then
    command -v lvm > /dev/null || die "lvm is not installed (lvm2)"
fi
# grub-mkrescue builds the EFI El Torito image with mtools, and says only
# "mformat invocation failed" when it cannot.
if [ "$firmware" != "bios" ]; then
    command -v mformat > /dev/null || die "mformat is not installed (mtools)"
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
root="$work/root"
tree="$work/iso"
mkdir -p "$root"/{bin,sbin,proc,sys,dev,mnt,run,lib/modules} "$tree/boot/grub"

note "assembling the initramfs"

install -m 0755 "$(command -v busybox)" "$root/bin/busybox"
for binary in tune2fs e2fsck dumpe2fs blkid; do
    install -m 0755 "$(command -v "$binary")" "$root/sbin/$binary"
done
if [ "$use_lvm" = "yes" ]; then
    install -m 0755 "$(command -v lvm)" "$root/sbin/lvm"
fi

# Every shared object those binaries need, resolved with ldd rather than
# guessed. A missing one is a "not found" at the moment the image is supposed
# to be working, on a console that may be a camera pointed at a screen.
while read -r object; do
    [ -f "$object" ] || continue
    install -D -m 0755 "$object" "$root$object"
done < <(
    for binary in "$root"/bin/* "$root"/sbin/*; do
        ldd "$binary" 2> /dev/null |
            awk '/=> \//{print $3} /ld-linux/{print $1}'
    done | sort -u
)

# busybox is addressed by the name it is called as, so each applet needs its
# own link. Named explicitly: a blanket "busybox --install" would also shadow
# the e2fsprogs binaries above with busybox's own cut-down versions.
# stty, reboot, setsid and cttyhack earn their place:
#   * stty sets the baud on a serial port that is NOT a registered console.
#     The kernel configures the console's port and leaves the other at its
#     default, so without this the second header emits garbage at 115200.
#   * reboot backs up the sysrq trigger when quota=reboot is given. sysrq has
#     always done the work, which is exactly why a missing fallback would not
#     have been noticed until the day sysrq was unavailable.
#   * setsid and cttyhack give quota=manual a shell with a controlling
#     terminal, so job control works instead of "can't access tty".
#   * timeout bounds every write to a serial port that is not stdout. An open
#     of a header with no carrier blocks until one appears, so without this one
#     unused port can hang a run that nobody is watching.
for applet in sh ash mount umount sleep echo cat grep sed tee mkdir ls dmesg \
    poweroff reboot sync insmod printf stty setsid cttyhack timeout; do
    ln -sf busybox "$root/bin/$applet"
done

# Decompressed, because busybox insmod does not understand a .zst, and flat,
# because there is no depmod output in here to describe a tree.
# DEPENDENCIES RESOLVED HERE, not by whoever types the command. This used to
# take modules in dependency order and copy exactly what it was given, which
# silently produced an image that cannot mount anything: asked for "nvme" it
# wrote nvme.ko alone, and nvme.ko needs nvme-core.ko, so insmod fails on an
# unknown symbol and no disk appears. Nothing caught it, because the failure
# is at the far end - on hardware, at the one moment the image exists to be
# useful. Caught on the home server 2026-12-15, whose root is LVM across four
# NVMe devices; the earlier VPS run survived it only by being virtio.
#
# modprobe --show-depends prints an insmod line per module in load order,
# which is precisely the list and precisely the order wanted. "builtin" lines
# are dropped: a built-in needs no file and no insmod.
load_modules=""
for module in "${modules[@]+"${modules[@]}"}"; do
    depends="$(modprobe --show-depends --set-version "$kernel" "$module" 2>/dev/null |
        awk '$1 == "insmod" { print $2 }')"
    [ -n "$depends" ] || die "no module named $module in /lib/modules/$kernel"
    for found in $depends; do
        base="${found##*/}"; base="${base%%.ko*}"
        case " $load_modules " in *" $base "*) continue ;; esac
        case "$found" in
            *.zst) zstd -dcq "$found" > "$root/lib/modules/$base.ko" ;;
            *.xz) xz -dc "$found" > "$root/lib/modules/$base.ko" ;;
            *) cp "$found" "$root/lib/modules/$base.ko" ;;
        esac
        load_modules="${load_modules:+$load_modules }$base"
    done
done

sed -e "s|@TARGET_UUID@|$uuid|g" \
    -e "s|@TARGET_LABEL@|$label|g" \
    -e "s|@LOAD_MODULES@|$load_modules|g" \
    -e "s|@USE_LVM@|$use_lvm|g" \
    -e "s|@BUILT_ON@|$(date -u +%Y-%m-%d)|g" \
    "$HERE/quota-iso-init.sh" > "$root/init"
chmod 0755 "$root/init"
sh -n "$root/init" || die "the generated init does not parse"
# An "A && die" here would abort the build when A FAILS, which is the case
# this is checking for: under set -e the list's status is A's.
if grep -q '@[A-Z_]*@' "$root/init"; then
    die "a placeholder survived substitution: $(grep -o '@[A-Z_]*@' "$root/init" | sort -u | tr '\n' ' ')"
fi

( cd "$root" && find . -print0 |
    cpio --null --create --format=newc --quiet ) |
    zstd -19 -q -o "$tree/boot/initrd.img" -f

# Readable by anybody, because /boot/vmlinuz-* is not.
install -m 0644 "/boot/vmlinuz-$kernel" "$tree/boot/vmlinuz" 2> /dev/null ||
    sudo install -m 0644 -o "$(id -u)" "/boot/vmlinuz-$kernel" "$tree/boot/vmlinuz"

cat > "$tree/boot/grub/grub.cfg" <<GRUBCFG
# Both consoles, because a machine being rescued may offer a monitor, a serial
# port, or a hosting provider's VNC, and output that reaches only one of them
# reads as a hang on the others.
serial --unit=0 --speed=115200
terminal_input console serial
terminal_output console serial

set timeout=10
set default=0

menuentry "Enable ext4 project+quota on $label, then power off" {
    linux /boot/vmlinuz console=tty0 console=ttyS0,115200
    initrd /boot/initrd.img
}

# NO "reboot when done" ENTRY HERE, deliberately. quota=reboot exists and the
# init honours it, but a machine booting THIS medium would come straight back
# to this menu and run again. It is for booting the same kernel and initramfs
# from the host's own disk through a one-shot GRUB entry, where the next boot
# is the installed system - which is how a hosting provider's guest with no
# power button gets done without the control panel.
menuentry "Shell instead (touch nothing automatically)" {
    linux /boot/vmlinuz console=tty0 console=ttyS0,115200 quota=manual
    initrd /boot/initrd.img
}
GRUBCFG

note "building the image for firmware: $firmware"
platforms=()
case "$firmware" in
    bios) platforms=(-d /usr/lib/grub/i386-pc) ;;
    uefi) platforms=(-d /usr/lib/grub/x86_64-efi) ;;
    both) platforms=() ;;
esac
grub-mkrescue "${platforms[@]+"${platforms[@]}"}" -o "$output" "$tree" \
    -- -volid QUOTAFIX > /dev/null 2>&1 ||
    die "grub-mkrescue failed; run it by hand on $tree to see why"

note "wrote $output"
note "$(du -h "$output" | cut -f1), sha256 $(sha256sum "$output" | cut -c1-16)..."
note "initramfs $(du -h "$tree/boot/initrd.img" | cut -f1)"
