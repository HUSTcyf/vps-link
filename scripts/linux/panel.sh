#!/bin/sh
set -eu

# System Python provides the desktop's GTK bindings even when Conda is active.
if [ "$#" -eq 0 ]; then
    profiles=${XDG_DATA_HOME:-"$HOME/.local/share"}/vps-link/profiles
    if [ -f "$profiles/default/ssh_config" ]; then
        set -- --profile default
    else
        set -- --profile home
    fi
fi
exec /usr/bin/python3 -IB "$(dirname -- "$0")/panel_linux.py" "$@"
