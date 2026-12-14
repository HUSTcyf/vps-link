#!/bin/sh
# Linux standalone Codex installation. Only the launched CLI inherits this proxy.
set -eu
cli="$HOME/.codex/packages/standalone/current/bin/codex"
unset http_proxy HTTP_PROXY all_proxy ALL_PROXY
https_proxy=http://127.0.0.1:11881
profile="${XDG_DATA_HOME:-$HOME/.local/share}/vps-link/profiles/home"
if [ "${VPS_LINK_USE_SSH:-0}" != 1 ] && [ -f "$profile/mixed.json" ]; then
    # Resolve the installed CLI symlink before locating the listener check.
    here=$(dirname -- "$(readlink -f -- "$0")")
    mixed=$(/usr/bin/python3 -IBS "$here/panel_linux.py" --profile home --mixed-url)
    if [ -n "$mixed" ]; then
        https_proxy=$mixed
    else
        echo 'VPS Link  ·  mixed 未监听，本次通过 SSH 适配器连接。' >&2
    fi
fi
export https_proxy
export HTTPS_PROXY="$https_proxy"

# A running shared app-server may still have the old proxy in its environment.
for arg do
    case "$arg" in
        --remote|--remote=*|--no-daemon|app-server|remote-control)
            exec "$cli" "$@" ;;
    esac
done
exec "$cli" --no-daemon "$@"
