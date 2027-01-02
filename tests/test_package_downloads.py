"""Simulate delayed package fetches without invoking system package tools."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'install_media_packages.sh'


class PackageDownloadTests(unittest.TestCase):
    def simulate(self, failures, stage='--download-only'):
        # Use only bash builtins, with an empty search path even if a stub changes.
        harness = r'''
        calls=0
        sudo() {
          printf '%s\n' "$*"
          if [[ "$*" == *"$STAGE"* ]]; then
            calls=$((calls + 1))
            if (( calls <= FAILURES )); then return 124; fi
          fi
          return 0
        }
        sleep() { printf 'wait %s\n' "$1"; }
        source "$1"
        '''
        with tempfile.TemporaryDirectory() as empty:
            return subprocess.run(
                [shutil.which('bash'), '--noprofile', '--norc', '-c', harness, 'test', str(SCRIPT)],
                env={'PATH': empty, 'FAILURES': str(failures), 'STAGE': stage},
                capture_output=True, text=True, timeout=5)

    def test_success_installs_the_same_packages_once_from_cache(self):
        result = self.simulate(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        update, download, install = result.stdout.splitlines()
        self.assertIn('timeout --kill-after=10s 60s', update)
        self.assertIn('timeout --kill-after=10s 120s', download)
        self.assertTrue(install.startswith('apt-get install -y --no-download '))
        self.assertEqual(download.split('--download-only ')[1], install.split('--no-download ')[1])

    def test_stalled_transfer_retries_before_single_install(self):
        result = self.simulate(2)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count('--download-only'), 3)
        self.assertEqual(result.stdout.count('--no-download'), 1)
        self.assertEqual(result.stdout.count('120s apt-get'), 2)
        self.assertEqual(result.stdout.count('45m apt-get'), 1)
        self.assertEqual(result.stdout.count('Acquire::http::Timeout=30'), 4)
        self.assertEqual([line for line in result.stdout.splitlines() if line.startswith('wait')],
                         ['wait 5', 'wait 10'])

    def test_exhausted_retries_preserve_failure_and_skip_install(self):
        result = self.simulate(3)
        self.assertEqual(result.returncode, 124)
        self.assertEqual(result.stdout.count('--download-only'), 3)
        self.assertNotIn('--no-download', result.stdout)

    def test_slow_index_download_can_finish_on_final_attempt(self):
        result = self.simulate(2, 'update -qq')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count('60s apt-get'), 2)
        self.assertEqual(result.stdout.count('3m apt-get'), 1)
        self.assertEqual(result.stdout.count('--download-only'), 1)
        self.assertEqual(result.stdout.count('--no-download'), 1)
