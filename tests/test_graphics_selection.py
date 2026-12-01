"""Exercise the real shell selector; probes are test doubles, never GPU evidence."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix", "Requires bash/Linux")
class GraphicsSelectionTest(unittest.TestCase):
    def run_selector(self, mode, hardware_probe=None, software_probe=0, presentation_probe=0, presentation_output=''):
        """Run the shell selector with a fake GPU prefix.

        ``hardware_probe`` is a shell snippet for the offscreen Zink probe;
        ``software_probe`` and ``presentation_probe`` are exit codes for the
        llvmpipe probe, respectively in its offscreen and X11 presentation modes.
        """
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            prefix = home / 'gpu'
            for name in ['lib/libGL.so.1', 'lib/libEGL.so.1', 'lib/libvulkan_freedreno.so',
                         'share/vulkan/icd.d/freedreno_icd.aarch64.json']:
                file = prefix / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            device = home / 'kgsl'
            probe_script = home / 'software-probe.py'
            probe_script.write_text(
                'import os, sys\n'
                'import sys\n'
                'if os.environ.get("CODEX_PROBE_PRESENTATION") == "1":\n'
                '    sys.stderr.write(%r)\n'
                '    sys.exit(%d)\n' % (presentation_output, presentation_probe) +
                'sys.exit(%d)\n' % software_probe)
            if hardware_probe is not None:
                device.touch()
                file = prefix / 'bin/glx-clear-probe'
                file.parent.mkdir()
                file.write_text('#!/bin/bash\n' + hardware_probe + '\n')
                file.chmod(0o700)
            shell = '\n'.join([
                'source "$SELECTOR"',
                'codex_select_graphics',
                'result=$?',
                'printf "RESULT=%s SW=%s GALLIUM=%s VK=%s LD=%s ARGS=%s\\n" '
                '"$result" "${LIBGL_ALWAYS_SOFTWARE:-}" "${GALLIUM_DRIVER:-}" '
                '"${VK_DRIVER_FILES:-}" "${LD_LIBRARY_PATH:-}" '
                '"${CODEX_GRAPHICS_CLIENT_ARGS[*]:-}"',
                'exit "$result"',
            ])
            env = dict(os.environ, HOME=str(home),
                       SELECTOR=str(ROOT / 'runtime/guest/codex-graphics.sh'),
                       CODEX_GRAPHICS_MODE=mode, CODEX_GPU_PREFIX=str(prefix),
                       CODEX_KGSL_DEVICE=str(device), CODEX_SOFTWARE_PROBE=str(probe_script),
                       LD_LIBRARY_PATH=str(prefix / 'lib') + ':/keep-native-libs',
                       VK_DRIVER_FILES='stale', LIBGL_ALWAYS_SOFTWARE='stale')
            return subprocess.run(['bash', '-c', shell], env=env, text=True,
                                  capture_output=True, timeout=15)

    def test_auto_without_kgsl_uses_software_and_clears_icd(self):
        run = self.run_selector('auto')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('SW=true GALLIUM=llvmpipe VK= LD=/keep-native-libs', run.stdout)
        self.assertIn('ARGS=--use-gl=angle --use-angle=gl', run.stdout)

    def test_software_does_not_attempt_hardware(self):
        run = self.run_selector('software', 'exit 99')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('GALLIUM=llvmpipe', run.stdout)

    def test_failed_hardware_probe_falls_back_in_auto(self):
        run = self.run_selector('auto', 'exit 1')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('GALLIUM=llvmpipe', run.stdout)

    def test_passing_offscreen_probe_still_requires_real_presentation(self):
        run = self.run_selector('auto', 'exit 0', presentation_probe=1)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('GALLIUM=llvmpipe', run.stdout)
        self.assertNotIn('GALLIUM=zink', run.stdout)

    def test_zink_swapchain_error_on_stderr_forces_software_even_with_exit_zero(self):
        run = self.run_selector('auto', 'exit 0', presentation_output='MESA: error: zink: could not create swapchain')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('GALLIUM=llvmpipe', run.stdout)
        self.assertNotIn('GALLIUM=zink', run.stdout)

    def test_offscreen_and_presentation_probes_select_hardware(self):
        run = self.run_selector('auto', 'exit 0')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('SW= GALLIUM=zink VK=', run.stdout)
        self.assertNotIn('disable-gpu', run.stdout)

    def test_llvmpipe_presentation_failure_uses_chromium_cpu_compositor(self):
        run = self.run_selector('software', software_probe=1, presentation_probe=1)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('SW=true GALLIUM=llvmpipe', run.stdout)
        self.assertIn('ARGS=--disable-gpu --disable-gpu-compositing', run.stdout)

    def test_explicit_acceleration_fails_clearly(self):
        run = self.run_selector('hardware', 'exit 1')
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('Select compatibility mode', run.stderr)

    def test_invalid_mode_is_rejected(self):
        self.assertNotEqual(self.run_selector('invalid').returncode, 0)


if __name__ == '__main__':
    unittest.main()
