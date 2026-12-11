from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from nexus_mcp.config import NexusConfig, load_dotenv
from nexus_mcp.server import create_http_app
from nexus_mcp.slices.filesystem.service import fs_edit, fs_find, fs_read, fs_read_chunk, fs_write
from nexus_mcp.slices.sessions.manager import SessionManager
from nexus_mcp.slices.shell.compress import compress_shell_output
from nexus_mcp.slices.shell.service import shell_exec, shell_job
from nexus_mcp.slices.skills.service import discover_skills, load_skill


class TestNexusMCP(unittest.IsolatedAsyncioTestCase):
    async def test_shell_exec(self) -> None:
        res = await shell_exec("echo hello-nexus")
        self.assertEqual(res["exit_code"], 0)
        self.assertIn("hello-nexus", res["stdout"])
        self.assertNotIn("timed_out", res)

    async def test_shell_background_poll_and_stdin(self) -> None:
        import asyncio
        # 1. Non-PTY background job with incremental poll + stdin
        bg = await shell_exec(
            "python3 -u -c \"import sys; print('READY', flush=True); line=sys.stdin.readline().strip(); print('GOT:'+line, flush=True)\"",
            background=True,
            session_id="sess_test",
        )
        self.assertTrue(bg["running"])
        jid = bg["job_id"]
        await asyncio.sleep(0.15)
        p1 = await shell_job("sess_test", "poll", job_id=jid)
        self.assertIn("READY", p1.get("stdout", ""))
        sent = await shell_job("sess_test", "send", job_id=jid, input_text="ping\n", offset=p1["next_offset"])
        self.assertIn("GOT:ping", sent.get("stdout", ""))
        self.assertFalse(sent["running"])
        self.assertEqual(sent["exit_code"], 0)

        # 2. PTY interactive job + kill
        pty_job = await shell_exec(
            "python3 -u -c \"import sys; print('TTY?', sys.stdin.isatty(), flush=True); input()\"",
            background=True,
            use_pty=True,
            session_id="sess_test",
        )
        self.assertTrue(pty_job["running"])
        await asyncio.sleep(0.15)
        p2 = await shell_job("sess_test", "poll", job_id=pty_job["job_id"])
        self.assertIn("TTY? True", p2.get("stdout", ""))
        killed = await shell_job("sess_test", "kill", job_id=pty_job["job_id"])
        self.assertTrue(killed["killed"])

    def test_rtk_compression(self) -> None:
        noisy = (
            "\x1b[32m◐  Working...\x1b[0m\r\x1b[32m✓ Done\x1b[0m\n"
            + ("same log line\n" * 20)
            + "npm notice New major version available\n"
        ).encode("utf-8")
        out, trunc, stats = compress_shell_output(noisy, exit_code=0)
        self.assertFalse(trunc)
        self.assertIn("✓ Done", out)
        self.assertIn("same log line  (x20)", out)
        self.assertNotIn("npm notice", out)
        self.assertGreater(stats["saved_pct"], 50.0)

    def test_filesystem_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fpath = Path(tmp) / "sub" / "demo.txt"
            w = fs_write(str(fpath), "line1\nline2\nline3\n")
            self.assertGreater(w["bytes_written"], 0)

            r = fs_read(str(fpath), start_line=2, end_line=3)
            self.assertEqual(r["total_lines"], 3)
            self.assertIn("2: line2", r["content"])

            e = fs_edit(str(fpath), "line2", "line2-edited")
            self.assertEqual(e["replacements"], 1)

            f = fs_find(tmp, pattern="*.txt", content_query="line2-edited")
            self.assertEqual(len(f["matches"]), 1)

            # Image read returns TextContent + ImageContent
            img = Path(tmp) / "pixel.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            img_res = fs_read(str(img))
            self.assertIsInstance(img_res, list)
            self.assertEqual(img_res[1].type, "image")
            self.assertEqual(img_res[1].mime_type, "image/png")

            # Chunked pull + SHA-256 reconstruction
            import base64, hashlib
            big = Path(tmp) / "big.bin"
            payload = os.urandom(1024 * 10)  # 10 KB split into 4 KB chunks
            big.write_bytes(payload)
            reconstructed = bytearray()
            offset = 0
            expected_hash = ""
            while True:
                c = fs_read_chunk(str(big), offset=offset, chunk_size=4096)
                expected_hash = c["sha256"]
                reconstructed.extend(base64.b64decode(c["base64"]))
                if not c["has_more"]:
                    break
                offset = c["next_offset"]
            self.assertEqual(bytes(reconstructed), payload)
            self.assertEqual(hashlib.sha256(reconstructed).hexdigest(), expected_hash)

    def test_skills_and_behavior_discovery(self) -> None:
        root = Path(__file__).resolve().parent.parent
        res = discover_skills(workspace_root=root)
        names = [i["name"] for i in res["items"]]
        self.assertIn("cloudflare-tunnel-ops", names)

        loaded = load_skill("cloudflare-tunnel-ops", workspace_root=root)
        self.assertIn("Stateless HTTP", loaded["content"])

    def test_session_isolation_and_strict_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dir_a = Path(tmp) / "chat_a"
            dir_b = Path(tmp) / "chat_b"
            dir_a.mkdir()
            dir_b.mkdir()
            mgr = SessionManager(state_file=Path(tmp) / "sessions.json")

            s_a = mgr.open_session(str(dir_a), label="chat-a", strict_root=True)
            s_b = mgr.open_session(str(dir_b), label="chat-b", strict_root=False)
            self.assertNotEqual(s_a["session_id"], s_b["session_id"])

            sess_a = mgr.get_session(s_a["session_id"])
            sess_b = mgr.get_session(s_b["session_id"])
            assert sess_a and sess_b

            # Relative paths resolve to each chat's own directory
            self.assertEqual(mgr.resolve_path(sess_a, "app.py"), (dir_a / "app.py").resolve())
            self.assertEqual(mgr.resolve_path(sess_b, "app.py"), (dir_b / "app.py").resolve())

            # strict_root prevents escaping dir_a
            with self.assertRaises(PermissionError):
                mgr.resolve_path(sess_a, "../chat_b/secret.txt")

            listed = mgr.list_sessions()
            self.assertEqual(listed["count"], 2)
            closed = mgr.close_session(s_a["session_id"])
            self.assertTrue(closed["closed"])
            self.assertIsNone(mgr.get_session(s_a["session_id"]))

    def test_dotenv_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text('NEXUS_TEST_TOKEN="from-dotenv"\n# comment\n', encoding="utf-8")
            os.environ.pop("NEXUS_TEST_TOKEN", None)
            load_dotenv(env_file)
            self.assertEqual(os.environ.get("NEXUS_TEST_TOKEN"), "from-dotenv")
            os.environ.pop("NEXUS_TEST_TOKEN", None)

    def test_http_health_and_auth(self) -> None:
        cfg = NexusConfig(auth_token="secret-123", stateless_http=True)
        with tempfile.TemporaryDirectory() as tmp:
            mgr = SessionManager(state_file=Path(tmp) / "sessions.json")
            app = create_http_app(cfg, session_mgr=mgr)
            with TestClient(app) as client:
                health = client.get("/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json()["status"], "ok")

                unauth = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
                self.assertEqual(unauth.status_code, 401)

                wrong = client.post("/mcp?token=wrong", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
                self.assertEqual(wrong.status_code, 401)

                authed = client.post(
                    "/mcp?token=secret-123",
                    headers={"Accept": "application/json, text/event-stream"},
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "clientInfo": {"name": "test", "version": "1.0"},
                        },
                    },
                )
                self.assertEqual(authed.status_code, 200)

                root = str(Path(__file__).resolve().parent.parent)
                opened = client.post(
                    "/mcp?token=secret-123",
                    headers={"Accept": "application/json, text/event-stream"},
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "session_open",
                            "arguments": {"directory": root, "label": "test"},
                        },
                    },
                )
                self.assertEqual(opened.status_code, 200)
                self.assertIn("available_skills", opened.text)
                self.assertIn("cloudflare-tunnel-ops", opened.text)

    async def test_presign_asset_over_mcp_http(self) -> None:
        import json

        cfg = NexusConfig(auth_token="secret-123", stateless_http=True)
        with tempfile.TemporaryDirectory() as tmp:
            asset = Path(tmp) / "shot.png"
            payload = b"\x89PNG\r\n\x1a\nfake-png-bytes"
            asset.write_bytes(payload)

            mgr = SessionManager(state_file=Path(tmp) / "sessions.json")
            app = create_http_app(cfg, session_mgr=mgr)
            with TestClient(app) as client:
                opened = client.post(
                    "/mcp?token=secret-123",
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "X-Forwarded-Proto": "https",
                        "X-Forwarded-Host": "nexus.example.com",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "session_open", "arguments": {"directory": tmp}},
                    },
                )
                self.assertEqual(opened.status_code, 200)
                sid = json.loads(
                    [ln[6:] for ln in opened.text.splitlines() if ln.startswith("data: ")][0]
                )["result"]["structuredContent"]["session_id"]

                presigned = client.post(
                    "/mcp?token=secret-123",
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "X-Forwarded-Proto": "https",
                        "X-Forwarded-Host": "nexus.example.com",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "presign_asset",
                            "arguments": {"session_id": sid, "path": "shot.png", "one_shot": True},
                        },
                    },
                )
                self.assertEqual(presigned.status_code, 200)
                info = json.loads(
                    [ln[6:] for ln in presigned.text.splitlines() if ln.startswith("data: ")][0]
                )["result"]["structuredContent"]
                self.assertTrue(info["url"].startswith("https://nexus.example.com/assets/"))
                self.assertEqual(info["size_bytes"], len(payload))

                # Unauthenticated GET to /assets/<token>/<filename> succeeds once, then 404s
                dl1 = client.get(info["path_suffix"])
                self.assertEqual(dl1.status_code, 200)
                self.assertEqual(dl1.content, payload)

                dl2 = client.get(info["path_suffix"])
                self.assertEqual(dl2.status_code, 404)


if __name__ == "__main__":
    unittest.main()
