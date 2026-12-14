#!/bin/sh
# Linux standalone Codex installation. Only the launched CLI inherits this proxy.
set -eu
cli="$HOME/.codex/packages/standalone/current/bin/codex"
unset http_proxy HTTP_PROXY all_proxy ALL_PROXY
export https_proxy=http://127.0.0.1:11881
export HTTPS_PROXY="$https_proxy"

# A running shared app-server may still have the old proxy in its environment.
for arg do
    case "$arg" in
        --remote|--remote=*|--no-daemon|app-server|remote-control)
            exec "$cli" "$@" ;;
    esac
done
exec "$cli" --no-daemon "$@"
