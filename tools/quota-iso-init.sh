#!/bin/sh
# Copyright (c) 2026 Robert August Vincent II <pillarsdotnet@gmail.com>
# The whole of the enable-quota image: turn on the ext4 "project" and "quota"
# features on ONE named filesystem, then power the machine off. Built into an
# initramfs by tools/build-quota-iso.sh, which fills in the values below and
# then refuses to go on if any placeholder is still there.
#
# WHY AN INITRAMFS AND NOT A RESCUE DISTRIBUTION: tune2fs refuses both features
# on a mounted filesystem, and a root filesystem cannot be unmounted on a
# running host. An initramfs is the one place a root filesystem is visible and
# not yet mounted. Nothing larger is needed, and everything larger brings a
# service manager, a network stack and a login prompt to a job that wants none
# of them.
#
# THE UUID IS THE WHOLE SAFETY MODEL. Nothing here takes a device from the
# kernel command line, enumerates disks or guesses: it asks blkid for one
# specific filesystem and stops if that filesystem is not present. Boot this on
# any other machine and it powers off having touched nothing.

TARGET_UUID="@TARGET_UUID@"
TARGET_LABEL="@TARGET_LABEL@"
LOAD_MODULES="@LOAD_MODULES@"
USE_LVM="@USE_LVM@"
BUILT_ON="@BUILT_ON@"
LOG=/run/enable-quota.log

export PATH=/bin:/sbin

mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
mount -t tmpfs tmpfs /run

# WHAT quota= ON THE KERNEL COMMAND LINE DOES. Read after /proc is mounted and
# before anything touches a disk, because "manual" has to be able to stop the
# run that the rest of this script otherwise performs unconditionally.
#
# THIS WAS A SILENT LIE UNTIL 2026-12-15. The boot menu has offered a "Shell
# instead (touch nothing automatically)" entry passing quota=manual since the
# image was first built, and nothing here read the command line, so that entry
# enabled the features exactly like the default one. Every test had taken the
# default entry, so the menu promised one thing and did another. Anything the
# menu offers is parsed here or it is not offered.
MODE=auto
# shellcheck disable=SC2013  # word splitting is the point: the kernel command
# line is a single line of space-separated arguments, and reading it by line
# would hand the whole line to one iteration.
for arg in $(cat /proc/cmdline 2>/dev/null); do
    case "$arg" in
        quota=manual) MODE=manual ;;
        quota=reboot) MODE=reboot ;;
        quota=auto)   MODE=auto ;;
        esac
done

# EVERY REAL SERIAL PORT, NOT JUST THE CONSOLE. stdout reaches /dev/console,
# which is the LAST console= on the command line that actually registered - and
# a port can be perfectly usable while never registering as a console. Measured
# on the home server 2026-12-15: the command line named ttyS4 and ttyS5, only
# ttyS4 appeared in /sys/class/tty/console/active, yet a plain write to
# /dev/ttyS5 still came out of the port. With one adapter on one of two
# headers, guessing which is which is how a run ends up invisible, so this
# writes to both and the choice stops mattering.
#
# A port is real when it has a base address and a known type; the dozens of
# stub ttyS* a kernel registers all read port 0x0 and type 0. Ports already
# carrying the console are skipped, because stdout covers them and a doubled
# line reads like the script ran twice.
EXTRA_TTYS=""
scan_serial_ports() {
    EXTRA_TTYS=""
    for _t in /sys/class/tty/ttyS*; do
        [ -r "$_t/port" ] && [ -r "$_t/type" ] || continue
        [ "$(cat "$_t/port" 2>/dev/null)" = "0x0" ] && continue
        [ "$(cat "$_t/type" 2>/dev/null)" = "0" ] && continue
        _n="${_t##*/}"
        case " $(cat /sys/class/tty/console/active 2>/dev/null) " in
            *" $_n "*) continue ;;
        esac
        [ -w "/dev/$_n" ] || continue
        stty -F "/dev/$_n" 115200 cs8 -cstopb -parenb 2>/dev/null || true
        EXTRA_TTYS="$EXTRA_TTYS /dev/$_n"
    done
}

# Once now, for ports the kernel builds in, and AGAIN after the modules load:
# a port on a plug-in card does not exist until its driver does. The home
# server's two headers are a CH384 behind parport_serial, so a scan at this
# point finds only the mainboard's legacy port - which is not the one with a
# cable on it.
scan_serial_ports

