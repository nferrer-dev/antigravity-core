"""Offline regression tests for causal telemetry secret, URL credential, and home-path redaction."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness_core import guard, telemetry, validate_core  # noqa: E402

AG_GUARD = REPO_ROOT / ".agents" / "hooks" / "ag_guard.py"
AG_TEL = REPO_ROOT / ".agents" / "hooks" / "telemetry_append.py"
_HARNESS_DIR_VARS = ("CLAUDE_PROJECT_DIR", "CODEX_PROJECT_DIR", "OPENCODE_PROJECT_DIR")


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return subprocess environment isolated from repo-level telemetry env vars."""
    env = dict(os.environ)
    for key in _HARNESS_DIR_VARS:
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _cred_url(scheme: str, user: str, passwd: str, rest: str) -> str:
    """Build a synthetic URL containing userinfo without triggering static secret scanners."""
    return "".join((scheme, "://", user, ":", passwd, "@", rest))


def _build_synthetic_secrets() -> dict[str, str]:
    """Assemble synthetic credential test strings dynamically without literal repo secrets."""
    jwt_hdr = "eyJ" + "hbGciOiJIUzI1NiJ9"
    jwt_pay = "eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0"
    jwt_sig = "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    return {
        "ghp": "ghp_" + ("A1b2C3d4E5" * 4),
        "gho": "gho_" + ("Z9y8X7w6V5" * 4),
        "ghu": "ghu_" + ("Q1w2E3r4T5" * 4),
        "ghs": "ghs_" + ("M1n2B3v4C5" * 4),
        "ghr": "ghr_" + ("P1o2I3u4Y5" * 4),
        "gh_pat": "github_pat_" + "11AA" + ("B2c3D4e5F6g7H8i9J0" * 3),
        "akia": "AKIA" + "IOSFODNN7EXAMPLE",
        "asia": "ASIA" + "IOSFODNN7EXAMPLE",
        "sk_proj": "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4",
        "sk_ant": "sk-ant-api03-" + "A1b2C3d4E5f6G7h8I9j0K1l2",
        "sk_legacy": "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2",
        "gapi": "AIzaSy" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q",
        "stripe": "sk_live_" + ("9876543210abcdef" * 2),
        "hf": "hf_" + ("aBcDeFgHiJkLmNoPqRsTuVwXyZ12345678"),
        "xoxb": "xoxb-" + "123456789012" + "-AbCdEfGhIjKlMnOp",
        "xoxa": "xoxa-" + "123456789012" + "-QrStUvWxYz123456",
        "xoxp": "xoxp-" + "123456789012" + "-AbCdEfGhIjKlMnOp",
        "xoxr": "xoxr-" + "123456789012" + "-AbCdEfGhIjKlMnOp",
        "xoxs": "xoxs-" + "123456789012" + "-AbCdEfGhIjKlMnOp",
        "jwt": ".".join((jwt_hdr, jwt_pay, jwt_sig)),
        "pem_hdr": "-----BEGIN " + "RSA PRIVATE KEY-----",
        "pem_end": "-----END " + "RSA PRIVATE KEY-----",
        "b64_basic": "YWxpY2U6" + "czNjcjN0UDFzcw==",
        "bearer_tok": "tok_" + "AbCdEf1234567890GhIj",
        "url_pass": "s3cr3tP4ss!" + "xyz",
        "kv_secret": "val_" + "9x8y7z6w5v4u3t2s1r",
    }


