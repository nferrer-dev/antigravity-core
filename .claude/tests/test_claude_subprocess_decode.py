"""Tool output decoding in the coherence bake and skill creator gates.

The gates run external tools and read their text output. Text mode without an
explicit encoding decodes with the locale code page (cp1252 on Windows), so some
UTF-8 bytes crash the read or drop the output. These tests feed undecodable
bytes through a fake tool and check that the gates never crash and that PASS or
FAIL still follows the same rules: the exit code, plus the results list for
opengrep. The audit's text report must also print when the console encoding
cannot show some of the decoded characters.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

bake = importlib.import_module("harness_core.coherence_bake_gate")
skill_gate = importlib.import_module("harness_core.skill_creator_gate")

# A lychee-style banner (U+1F50D is F0 9F 94 8D) followed by 0xFF. Byte 0x8D has
# no cp1252 mapping and 0xFF is never valid UTF-8, so a strict decode fails under
# both the Windows code page and a UTF-8 locale.
NOISY = b"\xf0\x9f\x94\x8d 416 Total \xff\n"

FAKE_TOOL = (
    "import sys\n"
    "sys.stdout.buffer.write(bytes.fromhex(sys.argv[1]))\n"
    "sys.stderr.buffer.write(bytes.fromhex(sys.argv[2]))\n"
    "sys.exit(int(sys.argv[3]))\n"
)

_REAL_RUN = subprocess.run


class SubprocessDecodeTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.fake = self.tmp / "fake_tool.py"
        self.fake.write_text(FAKE_TOOL, encoding="utf-8")

    def _fake_args(self, stdout: bytes, stderr: bytes = b"", rc: int = 0) -> list[str]:
        return ["-I", str(self.fake), stdout.hex(), stderr.hex(), str(rc)]

    def _fake_cmd(self, stdout: bytes, stderr: bytes = b"", rc: int = 0) -> list[str]:
        return [sys.executable, *self._fake_args(stdout, stderr, rc)]

    def _patched_run(self, stdout: bytes, rc: int):
        fake_cmd = self._fake_cmd(stdout, b"", rc)

        def run(_cmd, *args, **kwargs):
            return _REAL_RUN(fake_cmd, *args, **kwargs)

        return mock.patch.object(bake.subprocess, "run", run)

    def test_oss_pass_survives_undecodable_output(self) -> None:
        rec = bake._run_oss_subprocess(self._fake_cmd(NOISY), self.tmp, "lychee")
        self.assertEqual(rec["status"], "PASS")
        self.assertIn("416 Total", rec["detail"])

    def test_oss_nonzero_exit_still_fails(self) -> None:
        rec = bake._run_oss_subprocess(self._fake_cmd(NOISY, NOISY, rc=1), self.tmp, "lychee")
        self.assertEqual(rec["status"], "FAIL")
        self.assertIn("416 Total", rec["detail"])

    def test_opengrep_findings_with_undecodable_path_still_fail(self) -> None:
        payload = b'{"results": [{"path": "x\xff\x8d.py"}]}'
        rec = bake._run_oss_subprocess(self._fake_cmd(payload), self.tmp, "opengrep")
        self.assertEqual(rec["status"], "FAIL")

    def test_opengrep_empty_results_with_undecodable_text_pass(self) -> None:
        payload = b'{"results": [], "note": "\xf0\x9f\x94\x8d\xff"}'
        rec = bake._run_oss_subprocess(self._fake_cmd(payload), self.tmp, "opengrep")
        self.assertEqual(rec["status"], "PASS")

    def test_ruff_findings_survive_undecodable_output(self) -> None:
        line = b"a.py:1:1: F401 [*] `os` imported but unused \xff\x8d\n"
        with self._patched_run(line, rc=1):
            gaps = bake._run_repo_ruff_check(self.tmp, "[tool.ruff]\n")
        self.assertEqual(len(gaps), 1)
        self.assertTrue(gaps[0].startswith("ruff: a.py:1:1: F401"), gaps[0])

    def test_git_tracked_files_survive_undecodable_names(self) -> None:
        (self.tmp / ".git").mkdir()
        listing = b"skills/caf\xc3\xa9/SKILL.md\nskills/x\x8d\xff.py\n"
        with self._patched_run(listing, rc=0):
            files = bake._get_git_tracked_files(self.tmp)
        self.assertEqual(len(files), 2)
        self.assertEqual(files[0], "skills/caf\u00e9/SKILL.md")

    def test_skill_probe_keeps_undecodable_output(self) -> None:
        with mock.patch.object(skill_gate, "_resolve_skill_binary", return_value=(sys.executable, "skill-scanner")):
            rec = skill_gate._probe_skill_tool("skill-scanner", self._fake_args(NOISY))
        self.assertEqual(rec["status"], "PASS")
        self.assertIn("416 Total", rec["detail"])

    def _print_report(self, encoding: str, gaps: list[str], detail: str) -> str:
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding=encoding, errors="strict", newline="\n")
        self.addCleanup(stream.close)
        adapters = [{"tool": "lychee", "status": "FAIL", "engine": "lychee", "detail": detail}]
        with contextlib.redirect_stdout(stream):
            bake._print_audit_repo_text(gaps, adapters, [])
        stream.flush()
        return raw.getvalue().decode(encoding)

    def test_audit_text_report_escapes_what_a_cp1252_console_cannot_show(self) -> None:
        text = self._print_report("cp1252", ["ruff: caf\u00e9 \u4e2d.py:1:1: F401"], "\U0001f50d 416 Total \ufffd")
        self.assertIn("ruff: caf\u00e9 \\u4e2d.py:1:1: F401", text)
        self.assertIn("lychee: \\U0001f50d 416 Total \\ufffd", text)

    def test_audit_text_report_keeps_what_a_utf8_console_can_show(self) -> None:
        text = self._print_report("utf-8", [], "\U0001f50d 416 Total")
        self.assertIn("lychee: \U0001f50d 416 Total", text)


if __name__ == "__main__":
    unittest.main()