say() {
    echo "enable-quota: $*"
    echo "enable-quota: $*" >> "$LOG" 2>/dev/null || true
    for _d in $EXTRA_TTYS; do
        echo "enable-quota: $*" > "$_d" 2>/dev/null || true
    done
}

finish() {
    say "----------------------------------------------------------------"
    say "RESULT: $1"
    if [ "$MODE" = "reboot" ]; then
        # REBOOTING IS FOR A HOST WITH NO CONSOLE BUTTON, and it is only safe
        # because the entry that got here is a one-shot: a machine still
        # booting this image would come straight back to it and run again.
        # From GRUB's "grub-reboot" the next boot is the default entry, so the
        # host returns to its installed system by itself - which is the whole
        # point on a hosting provider where powering on means the control
        # panel. On removable media, power off instead and take the medium out.
        say "Rebooting in 30 seconds. This boot entry is a one-shot, so the"
        say "next boot is the installed system. Take the boot medium out now"
        say "if there is one."
    else
        say "Powering off in 30 seconds. Remove the boot medium before"
        say "starting the machine again."
    fi
    say "----------------------------------------------------------------"
    sleep 30
    sync 2>/dev/null || true
    # The knob has to be opened before the trigger is written: the kernel's own
    # default does not necessarily permit a power off.
    echo 1 > /proc/sys/kernel/sysrq 2>/dev/null || true
    if [ "$MODE" = "reboot" ]; then
        echo b > /proc/sysrq-trigger 2>/dev/null || true
        sleep 10
        reboot -f 2>/dev/null || true
    else
        echo o > /proc/sysrq-trigger 2>/dev/null || true
        sleep 10
        poweroff -f 2>/dev/null || true
    fi
    # Hanging beats carrying on. There is no root filesystem to boot into from
    # here, and a panic reads like a fault in the filesystem rather than the end
    # of a script that did its job.
    while :; do sleep 60; done
}

say "================================================================"
say "ext4 project+quota enabler, built $BUILT_ON"
say "target: $TARGET_LABEL"
say "target filesystem UUID: $TARGET_UUID"
say "================================================================"

if [ "$MODE" = "manual" ]; then
    say "quota=manual: stopping here, with a shell and nothing done."
    say "Nothing has been read from or written to any disk."
    say "The target device is whatever 'blkid -U $TARGET_UUID' names."
    say "Exit the shell to power off."
    MODE=auto
    setsid cttyhack sh 2>/dev/null || sh
    finish "NOTHING DONE - MANUAL MODE"
fi

# Modules, in dependency order, because there is no udev here to work it out
# and busybox modprobe has no module map to read. The builder decompresses
# them, since busybox insmod does not understand a .zst.
for module in $LOAD_MODULES; do
    # The REASON, not a guess. This discarded stderr and reported every
    # failure as "probably built in", which is what an unknown-symbol failure
    # from a missing dependency would have looked like - the exact fault that
    # shipped an image with nvme.ko and no nvme-core.ko.
    if _err="$(insmod "/lib/modules/$module.ko" 2>&1)"; then
        say "loaded $module"
    elif [ -z "$_err" ]; then
        say "could not load $module (it may be built into this kernel)"
    else
        say "could not load $module: $_err"
    fi
done

# Settling matters on real hardware in a way it does not in a virtual machine:
# an NVMe controller enumerates its namespaces asynchronously, so the block
# device can appear a second or two after the driver has loaded.
if [ -n "$LOAD_MODULES" ]; then
    say "waiting for devices to appear"
    sleep 5
fi

# NOW the ports on a plug-in card exist, so look again. Everything from here
# on - the activation output, the fsck passes, the result - reaches every
# header, which is the whole point of running this without a monitor.
scan_serial_ports
if [ -n "$EXTRA_TTYS" ]; then
    say "also writing to:$EXTRA_TTYS"
fi

if [ "$USE_LVM" = "yes" ]; then
    # udev_sync AND udev_rules OFF, which is not a preference. lvm defaults to
    # waiting for udev to create the device nodes it asks for, and there is no
    # udev in this image, so the default is a hang rather than an error.
    # libdevmapper creates the nodes itself once both are off.
    # THROUGH say(), NOT sed TO STDOUT. These two commands produce the only
    # evidence of why a volume group did not come up, which makes them the
    # lines most worth having on a serial cable - and piping them to stdout
    # sent them to the console alone. Measured 2026-12-15: 28 of 31 lines
    # reached a non-console port, and the three missing ones were exactly
    # these.
    say "activating volume groups"
    lvm vgchange -ay \
        --config 'activation{udev_sync=0 udev_rules=0} global{use_lvmetad=0}' \
        2>&1 | while IFS= read -r _line; do say "  $_line"; done
    lvm vgs --config 'activation{udev_sync=0 udev_rules=0}' 2>&1 |
        while IFS= read -r _line; do say "  $_line"; done