class TelemetryRedactionTests(unittest.TestCase):
    """Verify telemetry scrubbing across direct calls, PreToolUse guard blocks, and Stop hooks."""

    def setUp(self) -> None:
        self.sec = _build_synthetic_secrets()

    def test_vendor_tokens_jwt_and_pem_redacted(self) -> None:
        toks = self.sec
        for key in (
            "ghp", "gho", "ghu", "ghs", "ghr", "gh_pat",
            "akia", "asia", "sk_proj", "sk_ant", "sk_legacy",
            "gapi", "stripe", "hf",
            "xoxb", "xoxa", "xoxp", "xoxr", "xoxs", "jwt",
        ):
            val = toks[key]
            out = telemetry.redact_telemetry_text(f"token is {val} done")
            self.assertEqual(out, "token is [REDACTED] done", f"failed on {key}")
            self.assertNotIn(val, out)

        pem_block = f"{toks['pem_hdr']}\nMIIEowIBAAKCAQEAtest\n{toks['pem_end']}"
        pem_out = telemetry.redact_telemetry_text(f"key: {pem_block}")
        self.assertNotIn("MIIEowIBAAKCAQEAtest", pem_out)
        self.assertIn("[REDACTED]", pem_out)

        pem_single = f"found {toks['pem_hdr']} b3BlbnNzaC1rZXktdjEAAAA"
        pem_single_out = telemetry.redact_telemetry_text(pem_single)
        self.assertNotIn("b3BlbnNzaC1rZXktdjEAAAA", pem_single_out)
        self.assertIn("[REDACTED]", pem_single_out)

        enc_pem = (
            f"{toks['pem_hdr']}\n"
            "Proc-Type: 4,ENCRYPTED\n"
            "DEK-Info: AES-128-CBC,1234567890ABCDEF\n\n"
            "MIIEowIBAAKCAQEAtest\n"
            f"{toks['pem_end']}"
        )
        enc_out = telemetry.redact_telemetry_text(f"enc: {enc_pem}")
        self.assertEqual(enc_out, "enc: [REDACTED]")

        openssh_hdr = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        trunc_pem = f"{openssh_hdr}\nb3BlbnNzaC1rZXktdjEAAAA\nAAAAlwAAAAdzc2gtcnNh\nAQAB\nnext line of prose"
        trunc_out = telemetry.redact_telemetry_text(trunc_pem)
        self.assertEqual(trunc_out, "[REDACTED]\nnext line of prose")

    def test_auth_headers_and_bearer_basic_schemes(self) -> None:
        b_tok = self.sec["bearer_tok"]
        b_64 = self.sec["b64_basic"]
        sv = self.sec["kv_secret"]
        cases = (
            (f"Authorization: Bearer {b_tok}", "Authorization: Bearer [REDACTED]"),
            (f"Authorization: Basic {b_64}", "Authorization: Basic [REDACTED]"),
            (f"Authorization: Token {b_tok}", "Authorization: Token [REDACTED]"),
            (f"Proxy-Authorization: Bearer {b_tok}", "Proxy-Authorization: Bearer [REDACTED]"),
            (f'{{"Authorization": "Bearer {b_tok}"}}', '{"Authorization": "Bearer [REDACTED]"}'),
            (f"header Bearer {b_tok} ok", "header Bearer [REDACTED] ok"),
            (f"header Basic {b_64} ok", "header Basic [REDACTED] ok"),
            (f"basic Basic {b_64} ok", "basic Basic [REDACTED] ok"),
            (f"Authorization: Splunk {sv}", "Authorization: Splunk [REDACTED]"),
            (f'{{"Authorization": "Splunk {sv}"}}', '{"Authorization": "Splunk [REDACTED]"}'),
            (rf'\"Authorization\": \"Splunk {sv}\"', r'\"Authorization\": \"Splunk [REDACTED]\"'),
            ("Authorization: rawtok123 failed", "Authorization: [REDACTED] failed"),
            (f"api_key: Token {sv}", "api_key: Token [REDACTED]"),
            ("api_key: Bearer mysecrettok", "api_key: Bearer [REDACTED]"),
            ("token=Bearer mysecrettok", "token=Bearer [REDACTED]"),
            ("token: Bearer [REDACTED]sneaky_secret_val", "token: Bearer [REDACTED]"),
            ('{"Authorization": "Bearer [REDACTED]sneaky_secret_val"}', '{"Authorization": "Bearer [REDACTED]"}'),
        )
        for raw, expected in cases:
            out = telemetry.redact_telemetry_text(raw)
            self.assertEqual(out, expected)
            self.assertNotIn(b_tok, out)
            self.assertNotIn(b_64, out)
            self.assertNotIn(sv, out)
            self.assertNotIn("mysecrettok", out)
            self.assertNotIn("sneaky_secret_val", out)

    def test_kv_secrets_across_cli_headers_env_and_url_query(self) -> None:
        sv = self.sec["kv_secret"]
        up = self.sec["url_pass"]
        samples = (
            f"curl --api-key {sv} https://example.com",
            f"curl --api-key={sv} https://example.com",
            f'cli --password "{up} space" --sig {sv}',
            f"Invoke-Tool -Password {sv} -u alice:{up}",
            f"X-API-Key: {sv} X-Amz-Signature: {sv}",
            f'{{"api_key": "{sv}", "password": "{up}", "client_secret": "{sv}"}}',
            f"export OPENAI_API_KEY={sv} AWS_SECRET={sv} DB_PASSWD={sv} AUTH={sv}",
            f'$env:DB_PASSWORD = "{sv}"',
            f"Server=db.example.com;Pwd={sv};",
            rf'curl -d "{{\"api_key\": \"{sv}\", \"password\": \"{up}\"}}"',
            rf'curl -H \"X-API-Key: {sv}\" https://example.com',
            (
                f"https://example.com/hook?api_key={sv}&token={sv}&sig={sv}&key={sv}"
                f"&auth={sv}&pwd={sv}&passwd={sv}&password={sv}&secret={sv}#frag"
            ),
            f"https://example.com/cb?api_key={sv}#access_token={up}&id_token={sv}",
        )
        for raw in samples:
            out = telemetry.redact_telemetry_text(raw)
            self.assertNotIn(sv, out, raw)
            self.assertNotIn(up, out, raw)
            self.assertIn("[REDACTED]", out, raw)
        self.assertIn("https://example.com/hook?", telemetry.redact_telemetry_text(samples[-2]))
        self.assertIn("#frag", telemetry.redact_telemetry_text(samples[-2]))
        self.assertEqual(
            telemetry.redact_telemetry_text(samples[-1]),
            "https://example.com/cb?api_key=[REDACTED]#access_token=[REDACTED]&id_token=[REDACTED]",
        )
        self.assertEqual(
            telemetry.redact_telemetry_text(r'curl -d "{\"api_key\": \"\"}"'),
            r'curl -d "{\"api_key\": \"\"}"',
        )

    def test_url_userinfo_redaction_and_benign_urls(self) -> None:
        up = self.sec["url_pass"]
        ghp = self.sec["ghp"]
        cases = (
            (_cred_url("https", "alice", up, "db.example.com/prod"), "https://[REDACTED]@db.example.com/prod"),
            (
                _cred_url("postgres", "admin", up, "db.example.com:5432/app"),
                "postgres://[REDACTED]@db.example.com:5432/app",
            ),
            (_cred_url("https", "alice", "", "db.example.com/prod"), "https://[REDACTED]@db.example.com/prod"),
            (_cred_url("https", "", up, "db.example.com/prod"), "https://[REDACTED]@db.example.com/prod"),
            (_cred_url("https", "alice", up, "[::1]:8080/admin"), "https://[REDACTED]@[::1]:8080/admin"),
            (_cred_url("https", "alice", ghp, "github.com/org/repo.git"), "https://[REDACTED]@github.com/org/repo.git"),
        )
        for raw, expected in cases:
            out = telemetry.redact_telemetry_text(raw)
            self.assertEqual(out, expected)
            self.assertNotIn("alice", out)
            self.assertNotIn(up, out)
            self.assertNotIn(ghp, out)

        for benign in (
            "ssh://git@github.com/org/repo.git",
            "https://example.com/home/pricing",
        ):
            self.assertEqual(telemetry.redact_telemetry_text(benign), benign)

    def test_local_home_paths_and_non_home_paths(self) -> None:
        cases = (
            (r"C:\Users\alice\.env", "<USER_HOME>/.env"),
            ("C:/Users/alice/docs/key.pem", "<USER_HOME>/docs/key.pem"),
            (r"C:\\Users\\alice\\app.py", "<USER_HOME>/app.py"),
            (r"\\?\C:\Users\alice\.env", "<USER_HOME>/.env"),
            (r"\\127.0.0.1\c$\Users\alice\.env", "<USER_HOME>/.env"),
            ("/mnt/c/Users/alice/.env", "<USER_HOME>/.env"),
            ("/Users/bob/.ssh/id_rsa", "<USER_HOME>/.ssh/id_rsa"),
            ("/home/bob/project/app.py", "<USER_HOME>/project/app.py"),
            (r"C:\Users\alice", "<USER_HOME>"),
            ("/home/bob", "<USER_HOME>"),
        )
        for raw, expected in cases:
            out = telemetry.redact_telemetry_text(raw)
            self.assertEqual(out, expected, raw)
            self.assertNotIn("alice", out)
            self.assertNotIn("bob", out)

        for safe_path in (
            "https://example.com/home/pricing",
            r"C:\Projects\antigravity-core\.agents\AGENTS.md",
        ):
            self.assertEqual(telemetry.redact_telemetry_text(safe_path), safe_path)

    def test_false_positives_idempotency_bypass_prefix_and_redos(self) -> None:
        sha_hex = "0123456789abcdef" * 4
        benign = (
            f"monkey=123 author=alice design=ok sha256={sha_hex} "
            "pwd -P ssh://git@github.com/org/repo.git Basic validation on Bearer header"
        )
        self.assertEqual(telemetry.redact_telemetry_text(benign), benign)

        sv = self.sec["kv_secret"]
        idempotent_samples = (
            f"[https://example.com/?api_key={sv}]",
            _cred_url("https", "alice", self.sec["url_pass"], f"db.example.com/?token={sv}"),
            r"C:\Users\alice\.env Authorization: Bearer " + self.sec["bearer_tok"],
        )
        for sample in idempotent_samples:
            once = telemetry.redact_telemetry_text(sample)
            twice = telemetry.redact_telemetry_text(once)
            self.assertEqual(twice, once)

        sneaky = telemetry.redact_telemetry_text("token=[REDACTED]sneaky_secret_val")
        self.assertEqual(sneaky, "token=[REDACTED]")
        self.assertNotIn("sneaky_secret_val", sneaky)

        t0 = time.perf_counter()
        adversarial = ("a_" * 2000) + "=value"
        telemetry.redact_telemetry_text(adversarial)
        self.assertLess(time.perf_counter() - t0, 0.2)

    def test_pre_truncation_180_and_400_bounds(self) -> None:
        ghp = self.sec["ghp"]
        up = self.sec["url_pass"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tel_path = root / "agentic_telemetry.md"
            events_path = root / "telemetry_events.jsonl"
            padded = "BLOCKING: " + ("x" * 160) + " " + ghp
            appended = telemetry.append_telemetry_record(
                tel_path,
                padded,
                conv_id="conv-trunc",
                source="Hook",
                events_jsonl=events_path,
            )
            self.assertTrue(appended)
            md_txt = tel_path.read_text(encoding="utf-8")
            jsonl_txt = events_path.read_text(encoding="utf-8")
            self.assertEqual(validate_core.verify_telemetry_chain(md_txt, "tel.md"), [])
            for prefix in ("ghp_", ghp[:8]):
                self.assertNotIn(prefix, md_txt)
                self.assertNotIn(prefix, jsonl_txt)

            art_dir = root / "art"
            art_dir.mkdir()
            long_reason = ("r" * 392) + f"token={up}"
            guard._record_blocked_telemetry(
                {"art_dir": str(art_dir), "harness": "antigravity", "cwd": str(root)},
                "deny",
                "secret-file-access",
                long_reason,
            )
            g_md = (art_dir / "agentic_telemetry.md").read_text(encoding="utf-8")
            g_jsonl = (art_dir / "telemetry_events.jsonl").read_text(encoding="utf-8")
            self.assertEqual(validate_core.verify_telemetry_chain(g_md, "g_tel.md"), [])
            for prefix in (up[:6], "token=" + up[:2]):
                self.assertNotIn(prefix, g_md)
                self.assertNotIn(prefix, g_jsonl)

    def test_pretool_blocked_telemetry_direct_and_end_to_end(self) -> None:
        up = self.sec["url_pass"]
        sv = self.sec["kv_secret"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            art_dir = root / "art"
            art_dir.mkdir()
            guard._record_blocked_telemetry(
                {"art_dir": str(art_dir), "harness": "antigravity", "cwd": str(root)},
                f"deny token={sv}",
                rf"rule C:\Users\alice\.env api_key={sv}",
                rf"Blocked {_cred_url('https', 'alice', up, '169.254.169.254/latest')}?token={sv}"
                + r" at C:\Users\alice\.env",
            )
            tel_file = art_dir / "agentic_telemetry.md"
            events_file = art_dir / "telemetry_events.jsonl"
            md_txt = tel_file.read_text(encoding="utf-8")
            jsonl_txt = events_file.read_text(encoding="utf-8")
            self.assertEqual(validate_core.verify_telemetry_chain(md_txt, "tel.md"), [])
            for sensitive in ("alice", up, sv):
                self.assertNotIn(sensitive, md_txt)
                self.assertNotIn(sensitive, jsonl_txt)

            sub_art = root / "sub_art"
            sub_art.mkdir()
            ssrf_payload = json.dumps(
                {
                    "artifactDirectoryPath": str(sub_art),
                    "toolCall": {
                        "name": "read_url_content",
                        "args": {
                            "Url": _cred_url("http", "alice", up, f"169.254.169.254/latest?token={sv}&api_key={sv}"),
                        },
                    },
                }
            )
            res_ssrf = subprocess.run(
                [sys.executable, "-B", "-S", str(AG_GUARD), "--harness", "antigravity"],
                input=ssrf_payload,
                capture_output=True,
                text=True,
                env=_clean_env(),
                timeout=10,
            )
            self.assertEqual(res_ssrf.returncode, 0, res_ssrf.stderr)
            self.assertEqual(json.loads(res_ssrf.stdout.strip())["decision"], "deny")

            secret_payload = json.dumps(
                {
                    "artifactDirectoryPath": str(sub_art),
                    "toolCall": {
                        "name": "view_file",
                        "args": {"AbsolutePath": r"C:\Users\alice\.ssh\id_rsa"},
                    },
                }
            )
            res_sec = subprocess.run(
                [sys.executable, "-B", "-S", str(AG_GUARD), "--harness", "antigravity"],
                input=secret_payload,
                capture_output=True,
                text=True,
                env=_clean_env(),
                timeout=10,
            )
            self.assertEqual(res_sec.returncode, 0, res_sec.stderr)
            self.assertEqual(json.loads(res_sec.stdout.strip())["decision"], "deny")

            sub_md = (sub_art / "agentic_telemetry.md").read_text(encoding="utf-8")
            sub_jsonl = (sub_art / "telemetry_events.jsonl").read_text(encoding="utf-8")
            self.assertEqual(validate_core.verify_telemetry_chain(sub_md, "sub_tel.md"), [])
            for sensitive in ("alice", up, sv):
                self.assertNotIn(sensitive, sub_md)
                self.assertNotIn(sensitive, sub_jsonl)
            self.assertIn(r"<USER_HOME>/.ssh\id_rsa", sub_md)
            self.assertIn("http://[REDACTED]@169.254.169.254/latest", sub_md)

    def test_stop_hook_and_transcript_fallback_redaction(self) -> None:
        ghp = self.sec["ghp"]
        up = self.sec["url_pass"]
        sv = self.sec["kv_secret"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            art_dir = root / "stop_art"
            art_dir.mkdir()
            stop_pay = json.dumps(
                {
                    "conversationId": f"conv?token={sv}",
                    "terminationReason": rf"Stop /home/bob/work password={up}",
                    "artifactDirectoryPath": str(art_dir),
                    "last_assistant_message": (
                        f"[VERDICT: REJECT] BLOCKING: failed {_cred_url('https', 'alice', up, 'example.com/?api_key=')}"
                        + f"{sv} token={ghp} "
                        + r"at C:\Users\alice\.env and /home/bob/app.py"
                    ),
                }
            )
            res = subprocess.run(
                [sys.executable, "-B", "-S", str(AG_TEL), "--harness", "antigravity"],
                input=stop_pay,
                capture_output=True,
                text=True,
                env=_clean_env(),
                timeout=10,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(json.loads(res.stdout.strip())["decision"], "allow")
            md_txt = (art_dir / "agentic_telemetry.md").read_text(encoding="utf-8")
            jsonl_txt = (art_dir / "telemetry_events.jsonl").read_text(encoding="utf-8")
            self.assertIn("VERDICT:REJECT", md_txt)
            self.assertIn("BLOCKING", md_txt)
            self.assertEqual(validate_core.verify_telemetry_chain(md_txt, "stop_tel.md"), [])
            for sensitive in (ghp, up, sv, "alice", "bob"):
                self.assertNotIn(sensitive, md_txt)
                self.assertNotIn(sensitive, jsonl_txt)

            tr_path = art_dir / "transcript.jsonl"
            tr_msg = f"<BLAST_RADIUS> Bearer {self.sec['bearer_tok']} /Users/bob/.env"
            tr_path.write_text(
                json.dumps({"role": "assistant", "content": tr_msg}) + "\n",
                encoding="utf-8",
            )
            tr_pay = json.dumps(
                {
                    "conversationId": "conv-tr",
                    "terminationReason": "AGENT_STOP",
                    "fullyIdle": True,
                    "artifactDirectoryPath": str(art_dir),
                    "transcriptPath": str(tr_path),
                }
            )
            res_tr = subprocess.run(
                [sys.executable, "-B", "-S", str(AG_TEL), "--harness", "antigravity"],
                input=tr_pay,
                capture_output=True,
                text=True,
                env=_clean_env(),
                timeout=10,
            )
            self.assertEqual(res_tr.returncode, 0, res_tr.stderr)
            md_after = (art_dir / "agentic_telemetry.md").read_text(encoding="utf-8")
            jsonl_after = (art_dir / "telemetry_events.jsonl").read_text(encoding="utf-8")
            self.assertIn("BLAST_RADIUS", md_after)
            self.assertNotIn(self.sec["bearer_tok"], md_after)
            self.assertNotIn("bob", md_after)
            self.assertNotIn(self.sec["bearer_tok"], jsonl_after)
            self.assertEqual(validate_core.verify_telemetry_chain(md_after, "tr_tel.md"), [])

            direct_dir = root / "direct_stop"
            direct_dir.mkdir()
            telemetry._record_stop_payload(
                {
                    "conversationId": f"conv-direct?api_key={sv}",
                    "terminationReason": rf"SubagentStop C:\Users\alice\repo password={up}",
                    "artifactDirectoryPath": str(direct_dir),
                    "last_assistant_message": f"[VERDICT: PROCEED_FIX] bearer Bearer {self.sec['bearer_tok']}",
                },
                "antigravity",
            )
            d_md = (direct_dir / "agentic_telemetry.md").read_text(encoding="utf-8")
            d_jsonl = (direct_dir / "telemetry_events.jsonl").read_text(encoding="utf-8")
            self.assertIn("VERDICT:PROCEED_FIX", d_md)
            self.assertEqual(validate_core.verify_telemetry_chain(d_md, "direct_stop.md"), [])
            for sensitive in (sv, up, self.sec["bearer_tok"], "alice"):
                self.assertNotIn(sensitive, d_md)
                self.assertNotIn(sensitive, d_jsonl)

    def test_critical_markers_dedup_and_hash_chain_preserved(self) -> None:
        markers = (
            "[VERDICT: REJECT]",
            "[VERDICT: PROCEED_FIX]",
            "[GLOBAL VERDICT: REJECT]",
            "[GLOBAL VERDICT: PROCEED]",
            "<BLAST_RADIUS>",
            "BLOCKING:",
        )
        for marker in markers:
            sample = f"{marker} {_cred_url('https', 'alice', self.sec['url_pass'], 'example.com/path')}"
            redacted = telemetry.redact_telemetry_text(sample)
            self.assertIn(marker, redacted)
            self.assertEqual(telemetry.extract_critical_tags(redacted), telemetry.extract_critical_tags(sample))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tel_path = root / "agentic_telemetry.md"
            events_path = root / "telemetry_events.jsonl"
            msg1 = (
                f"[VERDICT: REJECT] leaked "
                f"{_cred_url('https', 'alice', self.sec['url_pass'], 'example.com/?api_key=')}{self.sec['kv_secret']}"
            )
            msg2 = (
                f"[VERDICT: REJECT] leaked "
                f"{_cred_url('https', 'bob', self.sec['url_pass'], 'example.com/?api_key=')}{self.sec['ghp']}"
            )
            msg3 = "[GLOBAL VERDICT: PROCEED] verified clean"
            self.assertTrue(
                telemetry.append_telemetry_record(
                    tel_path,
                    msg1,
                    conv_id=f"c1?token={self.sec['kv_secret']}",
                    source=rf"Hook C:\Users\alice\run api_key={self.sec['kv_secret']}",
                    events_jsonl=events_path,
                )
            )
            self.assertFalse(
                telemetry.append_telemetry_record(
                    tel_path,
                    msg1,
                    conv_id=f"c1?token={self.sec['kv_secret']}",
                    source=rf"Hook C:\Users\alice\run api_key={self.sec['kv_secret']}",
                    events_jsonl=events_path,
                )
            )
            self.assertFalse(
                telemetry.append_telemetry_record(
                    tel_path,
                    msg2,
                    conv_id="c1?token=[REDACTED]",
                    source="Hook <USER_HOME>/run api_key=[REDACTED]",
                    events_jsonl=events_path,
                )
            )
            self.assertTrue(telemetry.append_telemetry_record(tel_path, msg3, conv_id="c1", events_jsonl=events_path))

            raw_md = tel_path.read_text(encoding="utf-8")
            raw_jsonl = events_path.read_text(encoding="utf-8")
            for sensitive in ("alice", "bob", self.sec["url_pass"], self.sec["kv_secret"], self.sec["ghp"]):
                self.assertNotIn(sensitive, raw_md)
                self.assertNotIn(sensitive, raw_jsonl)
            lines = [ln for ln in raw_md.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 2)
            self.assertEqual(validate_core.verify_telemetry_chain("\n".join(lines), "dedup.md"), [])
            self.assertEqual(len(raw_jsonl.splitlines()), 2)

    def test_url_userinfo_redos_and_single_pass_stop_hook(self) -> None:
        adversarial_cases = (
            "x" * 100000,
            "a." * 50000,
            "https://" + "a" * 50000 + ":" + "b" * 50000,
            "https://" + "a" * 50000 + ":" + "b" * 50000 + " foo@bar",
        )
        for payload in adversarial_cases:
            t0 = time.perf_counter()
            telemetry.redact_telemetry_text(payload)
            self.assertLess(time.perf_counter() - t0, 0.25)

        userinfo_cases = (
            "a" * 100000,
            "a." * 50000,
            "https://" + "a" * 50000 + ":" + "b" * 50000 + " foo@bar",
        )
        for payload in userinfo_cases:
            t0 = time.perf_counter()
            telemetry._URL_USERINFO_RE.sub(rf"\1{telemetry._REDACTED}@", payload)
            self.assertLess(time.perf_counter() - t0, 0.25)

        long_url = "https://alice:" + "s" * 2000 + "@db.example.com/prod"
        self.assertEqual(telemetry.redact_telemetry_text(long_url), "https://[REDACTED]@db.example.com/prod")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            direct_art = root / "direct_art"
            direct_art.mkdir()
            large_msg = "BLOCKING: " + ("a" * 2500)
            with mock.patch.object(
                telemetry, "redact_telemetry_text", wraps=telemetry.redact_telemetry_text
            ) as spy:
                telemetry._record_stop_payload(
                    {
                        "hook_event_name": "Stop",
                        "conversationId": "conv-single-pass",
                        "artifactDirectoryPath": str(direct_art),
                        "last_assistant_message": large_msg,
                    },
                    "antigravity",
                )
            large_calls = [c for c in spy.call_args_list if c.args and len(str(c.args[0])) >= 2000]
            self.assertEqual(len(large_calls), 1)

            hook_art = root / "hook_50k"
            hook_art.mkdir()
            stop_pay = json.dumps(
                {
                    "hook_event_name": "Stop",
                    "conversationId": "test-50k",
                    "artifactDirectoryPath": str(hook_art),
                    "last_assistant_message": "BLOCKING: " + ("a" * 50000),
                }
            )
            t0 = time.perf_counter()
            res = subprocess.run(
                [sys.executable, "-B", "-S", str(AG_TEL), "--harness", "antigravity"],
                input=stop_pay,
                capture_output=True,
                text=True,
                env=_clean_env(),
                timeout=10,
            )
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 2.0)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stderr.strip(), "")
            tel_file = hook_art / "agentic_telemetry.md"
            self.assertTrue(tel_file.is_file())
            md_txt = tel_file.read_text(encoding="utf-8")
            self.assertIn("BLOCKING", md_txt)
            self.assertEqual(validate_core.verify_telemetry_chain(md_txt, "stop_50k.md"), [])

    def test_multifragment_url_no_recursion_and_query_fragment_preservation(self) -> None:
        frag_url = "https://example.com/" + ("?token=abc#" * 1000)
        t0 = time.perf_counter()
        red_frag = telemetry.redact_telemetry_text(frag_url)
        self.assertLess(time.perf_counter() - t0, 0.25)
        self.assertEqual(red_frag, "https://example.com/" + ("?token=[REDACTED]#" * 1000))
        self.assertNotIn("abc", red_frag)

        cases = (
            (
                "https://example.com/cb?api_key=val#access_token=val2&id_token=val3",
                "https://example.com/cb?api_key=[REDACTED]#access_token=[REDACTED]&id_token=[REDACTED]",
            ),
            ("password=abc#123", "password=[REDACTED]"),
            ("https://example.com/cb?api_key=val#frag", "https://example.com/cb?api_key=[REDACTED]#frag"),
            (
                "https://example.com/cb?token=Bearer mysecrettok#access_token=val2",
                "https://example.com/cb?token=Bearer [REDACTED]#access_token=[REDACTED]",
            ),
            (
                'https://example.com/cb?api_key="mysecret"#frag',
                'https://example.com/cb?api_key="[REDACTED]"#frag',
            ),
        )
        for raw, expected in cases:
            self.assertEqual(telemetry.redact_telemetry_text(raw), expected)

        with tempfile.TemporaryDirectory() as tmp:
            hook_art = Path(tmp) / "hook_rec"
            hook_art.mkdir()
            stop_pay = json.dumps(
                {
                    "hook_event_name": "Stop",
                    "conversationId": "test-rec",
                    "artifactDirectoryPath": str(hook_art),
                    "last_assistant_message": f"BLOCKING: {frag_url}",
                }
            )
            t0 = time.perf_counter()
            res = subprocess.run(
                [sys.executable, "-B", "-S", str(AG_TEL), "--harness", "antigravity"],
                input=stop_pay,
                capture_output=True,
                text=True,
                env=_clean_env(),
                timeout=10,
            )
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 2.0)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stderr.strip(), "")
            tel_file = hook_art / "agentic_telemetry.md"
            self.assertTrue(tel_file.is_file())
            md_txt = tel_file.read_text(encoding="utf-8")
            self.assertIn("BLOCKING", md_txt)
            self.assertNotIn("abc", md_txt)
            self.assertEqual(validate_core.verify_telemetry_chain(md_txt, "stop_rec.md"), [])


if __name__ == "__main__":
    unittest.main()
