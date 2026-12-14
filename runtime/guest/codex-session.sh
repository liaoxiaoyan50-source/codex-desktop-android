#!/bin/bash
set -euo pipefail
# Admission is read-only and precedes DBus, runtime directories, AGENTS and
# integration. An unknown client must not start or alter the user's context.
desktop_dir="${CODEX_PHONE_DESKTOP_DIR:-/usr/lib/chatgpt}"
client_backup=/usr/local/share/codex/workspace-runtime/client-backup
client_launcher=chatgpt
if [[ -n "${CODEX_PHONE_DESKTOP_DIR:-}" ]]; then
    client_backup="$client_backup/${desktop_dir##*/}"
    client_launcher="$desktop_dir/codex-launcher"
fi
workspace_adapter_args=(--asar "$desktop_dir/resources/app.asar" --state "$client_backup")
python3 -B /usr/local/lib/codex/install-workspace-provider.py --check "${workspace_adapter_args[@]}"
if [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
    exec dbus-run-session -- "$0"
fi
# UTF-8 is available in the pristine Debian base; Electron selects Simplified Chinese.
export LANG="${LANG:-C.UTF-8}"
export LANGUAGE="${LANGUAGE:-zh_CN:zh:en}"
export CODEX_CDP_PORT=9223
export XDG_RUNTIME_DIR="/tmp/runtime-$(id -u)"
mkdir -p "$XDG_RUNTIME_DIR" "$HOME/.local/state"
chmod 700 "$XDG_RUNTIME_DIR"
# Maintain diagnostic metadata; retire the legacy global instructions once before the client
# starts. The helper resolves the selected guest account and preserves user
# instructions; it neither alters Codex config nor claims model delivery.
context_args=(--clear-global-instructions-once --guest-root / --manifest /usr/local/share/codex/agent-environment.v1.json)
if [[ -n "${CODEX_HOME:-}" ]]; then
    context_args+=(--codex-home "$CODEX_HOME")
fi
python3 -B /usr/local/lib/codex/codex_agent_context.py "${context_args[@]}"

# A local, explicitly branded ARM64 distribution owns acquisition and repair.
# The adapter is applied only to fingerprint-reviewed official client bytes;
# the original ASAR remains in the provider's backup directory.
if [[ "${CODEX_PHONE_CLIENT_COMPAT:-0}" == 1 || -f /usr/local/share/codex/workspace-runtime/provider.json ]]; then
    python3 -B /usr/local/lib/codex/install-workspace-provider.py \
        "${workspace_adapter_args[@]}"
fi
if [[ -f /usr/local/share/codex/workspace-runtime/provider.json ]]; then
    export CODEX_WORKSPACE_PROVIDER=1
fi
timeout 20s python3 /usr/local/lib/codex/codex_keyring.py
python3 -B /usr/local/lib/codex/codex_phone_profile.py
python3 -B /usr/local/lib/codex/install_phone_mcp.py
if [[ "${CODEX_PHONE_CLIENT_COMPAT:-0}" == 1 ]]; then
    # Configuration uses the same ordinary app-UID filesystem as execution.
    export CODEX_NATIVE_PROJECT_ACCESS=ordinary-uid
    # GTK native pickers are independent of the Chromium content zoom.
    export GDK_SCALE=2 GDK_DPI_SCALE=1
    python3 -B /usr/local/lib/codex/codex_native_dialogs.py prepare
fi
source /usr/local/lib/codex/codex-graphics.sh
codex_select_graphics
if [[ -f /usr/local/lib/codex/libquiet_xext.so ]]; then
    export LD_PRELOAD="/usr/local/lib/codex/libquiet_xext.so${LD_PRELOAD:+:$LD_PRELOAD}"
fi
python3 -u /usr/local/lib/codex/codex_ime.py > "$HOME/.local/state/codex-ime.log" 2>&1 &
ime_pid=$!
# A window manager implements maximize, modal dialogs and display-size changes.
# Starting the application alone leaves these X11 requests unhandled.
# Electron already composites its content. A second fullscreen compositor adds
# another presentation stage under PRoot; keep the window manager for geometry.
xfwm4 --compositor=off > "$HOME/.local/state/codex-wm.log" 2>&1 &
wm_pid=$!
# Start user-space PulseAudio server for native microphone and speaker bridging
export PULSE_SERVER=127.0.0.1:4713
if [[ -f /usr/local/share/codex/pulseaudio.pa ]]; then
    pulseaudio -k 2>/dev/null || true
    pulseaudio -n -F /usr/local/share/codex/pulseaudio.pa --daemonize=true || true
fi
dialogs_pid=""
trap 'kill "$ime_pid" "$wm_pid" ${dialogs_pid:+"$dialogs_pid"} 2>/dev/null || true; pulseaudio -k 2>/dev/null || true' EXIT
# Explicit, user-approved compatibility mode for Chromium under Android PRoot.
# Android app isolation and Codex permission routing are separate and unchanged.
client_compat_args=()
if [[ "${CODEX_PHONE_CLIENT_COMPAT:-0}" == 1 ]]; then
    # Android's guest layouts do not provide a usable Chromium Linux sandbox.
    # This applies to both PRoot and real chroot: Run83 showed chroot dying
    # with a Trace/breakpoint trap (exit 133) when these flags were removed.
    # Keep the flags for both backends; Chromium sandboxing is not the model
    # for Android app isolation or Codex permission routing.
    client_compat_args+=(--no-sandbox --no-zygote --enable-logging=stderr)
fi
# The chroot guest cannot connect directly under Android's untrusted_app
# network policy. Android owns the actual loopback CONNECT endpoint; the guest
# only receives its URL and one-launch token through the private environment.
# Chromium receives only the loopback endpoint. The app's Electron login
# handler supplies the token when the proxy returns its Basic challenge; the
# token is never placed in argv or logs.
proxy_args=()
if [[ -n "${CODEX_NETWORK_PROXY:-}" ]]; then
    if [[ -z "${CODEX_NETWORK_PROXY_TOKEN:-}" ]]; then
        echo "codex-session: network proxy token is missing" >&2
        exit 125
    fi
    # Chromium ignores credentials embedded in --proxy-server and Linux's
    # system proxy parser logs the same 16709 warning for the environment form.
    # Native CLI/git/Rust requests still need conventional Basic credentials.
    proxy_env="http://codex:${CODEX_NETWORK_PROXY_TOKEN}@${CODEX_NETWORK_PROXY}"
    export HTTPS_PROXY="$proxy_env" HTTP_PROXY="$proxy_env"
    export https_proxy="$proxy_env" http_proxy="$proxy_env"
    export NO_PROXY="127.0.0.1,localhost" no_proxy="127.0.0.1,localhost"
    # Chromium never emits a proxy auth event for this loopback CONNECT tunnel:
    # it closes after the bare 407 before Electron's login event. Do not put
    # Chromium behind that proxy. The Electron adapter sets the session to
    # direct routing, while native CLI/git/Rust processes use the authenticated
    # HTTP(S)_PROXY values above.
fi
"$client_launcher" "${client_compat_args[@]}" "${CODEX_GRAPHICS_CLIENT_ARGS[@]}" "${proxy_args[@]}" --lang="${CODEX_LANGUAGE:-zh-CN}" --ozone-platform=x11 --force-device-scale-factor="${CODEX_SCALE:-1.5}" --start-maximized --remote-debugging-address=127.0.0.1 --remote-debugging-port="$CODEX_CDP_PORT" &
client_pid=$!
if [[ "${CODEX_PHONE_CLIENT_COMPAT:-0}" == 1 ]]; then
    python3 -B /usr/local/lib/codex/codex_native_dialogs.py watch --pid "$client_pid" \
        > "$HOME/.local/state/codex-dialogs.log" 2>&1 &
    dialogs_pid=$!
fi
# Ask the window manager for fullscreen using the application's actual window ID.
# EWMH fullscreen follows XRandR/IME resizes without a fixed pixel geometry.
while kill -0 "$client_pid" 2>/dev/null; do
    if clients=$(wmctrl -lpx 2>/dev/null); then
        window=$(awk -v pid="$client_pid" '$3 == pid { print $1; exit }' <<< "$clients")
    else
        window=""
    fi
    if [[ -n "$window" ]]; then
        # The phone adapter uses BrowserWindow.setFullScreen(true), the F11 path.
        # Do not race that with an outer-window-only EWMH state change.
        if [[ "${CODEX_PHONE_CLIENT_COMPAT:-0}" != 1 ]]; then
            wmctrl -i -r "$window" -b add,fullscreen
        fi
        # Actual client window discovered; bind the signal to this Android launch.
        if [[ -n "${CODEX_SESSION_TOKEN:-}" ]]; then
            printf '%s\n' "$CODEX_SESSION_TOKEN" > /tmp/codex-client-ready
        fi
        break
    fi
    sleep 0.1
done
client_exit=0
wait "$client_pid" || client_exit=$?
# A normal desktop Quit is a user stop, not crash-recovery authority. Bind the
# receipt to this launch; a leftover receipt cannot stop a later generation.
if [[ "$client_exit" == 0 && -n "${CODEX_SESSION_TOKEN:-}" ]]; then
    printf '%s\n' "$CODEX_SESSION_TOKEN" > /tmp/codex-client-stopped
fi
exit "$client_exit"
