#!/bin/sh
# viewer.sh OWNER_PID COMMAND [ARGS...] - one editor terminal's viewer (spec 032 FR-045).
#
# Runs COMMAND (remo-term attach N --bare) in this terminal, and ends it when
# the editor window that started it is gone. code-server keeps a closed
# window's terminal processes alive in its pty host, and the extension's own
# clean-up does not run when the window just disappears (research R7), so the
# viewer watches the window's extension host (OWNER_PID, with its start time
# so a reused pid does not count) and hangs up its tmux client when that
# process ends. Only the viewer ends; the session terminal keeps running.
# POSIX sh; /proc where it exists (every Linux container), else ps.
set -u
[ "$#" -ge 2 ] || { echo "usage: viewer.sh OWNER_PID COMMAND [ARGS...]" >&2; exit 2; }
owner=$1
shift
case $owner in '' | *[!0-9]*) echo "viewer.sh: bad owner pid" >&2; exit 2 ;; esac

sh -c '
    viewer=$1 owner=$2
    started() {
        if [ -r "/proc/$1/stat" ]; then
            # Field 22 (start time) follows the ")" that ends the command name.
            sed "s/.*) //" "/proc/$1/stat" 2>/dev/null | cut -d" " -f20
        else
            ps -o lstart= -p "$1" 2>/dev/null
        fi
    }
    parent() {
        if [ -r "/proc/$$/stat" ]; then
            sed "s/.*) //" "/proc/$$/stat" | cut -d" " -f2
        else
            ps -o ppid= -p "$$" | tr -d " "
        fi
    }
    first=$(started "$owner")
    [ -n "$first" ] || { kill -HUP "$viewer"; exit 0; }
    while sleep 2; do
        [ "$(parent)" = "$viewer" ] || exit 0
        if [ "$(started "$owner")" != "$first" ]; then
            [ "$(parent)" = "$viewer" ] && kill -HUP "$viewer"
            exit 0
        fi
    done
' remo-ide-watch "$$" "$owner" </dev/null >/dev/null 2>&1 &
exec "$@"
