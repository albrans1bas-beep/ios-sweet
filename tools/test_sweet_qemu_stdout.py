"""No-guest regression checks for restricted launcher stdout (issue #73)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_sweet_qemu import TOOL, fake_payload


FAKE_QEMU = r'''#!/usr/bin/env python3
import json
import os
import sys

if sys.argv[1:] == ['--version']:
    sys.stdout.buffer.write(b'QEMU emulator version 11.1.0 (caf\xe9 build)\n')
else:
    with open(os.environ['FAKE_QEMU_ARGV_LOG'], 'w') as log:
        json.dump(sys.argv[1:], log)
'''


class RestrictedStdoutTests(unittest.TestCase):
    def check_launch(self, encoding, bindir, escaped):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / bindir / 'qemu-system-aarch64'
            script.parent.mkdir()
            script.write_text(FAKE_QEMU, encoding='ascii')
            executable = script
            if os.name == 'nt':
                executable = script.with_suffix('.cmd')
                executable.write_text(
                    '@echo off\n"%FAKE_QEMU_PYTHON%" "%~dp0qemu-system-aarch64" %*\n',
                    encoding='ascii')
            else:
                script.chmod(0o755)

            payload = root / 'payload.bin'
            payload.write_bytes(fake_payload())
            out = root / 'out'
            argv_log = root / 'argv.json'
            proc = subprocess.run(
                [sys.executable, TOOL, str(payload), str(out), '--secs', '1'],
                env=dict(os.environ, QEMU_SYSTEM_AARCH64=str(executable),
                         FAKE_QEMU_PYTHON=sys.executable, FAKE_QEMU_ARGV_LOG=str(argv_log),
                         PYTHONIOENCODING=encoding),
                capture_output=True, timeout=120)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn(escaped, proc.stdout, proc.stderr)
            self.assertIn('-M', json.loads(argv_log.read_bytes()))
            self.assertEqual(json.loads((out / 'result.json').read_bytes())['status'],
                             'qemu_exited')

    def test_cp1252_stdout_with_cp1252_banner(self):
        self.check_launch('cp1252', 'bin', br'caf\ufffd build')

    def test_ascii_stdout_with_accented_executable_path(self):
        self.check_launch('ascii', 'café', br'caf\xe9')


if __name__ == '__main__':
    unittest.main(verbosity=2)