fi

DEV=""
tries=0
while [ "$tries" -lt 20 ]; do
    DEV=$(blkid -U "$TARGET_UUID" 2>/dev/null || true)
    [ -n "$DEV" ] && break
    tries=$((tries + 1))
    sleep 1
done

if [ -z "$DEV" ]; then
    say "NOT FOUND: no filesystem on this machine carries that UUID."
    say "Nothing has been read from or written to any disk."
    say "What this kernel can see:"
    blkid 2>/dev/null | sed 's/^/enable-quota:   /' || say "  (nothing)"
    finish "NOTHING DONE - WRONG MACHINE OR WRONG DISK"
fi
say "found it at $DEV"

if grep -q "^$DEV " /proc/mounts 2>/dev/null; then
    say "REFUSING: $DEV is mounted."
    finish "NOTHING DONE"
fi

FEATURES=$(dumpe2fs -h "$DEV" 2>/dev/null |
    sed -n 's/^Filesystem features:[[:space:]]*//p')
say "features before: $FEATURES"

has_project=no
has_quota=no
for feature in $FEATURES; do
    [ "$feature" = "project" ] && has_project=yes
    [ "$feature" = "quota" ] && has_quota=yes
done
if [ "$has_project" = yes ] && [ "$has_quota" = yes ]; then
    say "ALREADY DONE: both features are present. Nothing to change."
    finish "NOTHING TO DO"
fi

# fsck BEFORE, because tune2fs refuses a filesystem it considers unclean, and
# this one will be carrying needs_recovery from its last mount. -f forces a
# full check of one that looks clean; -y answers the prompts, because nobody is
# necessarily watching.
say "checking the filesystem. On a multi-terabyte one this is slow - tens of"
say "minutes is normal, and it runs TWICE. Leave it alone."
RC=0
e2fsck -fy "$DEV" || RC=$?
say "e2fsck exit code $RC"
# 0 clean, 1 errors fixed, 2 fixed and wants a reboot - all fine, since the next
# thing that happens is a power off. 4 and above is damage it could not repair,
# and adding a feature on top of that is how a damaged filesystem becomes an
# unmountable one.
if [ "$RC" -ge 4 ]; then
    say "STOPPING: e2fsck could not repair this filesystem."
    say "NOTHING HAS BEEN CHANGED. Take a backup and look at it by hand."
    finish "FAILED - FILESYSTEM NOT CHANGED"
fi

say "enabling project,quota"
if ! tune2fs -O project,quota "$DEV"; then
    say "STOPPING: tune2fs failed; its own message is above."
    finish "FAILED"
fi

# fsck AFTER, because this is what writes the hidden quota inodes the feature
# needs. Skip it and the kernel mounts the filesystem and then complains.
say "checking again, which is what writes the quota inodes"
RC2=0
e2fsck -fy "$DEV" || RC2=$?
say "e2fsck exit code $RC2"
if [ "$RC2" -ge 4 ]; then
    say "WARNING: the second check reported damage it could not repair."
    finish "CHECK BY HAND BEFORE BOOTING"
fi

AFTER=$(dumpe2fs -h "$DEV" 2>/dev/null |
    sed -n 's/^Filesystem features:[[:space:]]*//p')
say "features after: $AFTER"
present=0
for feature in $AFTER; do
    [ "$feature" = "project" ] && present=$((present + 1))
    [ "$feature" = "quota" ] && present=$((present + 1))
done
if [ "$present" -ne 2 ]; then
    say "WARNING: both features are not present after all."
    finish "FAILED - CHECK BY HAND"
fi

# NOT MOUNTED, DELIBERATELY. An earlier version mounted the filesystem here to
# leave a copy of this log on it, and that mount - the first one after the
# features changed - failed with "Failed to enable quota tracking (type=0,
# err=-3, ino=3)" while the filesystem was in fact sound and mounted cleanly
# every time afterwards. A warning like that beside the word SUCCESS is worse
# than no log, and writing to a filesystem seconds after altering its feature
# set buys nothing the console does not already show.
say ""
say "TO VERIFY, once the machine is back up:"
say "  tune2fs -l $DEV | grep -i 'filesystem features'"
say "NEXT: add prjquota to the root mount options and install the quota"
say "package. Until then the feature is present and idle."
finish "SUCCESS"
