from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.pao_hackathon import AdapterError, HackathonAdapter
from tools.pao_hackathon import main as adapter_main


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def completed(argv, status=0, payload=None, stderr=""):
    return subprocess.CompletedProcess(
        argv,
        status,
        stdout=json.dumps(payload or {}, ensure_ascii=False),
        stderr=stderr,
    )


class FakeCLI:
    def __init__(self):
        self.calls = []
        self.run_exit = 0
        self.run_payload = {
            "run_id": "pao-testrun",
            "status": "completed",
            "tasks": [{"attempts": [{"status": "completed"}]}],
        }
        self.status_payload = self.run_payload
        self.raw_status_stdout = None
        self.export_payload = {"schema_version": 1, "run": {"run_id": "pao-testrun"}}

    def __call__(self, argv, cwd, timeout=None):
        self.calls.append((list(argv), str(cwd)))
        if argv[0] != "fake-parallel-agents":
            if argv[0] != sys.executable:
                raise AssertionError(f"Unexpected executable: {argv[0]}")
            return subprocess.run(
                argv,
                cwd=cwd,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        command = argv[1] if len(argv) > 1 else "--help"
        if command == "run":
            return completed(argv, self.run_exit, self.run_payload)
        if command == "status":
            if self.raw_status_stdout is not None:
                return subprocess.CompletedProcess(argv, 0, self.raw_status_stdout, "")
            return completed(argv, payload=self.status_payload)
        if command == "export":
            return completed(argv, payload=self.export_payload)
        if command == "--help":
            return completed(
                argv, payload={"commands": "run list status stop resolve retry export"}
            )
        raise AssertionError(f"Unexpected argv: {argv}")


class AdapterTestCase(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(
            os.environ, {"PARALLEL_AGENTS": "fake-parallel-agents"}
        )
        self.env.start()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        (self.root / "hackathon").mkdir()
        (self.root / "backend").mkdir()
        (self.root / "agent").mkdir()
        (self.root / "rag").mkdir()
        (self.root / "frontend").mkdir()
        (self.root / "tests").mkdir()
        (self.root / "data").mkdir()
        (self.root / "stubs").mkdir()
        (self.root / "requirements.txt").write_text("baseline\n", encoding="utf-8")
        (self.root / "contracts.txt").write_text("filled\n", encoding="utf-8")
        (self.root / "data" / "vehicles.json").write_text("[]\n", encoding="utf-8")
        (self.root / "data" / "manual.pdf").write_bytes(b"pdf-one")
        (self.root / "stubs" / "stub.py").write_text(
            "print('stub')\n", encoding="utf-8"
        )
        self.fake = FakeCLI()
        self.write_profile()

    def tearDown(self):
        self.env.stop()
        if not self.root.exists():
            return
        for path in self.root.rglob("*"):
            if path.is_dir() and not path.is_symlink():
                path.chmod(0o700)
            elif not path.is_symlink():
                path.chmod(0o600)
        self.root.chmod(0o700)
        self.temp.cleanup()

    def task(self, phase):
        return {
            "id": "backend-agent",
            "prompt": f"Read roles/backend.md and execute {phase}",
            "allowed_paths": ["backend", "agent"],
        }

    def profile(self):
        task = self.task("g1")
        return {
            "version": 1,
            "parallel_agents": "fake-parallel-agents",
            "max_parallel": 2,
            "protected_files": {
                "requirements.txt": sha256(self.root / "requirements.txt")
            },
            "phases": {
                "g0": {
                    "tasks": [],
                    "required_paths": ["data/vehicles.json", "stubs"],
                    "pdf_count": 1,
                    "no_markers_files": ["contracts.txt"],
                    "manual_checks": [
                        {"id": "G0-OPENAPI", "description": "Verify real OpenAPI"}
                    ],
                },
                "g1": {
                    "tasks": [task],
                    "required_paths": ["backend", "agent"],
                    "test_command": [sys.executable, "-c", "pass"],
                    "manual_checks": [
                        {"id": "G1-E2E", "description": "Verify skeleton"}
                    ],
                },
                "g2": {
                    "tasks": [self.task("g2")],
                    "required_paths": ["backend", "rag"],
                    "test_command": [sys.executable, "-c", "pass"],
                    "manual_checks": [
                        {"id": "RAG-06", "description": "Verify golden set"}
                    ],
                },
                "g3": {
                    "tasks": [self.task("g3")],
                    "required_paths": ["backend", "tests"],
                    "test_command": [sys.executable, "-c", "pass"],
                    "manual_checks": [
                        {"id": "T-02", "description": "Verify no instruction"}
                    ],
                },
                "g4": {
                    "tasks": [],
                    "required_paths": ["requirements.txt"],
                    "test_command": [sys.executable, "-c", "pass"],
                    "manual_checks": [{"id": "REL-06", "description": "Verify video"}],
                },
            },
        }

    def write_profile(self):
        path = self.root / "hackathon" / "pao_profile.json"
        path.write_text(
            json.dumps(self.profile(), ensure_ascii=False), encoding="utf-8"
        )

    def adapter(self):
        return HackathonAdapter(self.root, runner=self.fake)

    def accept_g0(self):
        result = self.adapter().verify("g0")
        self.assertTrue(result["automatic"], result)
        self.adapter().approve(
            "g0", "G0-OPENAPI", "expert", "openapi reviewed", "baseline"
        )
        result = self.adapter().verify("g0")
        self.assertEqual("accepted", result["gate"])
        return result

    def complete_g1(self, detach=False):
        self.accept_g0()
        result = self.adapter().run("g1", detach=detach)
        self.adapter().approve("g1", "G1-E2E", "expert", "e2e reviewed", "run-1")
        return result

    def test_profile_and_manifest_contract(self):
        adapter = self.adapter()
        self.assertEqual(
            ["g0", "g1", "g2", "g3", "g4"], list(adapter.profile["phases"])
        )
        manifest = adapter.build_manifest("g1")
        self.assertEqual(str(self.root.resolve()), manifest["project"])
        self.assertEqual(2, manifest["max_parallel"])
        self.assertEqual(["backend-agent"], [task["id"] for task in manifest["tasks"]])
        self.assertEqual({"version", "project", "max_parallel", "tasks"}, set(manifest))
        self.assertNotIn("secret", manifest["tasks"][0]["prompt"].lower())
        noted = adapter.build_manifest("g1", notes="T-02: reproduce and fix")
        self.assertIn("T-02: reproduce and fix", noted["tasks"][0]["prompt"])

        data = self.profile()
        data["unexpected"] = True
        (self.root / "hackathon" / "pao_profile.json").write_text(
            json.dumps(data), encoding="utf-8"
        )
        with self.assertRaises(AdapterError) as error:
            self.adapter()
        self.assertIn("unexpected", str(error.exception))

    def test_protected_hash_change_blocks(self):
        self.accept_g0()
        (self.root / "requirements.txt").write_text("tampered\n", encoding="utf-8")
        result = self.adapter().verify("g0")
        self.assertFalse(result["automatic"])
        self.assertIn("protected:requirements.txt", result["failed_checks"])

    def test_g0_inputs_and_markers(self):
        result = self.adapter().verify("g0")
        self.assertTrue(result["automatic"])
        self.assertTrue((self.root / ".pao" / "input_baseline.json").is_file())

        (self.root / "contracts.txt").write_text("УТОЧНИТЬ 26.11", encoding="utf-8")
        self.assertFalse(self.adapter().verify("g0")["automatic"])
        (self.root / "contracts.txt").write_text("filled", encoding="utf-8")
        (self.root / "data" / "manual.pdf").unlink()
        result = self.adapter().verify("g0")
        self.assertFalse(result["automatic"])
        self.assertIn("inputs:pdf_count", result["failed_checks"])

    def test_previous_gate_failure_prevents_spawn_and_manifest(self):
        with self.assertRaises(AdapterError) as error:
            self.adapter().run("g1", detach=True)
        self.assertEqual("previous_gate_pending", error.exception.code)
        self.assertEqual([], self.fake.calls)
        self.assertFalse((self.root / ".pao" / "manifests").exists())

    def test_run_detached_manifest_backup_and_next_commands(self):
        self.fake.run_payload = {
            "run_id": "pao-detached",
            "status": "running",
            "tasks": [{"attempts": [{"status": "running"}]}],
        }
        self.fake.status_payload = self.fake.run_payload
        self.accept_g0()
        result = self.adapter().run("g1", detach=True)
        run_call = next(call for call in self.fake.calls if call[0][1] == "run")
        self.assertIn("--detach", run_call[0])
        self.assertIn("--json", run_call[0])
        self.assertEqual(str(self.root), run_call[1])
        manifest_path = Path(result["manifest_path"])
        self.assertTrue(manifest_path.is_file())
        self.assertTrue(Path(result["backup_path"]).is_dir())
        self.assertIn("status pao-detached", result["next_commands"]["status"])
        self.assertIn("export pao-detached", result["next_commands"]["export"])
        self.assertIn("verify g1", result["next_commands"]["verify"])
        self.assertEqual(0o600, manifest_path.stat().st_mode & 0o777)

    def test_verify_test_command_failure(self):
        self.accept_g0()
        data = self.profile()
        data["phases"]["g1"]["test_command"] = [
            sys.executable,
            "-c",
            "import sys; sys.exit(7)",
        ]
        (self.root / "hackathon" / "pao_profile.json").write_text(
            json.dumps(data), encoding="utf-8"
        )
        self.adapter().approve(
            "g0", "G0-OPENAPI", "expert", "updated profile", "v2", supersede=True
        )
        self.adapter().run("g1")
        result = self.adapter().verify("g1")
        self.assertFalse(result["automatic"])
        self.assertIn("test_command", result["failed_checks"])

    def test_statuses_and_manual_approval_control_gate(self):
        for status in ("running", "failed", "unknown"):
            with self.subTest(status=status):
                self.tearDown()
                self.setUp()
                self.fake.run_payload = {
                    "run_id": f"pao-{status}",
                    "status": status,
                    "tasks": [{"attempts": [{"status": status}]}],
                }
                self.fake.status_payload = self.fake.run_payload
                self.accept_g0()
                self.adapter().run("g1")
                result = self.adapter().verify("g1")
                self.assertEqual("pending", result["gate"])
                self.assertEqual(status, result["run"])
                with self.assertRaises(AdapterError):
                    self.adapter().approve("g1", "G1-E2E", "expert", "evidence", "v1")
                with self.assertRaises(AdapterError):
                    self.adapter().run("g2")

    def test_approve_requires_evidence_and_all_manual_checks(self):
        self.accept_g0()
        self.adapter().run("g1")
        result = self.adapter().verify("g1")
        self.assertEqual("pending", result["gate"])
        self.assertEqual([0, 1], result["manual"])
        with self.assertRaises(AdapterError):
            self.adapter().approve("g1", "UNKNOWN", "expert", "evidence", "v1")
        with self.assertRaises(AdapterError):
            self.adapter().approve("g1", "G1-E2E", "", "evidence", "v1")
        self.adapter().approve("g1", "G1-E2E", "expert", "video-1", "v1")
        result = self.adapter().verify("g1")
        self.assertEqual("accepted", result["gate"])
        self.assertEqual([1, 1], result["manual"])

    def test_repeat_run_and_acknowledgement(self):
        self.accept_g0()
        self.adapter().run("g1")
        run_calls = [call for call in self.fake.calls if call[0][1] == "run"]
        with self.assertRaises(AdapterError) as error:
            self.adapter().run("g1")
        self.assertEqual("phase_already_run", error.exception.code)
        self.assertEqual(
            run_calls, [call for call in self.fake.calls if call[0][1] == "run"]
        )

        self.fake.run_payload = {
            "run_id": "pao-failed",
            "status": "failed",
            "tasks": [{"attempts": [{"status": "failed"}]}],
        }
        self.fake.status_payload = self.fake.run_payload
        with self.assertRaises(AdapterError):
            self.adapter().run("g1", acknowledge_dirty=True)
        self.fake.run_payload = {**self.fake.run_payload, "run_id": "pao-retry"}
        self.fake.status_payload = self.fake.run_payload
        result = self.adapter().run("g1", acknowledge_dirty=True, force_new_run=True)
        self.assertNotEqual("pao-failed", result["run_id"])

    def test_baseline_mutation_and_manual_restore(self):
        self.accept_g0()
        result = self.adapter().run("g1")
        backup = Path(result["backup_path"])
        original = self.root / "data" / "manual.pdf"
        backup_pdf = backup / "data" / "manual.pdf"
        self.assertTrue(backup_pdf.is_file())
        self.assertEqual(0o400, backup_pdf.stat().st_mode & 0o777)

        original.write_bytes(b"tampered")
        self.assertFalse(self.adapter().verify("g1")["automatic"])
        (self.root / "stubs" / "new.py").write_text("new", encoding="utf-8")
        self.assertFalse(self.adapter().verify("g1")["automatic"])

        shutil.copyfile(backup_pdf, original)
        (self.root / "stubs" / "new.py").unlink()
        self.assertEqual(b"pdf-one", original.read_bytes())

    def test_verify_only_phases_do_not_spawn(self):
        for phase in ("g0", "g4"):
            with self.subTest(phase=phase):
                with self.assertRaises(AdapterError) as error:
                    self.adapter().run(phase)
                self.assertEqual("verify_only_phase", error.exception.code)
                with self.assertRaises(AdapterError):
                    self.adapter().build_manifest(phase)
        self.assertEqual([], self.fake.calls)

    def test_cwd_independent_errors_and_status_export(self):
        other = Path(self.temp.name) / "other"
        other.mkdir()
        previous = Path.cwd()
        try:
            os.chdir(other)
            self.accept_g0()
            result = self.adapter().run("g1")
        finally:
            os.chdir(previous)
        self.assertEqual(str(self.root.resolve()), result["project"])
        self.adapter().status("g1")
        self.adapter().export("g1")
        status_call = next(call for call in self.fake.calls if call[0][1] == "status")
        self.assertEqual("pao-testrun", status_call[0][2])
        export_call = next(call for call in self.fake.calls if call[0][1] == "export")
        self.assertEqual("pao-testrun", export_call[0][2])

    def test_failed_run_exit4_is_recorded(self):
        self.accept_g0()
        self.fake.run_exit = 4
        self.fake.run_payload = {
            "run_id": "pao-failed-exit4",
            "status": "failed",
            "tasks": [{"attempts": [{"status": "failed"}]}],
        }
        self.fake.status_payload = self.fake.run_payload
        result = self.adapter().run("g1")
        self.assertEqual("pao-failed-exit4", result["run_id"])
        self.assertEqual("failed", self.adapter().verify("g1")["run"])
        with self.assertRaises(AdapterError) as error:
            self.adapter().run("g1")
        self.assertEqual("rerun_acknowledgement_required", error.exception.code)

    def test_partial_and_historical_attempts(self):
        self.accept_g0()
        self.fake.run_exit = 4
        self.fake.run_payload = {
            "run_id": "pao-partial",
            "status": "partial",
            "tasks": [{"attempts": [{"status": "failed"}]}],
        }
        self.fake.status_payload = self.fake.run_payload
        self.adapter().run("g1")
        self.assertEqual("partial", self.adapter().verify("g1")["run"])

        self.fake.status_payload = {
            "run_id": "pao-partial",
            "status": "completed",
            "tasks": [
                {
                    "task_id": "backend-agent",
                    "attempts": [{"status": "completed"}, {"status": "failed"}],
                }
            ],
        }
        self.assertEqual("completed", self.adapter().verify("g1")["run"])
        self.fake.status_payload["tasks"] = []
        self.assertEqual("unknown", self.adapter().verify("g1")["run"])

    def test_g4_requires_accepted_g3(self):
        self.accept_g0()
        result = self.adapter().verify("g4")
        self.assertFalse(result["automatic"])
        self.assertIn("previous_gate:g3", result["failed_checks"])
        self.assertEqual("pending", result["gate"])
        with self.assertRaises(AdapterError):
            self.adapter().approve("g4", "REL-06", "expert", "evidence", "v1")

    def test_g0_rechecks_existing_baseline(self):
        self.accept_g0()
        (self.root / "data" / "vehicles.json").write_text("[{}]", encoding="utf-8")
        result = self.adapter().verify("g0")
        self.assertFalse(result["automatic"])
        self.assertIn("input_baseline", result["failed_checks"])
        with self.assertRaises(AdapterError) as error:
            self.adapter().run("g1")
        self.assertEqual("previous_gate_pending", error.exception.code)

    def test_backup_rejects_symlink_without_touching_target(self):
        target = Path(self.temp.name) / "outside.txt"
        target.write_text("outside", encoding="utf-8")
        target.chmod(0o640)
        (self.root / "linked.txt").symlink_to(target)
        self.accept_g0()
        with self.assertRaises(AdapterError) as error:
            self.adapter().run("g1")
        self.assertEqual("backup_symlink", error.exception.code)
        self.assertEqual(0o640, target.stat().st_mode & 0o777)
        self.assertEqual([], [call for call in self.fake.calls if call[0][1] == "run"])

    def test_approvals_are_state_bound_and_completed_pending_can_rerun(self):
        self.accept_g0()
        self.adapter().run("g1")
        self.adapter().approve("g1", "G1-E2E", "expert", "initial", "v1")
        self.assertEqual("accepted", self.adapter().verify("g1")["gate"])

        (self.root / "backend" / "change.py").write_text(
            "change = 1\n", encoding="utf-8"
        )
        self.assertEqual("pending", self.adapter().verify("g1")["gate"])
        self.fake.run_payload = {
            "run_id": "pao-fix",
            "status": "completed",
            "tasks": [
                {"task_id": "backend-agent", "attempts": [{"status": "completed"}]}
            ],
        }
        self.fake.status_payload = self.fake.run_payload
        result = self.adapter().run("g1", force_new_run=True, acknowledge_dirty=True)
        self.assertEqual("pao-fix", result["run_id"])
        self.assertEqual([0, 1], self.adapter().verify("g1")["manual"])
        self.adapter().approve("g1", "G1-E2E", "expert", "new-state", "v2")
        with self.assertRaises(AdapterError):
            self.adapter().approve("g1", "G1-E2E", "expert", "duplicate", "v2")
        self.adapter().approve(
            "g1", "G1-E2E", "expert", "corrected", "v2", supersede=True
        )
        self.assertEqual("accepted", self.adapter().verify("g1")["gate"])

    def test_batch_approvals(self):
        data = self.profile()
        data["phases"]["g1"]["manual_checks"].append(
            {"id": "UI-01", "description": "UI"}
        )
        (self.root / "hackathon" / "pao_profile.json").write_text(
            json.dumps(data), encoding="utf-8"
        )
        self.accept_g0()
        self.adapter().run("g1")
        result = self.adapter().approve_batch(
            "g1",
            [
                {"id": "G1-E2E", "evidence": "e2e-log", "version": "v1"},
                {"id": "UI-01", "evidence": "mobile-video", "version": "v1"},
            ],
            "expert",
        )
        self.assertEqual(2, result["approved"])
        self.assertEqual("accepted", self.adapter().verify("g1")["gate"])

    def test_rebaseline_resets_g0_approvals(self):
        self.accept_g0()
        (self.root / "data" / "vehicles.json").write_text("[{}]", encoding="utf-8")
        self.assertFalse(self.adapter().verify("g0")["automatic"])
        result = self.adapter().rebaseline_g0("expert", "corrected source file", "v2")
        self.assertTrue(result["approvals_reset"])
        result = self.adapter().verify("g0")
        self.assertTrue(result["automatic"])
        self.assertEqual([0, 1], result["manual"])
        self.adapter().approve("g0", "G0-OPENAPI", "expert", "new source", "v2")
        self.assertEqual("accepted", self.adapter().verify("g0")["gate"])

    def test_main_malformed_profile_has_no_traceback(self):
        import io
        from contextlib import redirect_stderr

        (self.root / "hackathon" / "pao_profile.json").write_text(
            "[]", encoding="utf-8"
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = adapter_main(["--project-root", str(self.root), "manifest", "g1"])
        self.assertEqual(2, code)
        self.assertIn("invalid_profile", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_main_malformed_cli_json_has_no_traceback(self):
        import io
        from contextlib import redirect_stderr

        self.fake.raw_status_stdout = "not-json"
        stderr = io.StringIO()
        with (
            mock.patch(
                "tools.pao_hackathon.HackathonAdapter", return_value=self.adapter()
            ),
            redirect_stderr(stderr),
        ):
            code = adapter_main(
                ["--project-root", str(self.root), "status", "pao-invalid"]
            )
        self.assertEqual(2, code)
        self.assertIn("JSONDecodeError", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_error_shape_is_actionable(self):
        try:
            self.adapter().run("g1")
        except AdapterError as error:
            rendered = str(error)
            self.assertIn("phase=g1", rendered)
            self.assertIn("check=previous_gate:g0", rendered)
            self.assertIn("expected=accepted", rendered)
            self.assertIn("hint=", rendered)
            self.assertNotIn("Traceback", rendered)
        else:
            self.fail("AdapterError was not raised")


if __name__ == "__main__":
    unittest.main()
