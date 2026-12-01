#!/bin/bash
# Sourced by codex-session. Hardware is admitted by real GLX tests, not by phone
# branding or an msm DRM sysfs name (this build uses KGSL).  An offscreen
# pbuffer alone is insufficient: Chromium presents through an X11 swapchain,
# and Zink can fail there with VK_ERROR_INITIALIZATION_FAILED while the
# offscreen probe still passes.  Both probes therefore run before selection.
codex_select_graphics() {
    local requested=${CODEX_GRAPHICS_MODE:-auto}
    local prefix=${CODEX_GPU_PREFIX:-/opt/codex-gpu/mesa-26.2.2-codex5}
    local state="$HOME/.local/state" reason="software requested" selected=software
    mkdir -p "$state"
    : > "$state/codex-gpu-probe.log"
    case "$requested" in auto|software|hardware) ;; *) echo "Unknown graphics mode: $requested" >&2; return 1 ;; esac
    # Keep unrelated loader paths (native execution/keyring), remove only our GPU prefix.
    local library_path="" part
    IFS=: read -ra codex_library_parts <<< "${LD_LIBRARY_PATH:-}"
    for part in "${codex_library_parts[@]}"; do
        [[ -z "$part" || "$part" == "$prefix/lib" ]] && continue
        library_path="${library_path:+$library_path:}$part"
    done
    unset VK_DRIVER_FILES VK_ICD_FILENAMES MESA_LOADER_DRIVER_OVERRIDE GALLIUM_DRIVER LIBGL_ALWAYS_SOFTWARE
    export LD_LIBRARY_PATH="$library_path"
    local software_probe=${CODEX_SOFTWARE_PROBE:-/usr/local/lib/codex/codex-software-probe.py}
    if [[ "$requested" != software ]]; then
        reason="KGSL device or required acceleration libraries unavailable"
        local device=${CODEX_KGSL_DEVICE:-/dev/kgsl-3d0}
        if [[ -r "$device" && -w "$device" && -x "$prefix/bin/glx-clear-probe" \
                && -r "$prefix/lib/libGL.so.1" && -r "$prefix/lib/libEGL.so.1" \
                && -r "$prefix/lib/libvulkan_freedreno.so" && -r "$prefix/share/vulkan/icd.d/freedreno_icd.aarch64.json" ]]; then
            reason="hardware offscreen probe failed or timed out; see codex-gpu-probe.log"
            if timeout --kill-after=2s 8s env \
                    LD_LIBRARY_PATH="$prefix/lib${library_path:+:$library_path}" \
                    VK_DRIVER_FILES="$prefix/share/vulkan/icd.d/freedreno_icd.aarch64.json" \
                    MESA_LOADER_DRIVER_OVERRIDE=zink GALLIUM_DRIVER=zink \
                    "$prefix/bin/glx-clear-probe" >> "$state/codex-gpu-probe.log" 2>&1; then
                reason="hardware X11 presentation probe failed; see codex-gpu-probe.log"
                local presentation_log="$state/codex-gpu-presentation.log"
                : > "$presentation_log"
                if timeout --kill-after=2s 12s env \
                        LD_LIBRARY_PATH="$prefix/lib${library_path:+:$library_path}" \
                        VK_DRIVER_FILES="$prefix/share/vulkan/icd.d/freedreno_icd.aarch64.json" \
                        MESA_LOADER_DRIVER_OVERRIDE=zink GALLIUM_DRIVER=zink \
                        CODEX_PROBE_PRESENTATION=1 CODEX_EXPECT_RENDERER=zink \
                        python3 -B "$software_probe" > "$presentation_log" 2>&1; then
                    # glXSwapBuffers() has no error return: zink reports a failed
                    # Vulkan swapchain only on stderr and then presents nothing.
                    if grep -qiE 'CreateSwapchainKHR failed|could not create swapchain' "$presentation_log"; then
                        reason="Zink X11 swapchain initialization failed; using software rendering"
                    else
                        selected=hardware
                        reason="bounded Zink/Adreno offscreen and X11 presentation probes passed"
                        export LD_LIBRARY_PATH="$prefix/lib${library_path:+:$library_path}"
                        export VK_DRIVER_FILES="$prefix/share/vulkan/icd.d/freedreno_icd.aarch64.json"
                        export MESA_LOADER_DRIVER_OVERRIDE=zink GALLIUM_DRIVER=zink
                    fi
                fi
                cat "$presentation_log" >> "$state/codex-gpu-probe.log" 2>/dev/null || true
            fi
        else
            printf '%s\n' "$reason" > "$state/codex-gpu-probe.log"
        fi
        if [[ "$selected" != hardware && "$requested" == hardware ]]; then
            printf '{"requested":"hardware","selected":"unavailable","reason":"%s"}\n' "$reason" > "$state/codex-graphics.json"
            echo "Codex acceleration unavailable: $reason. Select compatibility mode in Android tools." >&2
            return 1
        fi
    fi
    if [[ "$selected" == software ]]; then
        # Drop every hardware selection before the fallback probe and client launch.
        unset VK_DRIVER_FILES VK_ICD_FILENAMES MESA_LOADER_DRIVER_OVERRIDE GALLIUM_DRIVER LIBGL_ALWAYS_SOFTWARE
        export LD_LIBRARY_PATH="$library_path"
        export LIBGL_ALWAYS_SOFTWARE=true GALLIUM_DRIVER=llvmpipe
        if ! timeout --kill-after=2s 12s env CODEX_EXPECT_RENDERER=llvmpipe \
                python3 -B "$software_probe" >> "$state/codex-gpu-probe.log" 2>&1; then
            reason="Debian llvmpipe offscreen probe failed or timed out; see codex-gpu-probe.log"
        fi
        # The real X11 window must present before trusting this path.  If even
        # llvmpipe cannot swap, Chromium still has a CPU compositor that does not
        # need GL; that is slower but displays the UI instead of a black window.
        reason="Debian llvmpipe offscreen and X11 presentation probes passed"
        if timeout --kill-after=2s 12s env CODEX_PROBE_PRESENTATION=1 CODEX_EXPECT_RENDERER=llvmpipe \
                python3 -B "$software_probe" >> "$state/codex-gpu-probe.log" 2>&1; then
            # Do not let Electron/ANGLE reselect a proprietary Vulkan path in compatibility mode.
            CODEX_GRAPHICS_CLIENT_ARGS=(--use-gl=angle --use-angle=gl)
            echo "Codex graphics: Debian Mesa llvmpipe ($reason)"
        else
            selected=software-cpu
            reason="llvmpipe X11 presentation unavailable; using Chromium software compositing"
            CODEX_GRAPHICS_CLIENT_ARGS=(--disable-gpu --disable-gpu-compositing)
            echo "Codex graphics: Chromium CPU compositor ($reason)"
        fi
    else
        CODEX_GRAPHICS_CLIENT_ARGS=()
        echo "Codex graphics: Mesa Zink/Turnip ($reason)"
    fi
    printf '{"requested":"%s","selected":"%s","reason":"%s"}\n' "$requested" "$selected" "$reason" > "$state/codex-graphics.json"
}
