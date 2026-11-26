#!/usr/bin/env python3
"""Hackathon adapter for the existing ParallelOS CLI.

Uses only the Python standard library and never starts Kimi itself.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

PHASES = ("g0", "g1", "g2", "g3", "g4")
ACTIVE = {"pending", "spawning", "running", "stopping", "unknown"}
FAILED = {"failed", "stopped", "setup_failed", "partial"}
PLACEHOLDER = "УТОЧНИТЬ 26.11"


class AdapterError(RuntimeError):
    def __init__(self, code, phase, check, expected, actual, hint, path=None):
        self.code = code
        self.phase = phase
        self.check = check
        self.expected = expected
        self.actual = actual
        self.hint = hint
        self.path = path
        super().__init__(self._render())

    def _render(self):
        text = (
            f"{self.code}: phase={self.phase} check={self.check} "
            f"expected={self.expected} actual={self.actual}"
        )
        if self.path:
            text += f" path={self.path}"
        return f"{text} hint={self.hint}"


class HackathonAdapter:
    def __init__(self, project_root, runner=None):
        self.root = Path(project_root).expanduser().resolve()
        self.profile_path = self.root / "hackathon" / "pao_profile.json"
        self.runner = runner or self._subprocess_runner
        self.profile = self._load_profile()
        self.state_path = self.root / ".pao" / "state.json"
        self.baseline_path = self.root / ".pao" / "input_baseline.json"

    @staticmethod
    def _subprocess_runner(argv, cwd, timeout=None):
        return subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, check=False, timeout=timeout
        )

    def _load_profile(self):
        try:
            data = json.loads(self.profile_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise AdapterError(
                "profile_not_found",
                "profile",
                "profile_path",
                "existing file",
                str(self.profile_path),
                "Create hackathon/pao_profile.json",
                self.profile_path,
            ) from exc
        except json.JSONDecodeError as exc:
            raise AdapterError(
                "invalid_profile",
                "profile",
                "json",
                "valid JSON",
                exc.msg,
                "Fix the profile JSON",
                self.profile_path,
            ) from exc
        if not isinstance(data, dict):
            raise AdapterError(
                "invalid_profile",
                "profile",
                "json_type",
                "object",
                type(data).__name__,
                "Use a JSON object at the profile top level",
                self.profile_path,
            )
        allowed = {
            "version",
            "parallel_agents",
            "max_parallel",
            "protected_files",
            "phases",
        }
        unknown = set(data) - allowed
        if unknown:
            raise AdapterError(
                "invalid_profile",
                "profile",
                "fields",
                f"only {sorted(allowed)}",
                f"unexpected={sorted(unknown)}",
                "Remove unknown profile fields",
                self.profile_path,
            )
        if data.get("version") != 1 or not isinstance(data.get("max_parallel"), int):
            raise AdapterError(
                "invalid_profile",
                "profile",
                "version/max_parallel",
                "version=1 and integer",
                f"{data.get('version')}/{data.get('max_parallel')}",
                "Correct the profile",
                self.profile_path,
            )
        if not 1 <= data["max_parallel"] <= 16:
            raise AdapterError(
                "invalid_profile",
                "profile",
                "max_parallel",
                "1..16",
                data["max_parallel"],
                "Set a safe concurrency limit",
                self.profile_path,
            )
        if tuple(data.get("phases", {})) != PHASES:
            raise AdapterError(
                "invalid_profile",
                "profile",
                "phases",
                list(PHASES),
                list(data.get("phases", {})),
                "Define each phase exactly once in order",
                self.profile_path,
            )
        if (
            not isinstance(data.get("parallel_agents"), str)
            or not data["parallel_agents"].strip()
        ):
            raise AdapterError(
                "invalid_profile",
                "profile",
                "parallel_agents",
                "non-empty path",
                data.get("parallel_agents"),
                "Set PARALLEL_AGENTS or profile parallel_agents",
                self.profile_path,
            )
        if not isinstance(data.get("protected_files"), dict):
            raise AdapterError(
                "invalid_profile",
                "profile",
                "protected_files",
                "object",
                type(data.get("protected_files")).__name__,
                "Provide path-to-SHA256 mapping",
                self.profile_path,
            )
        self._safe_relative(list(data["protected_files"]), "profile")
        for phase in PHASES:
            self._validate_phase(phase, data["phases"][phase])
        return data

    def _validate_phase(self, phase, spec):
        allowed = {
            "tasks",
            "required_paths",
            "test_command",
            "manual_checks",
            "pdf_count",
            "no_markers_files",
        }
        if not isinstance(spec, dict) or set(spec) - allowed:
            unknown = set(spec) - allowed if isinstance(spec, dict) else "not an object"
            raise AdapterError(
                "invalid_profile",
                phase,
                "fields",
                f"only {sorted(allowed)}",
                unknown,
                "Remove unknown phase fields",
                self.profile_path,
            )
        for key in ("tasks", "required_paths", "manual_checks"):
            if key not in spec or not isinstance(spec[key], list):
                raise AdapterError(
                    "invalid_profile",
                    phase,
                    key,
                    "list",
                    type(spec.get(key)).__name__,
                    "Correct the phase schema",
                    self.profile_path,
                )
        for task in spec["tasks"]:
            if set(task) != {"id", "prompt", "allowed_paths"}:
                raise AdapterError(
                    "invalid_profile",
                    phase,
                    "task_fields",
                    "id/prompt/allowed_paths",
                    set(task),
                    "Use only ParallelOS task fields",
                    self.profile_path,
                )
            if not task["allowed_paths"] or not task["prompt"].strip():
                raise AdapterError(
                    "invalid_profile",
                    phase,
                    "task",
                    "non-empty prompt and paths",
                    task["id"],
                    "Correct the task",
                    self.profile_path,
                )
            self._safe_relative(task["allowed_paths"], phase)
        if phase in {"g0", "g4"} and spec["tasks"]:
            raise AdapterError(
                "invalid_profile",
                phase,
                "tasks",
                "verify-only",
                "autonomous tasks",
                "Remove tasks from this phase",
                self.profile_path,
            )
        self._safe_relative(spec["required_paths"], phase)
        self._safe_relative(spec.get("no_markers_files", []), phase)
        for check in spec["manual_checks"]:
            if (
                set(check) != {"id", "description"}
                or not check["id"]
                or not check["description"]
            ):
                raise AdapterError(
                    "invalid_profile",
                    phase,
                    "manual_checks",
                    "id and description",
                    check,
                    "Correct the manual check",
                    self.profile_path,
                )

    def _safe_relative(self, values, phase):
        for value in values:
            path = Path(value)
            if path.is_absolute() or path == Path(".") or ".." in path.parts:
                raise AdapterError(
                    "invalid_profile",
                    phase,
                    "path",
                    "safe relative path",
                    value,
                    "Remove absolute/parent paths",
                    self.profile_path,
                )

    @property
    def cli(self):
        return os.environ.get("PARALLEL_AGENTS") or self.profile["parallel_agents"]

    def _execute(self, argv, timeout=60, allowed=(0,)):
        try:
            result = self.runner(argv, self.root, timeout=timeout)
        except FileNotFoundError as exc:
            raise AdapterError(
                "cli_not_found",
                "cli",
                "executable",
                "existing ParallelOS CLI",
                argv[0],
                "Set PARALLEL_AGENTS to the ParallelOS executable",
                argv[0],
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AdapterError(
                "cli_timeout",
                "cli",
                argv[1] if len(argv) > 1 else argv[0],
                f"timeout={timeout}s",
                "expired",
                "Inspect the hung process; no task is retried automatically",
                argv[0],
            ) from exc
        if result.returncode not in allowed:
            payload = {}
            try:
                candidate = json.loads(result.stdout)
                if isinstance(candidate, dict):
                    payload = candidate
            except json.JSONDecodeError:
                pass
            error = (
                payload.get("error", {})
                if isinstance(payload.get("error"), dict)
                else {}
            )
            message = error.get(
                "message", f"exit={result.returncode}; diagnostics suppressed"
            )
            hint = error.get(
                "hint", "Inspect the CLI error; no task is retried automatically"
            )
            raise AdapterError(
                error.get("code", "cli_failed"),
                "cli",
                argv[1] if len(argv) > 1 else argv[0],
                f"exit in {allowed}",
                message,
                hint,
                argv[0],
            )
        return result

    def validate(self):
        result = self._execute([self.cli, "--help"])
        missing = {
            command
            for command in ("run", "status", "export")
            if command not in result.stdout
        }
        if missing:
            raise AdapterError(
                "cli_incompatible",
                "cli",
                "commands",
                "run/status/export",
                f"missing={sorted(missing)}",
                "Use ParallelOS 0.1.0 with the documented commands",
                self.cli,
            )
        return {"cli": self.cli, "project": str(self.root), "profile": "valid"}

    def build_manifest(self, phase, notes=None):
        if phase not in PHASES:
            self._unknown_phase(phase)
        spec = self.profile["phases"][phase]
        if not spec["tasks"]:
            raise AdapterError(
                "verify_only_phase",
                phase,
                "tasks",
                "G1/G2/G3",
                "verify-only",
                "Use verify; no empty ParallelOS manifest is created",
            )
        tasks = [dict(task) for task in spec["tasks"]]
        if notes:
            for task in tasks:
                task["prompt"] += (
                    f"\n\nПодтверждённые дефекты и ограничения этой итерации:\n{notes}"
                )
        return {
            "version": 1,
            "project": str(self.root),
            "max_parallel": self.profile["max_parallel"],
            "tasks": tasks,
        }

    def _unknown_phase(self, phase):
        raise AdapterError(
            "unknown_phase",
            phase,
            "phase",
            list(PHASES),
            phase,
            "Choose g0, g1, g2, g3 or g4",
        )

    def _state(self):
        if not self.state_path.is_file():
            return {"runs": {}, "approvals": {}}
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save_state(self, state):
        self._atomic_write(
            self.state_path,
            json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )

    @staticmethod
    def _atomic_write(path, content, secure_parent=True):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if secure_parent:
            path.parent.chmod(0o700)
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
            path.chmod(0o600)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def _latest(self, phase):
        runs = self._state()["runs"].get(phase, [])
        return runs[-1] if runs else None

    def _save_run(self, phase, record):
        state = self._state()
        state["runs"].setdefault(phase, []).append(record)
        self._save_state(state)

    @staticmethod
    def _hash(path):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def _input_hashes(self):
        files = [self.root / "data" / "vehicles.json"]
        files.extend(sorted((self.root / "data").glob("**/*.pdf")))
        files.extend(
            sorted(
                path for path in (self.root / "stubs").glob("**/*") if path.is_file()
            )
        )
        return {
            path.relative_to(self.root).as_posix(): self._hash(path)
            for path in files
            if path.is_file()
        }

    def _outside_inputs(self):
        files = [self.root / "data" / "vehicles.json"]
        files.extend(sorted((self.root / "data").glob("**/*.pdf")))
        files.extend(
            path for path in (self.root / "stubs").glob("**/*") if path.is_file()
        )
        return [path for path in files if not self._inside_root(path)]

    def _inside_root(self, path):
        try:
            path.resolve(strict=False).relative_to(self.root)
            return True
        except ValueError:
            return False

    def _check(self, checks, check_id, passed, expected, actual, hint, path=None):
        checks.append(
            {
                "id": check_id,
                "passed": bool(passed),
                "expected": str(expected),
                "actual": str(actual),
                "hint": hint,
                "path": str(path) if path else None,
            }
        )

    def _automatic(self, phase):
        spec = self.profile["phases"][phase]
        checks = []
        for relative, expected in self.profile["protected_files"].items():
            path = self.root / relative
            actual = (
                self._hash(path)
                if path.is_file() and self._inside_root(path)
                else "missing/outside"
            )
            self._check(
                checks,
                f"protected:{relative}",
                actual == expected,
                expected,
                actual,
                "Restore the immutable requirement manually from a known copy",
                path,
            )
        for relative in spec["required_paths"]:
            path = self.root / relative
            valid = path.exists() and self._inside_root(path)
            self._check(
                checks,
                f"path:{relative}",
                valid,
                "exists inside project",
                "present" if valid else "missing/outside",
                "Complete the required input/component inside project root",
                path,
            )
        outside = self._outside_inputs()
        self._check(
            checks,
            "inputs:containment",
            not outside,
            "all inputs inside project",
            [str(path) for path in outside],
            "Remove external symlinks or copy their contents into the project",
        )
        if "pdf_count" in spec:
            count = len(list((self.root / "data").glob("**/*.pdf")))
            self._check(
                checks,
                "inputs:pdf_count",
                count == spec["pdf_count"],
                spec["pdf_count"],
                count,
                "Place the supplied PDF files under data/",
                self.root / "data",
            )
        for relative in spec.get("no_markers_files", []):
            path = self.root / relative
            valid = path.is_file() and self._inside_root(path)
            text = path.read_text(encoding="utf-8") if valid else ""
            self._check(
                checks,
                f"contract:{relative}",
                valid and PLACEHOLDER not in text,
                "real external contract inside project",
                PLACEHOLDER if PLACEHOLDER in text else "missing/outside/filled",
                "Fill the contract from real OpenAPI and stub responses",
                path,
            )
        if self.baseline_path.is_file():
            baseline = json.loads(self.baseline_path.read_text(encoding="utf-8"))
            current = self._input_hashes()
            self._check(
                checks,
                "input_baseline",
                current == baseline,
                baseline,
                current,
                "Inspect the changed inputs and restore them manually if required",
                self.baseline_path,
            )
        elif phase != "g0":
            self._check(
                checks,
                "input_baseline",
                False,
                "created by G0",
                "missing",
                "Run the G0 automatic checks first",
                self.baseline_path,
            )
        if phase == "g4":
            previous = self.verify("g3")
            self._check(
                checks,
                "previous_gate:g3",
                previous["gate"] == "accepted",
                "accepted",
                previous["gate"],
                "Complete G3 before accepting the delivery gate",
            )
        command = spec.get("test_command")
        if command:
            try:
                result = self.runner(command, self.root, timeout=300)
                actual = f"exit={result.returncode}; diagnostics suppressed"
                passed = result.returncode == 0
            except subprocess.TimeoutExpired:
                actual = "timeout=300s"
                passed = False
            self._check(
                checks,
                "test_command",
                passed,
                "exit=0",
                actual,
                f"Rerun manually for full output: {' '.join(command)}",
                " ".join(command),
            )
        failed = [check["id"] for check in checks if not check["passed"]]
        if phase == "g0" and not failed and not self.baseline_path.exists():
            self._atomic_write(
                self.baseline_path,
                json.dumps(self._input_hashes(), indent=2, sort_keys=True) + "\n",
            )
        return not failed, failed, checks

    def rebaseline_g0(self, by, reason, version):
        if not all(value.strip() for value in (by, reason, version)):
            raise AdapterError(
                "rebaseline_fields_required",
                "g0",
                "by/reason/version",
                "non-empty values",
                "empty field",
                "Explain why the supplied inputs are being replaced",
            )
        previous = (
            self.baseline_path.read_text(encoding="utf-8")
            if self.baseline_path.exists()
            else None
        )
        self.baseline_path.unlink(missing_ok=True)
        try:
            automatic, failed, _ = self._automatic("g0")
        except (OSError, AttributeError, TypeError, ValueError):
            if previous is not None:
                self._atomic_write(self.baseline_path, previous)
            raise
        if not automatic:
            if previous is not None:
                self._atomic_write(self.baseline_path, previous)
            raise AdapterError(
                "rebaseline_failed",
                "g0",
                "inputs",
                "valid new baseline",
                failed,
                "Fix the new inputs; the previous baseline was restored",
            )
        state = self._state()
        state.setdefault("baseline_history", []).append(
            {
                "by": by,
                "reason": reason,
                "version": version,
                "previous": json.loads(previous) if previous else None,
                "current": self._input_hashes(),
                "created_at": datetime.now(UTC).isoformat(),
            }
        )
        state["approvals"]["g0"] = {}
        self._save_state(state)
        return {
            "phase": "g0",
            "files": len(self._input_hashes()),
            "approvals_reset": True,
        }

    def _resolve_run_id(self, target):
        if target not in PHASES:
            return target
        record = self._latest(target)
        if not record:
            raise AdapterError(
                "run_not_found",
                target,
                "run_id",
                "recorded run",
                "none",
                "Run the phase first or pass an explicit ParallelOS run_id",
            )
        return record["run_id"]

    def status(self, target):
        run_id = self._resolve_run_id(target)
        result = self._execute([self.cli, "status", run_id, "--json"])
        return json.loads(result.stdout)

    def export(self, target):
        run_id = self._resolve_run_id(target)
        result = self._execute(
            [self.cli, "export", run_id, "--format", "json", "--output", "-"]
        )
        return json.loads(result.stdout)

    def _run_status(self, phase):
        if phase in {"g0", "g4"}:
            return "not_required"
        record = self._latest(phase)
        if not record:
            return "missing"
        try:
            payload = self.status(record["run_id"])
        except (AdapterError, json.JSONDecodeError):
            return "unknown"
        if not isinstance(payload, dict):
            return "unknown"
        status = payload.get("status", "unknown")
        expected = {task["id"] for task in self.profile["phases"][phase]["tasks"]}
        tasks = payload.get("tasks", [])
        if not isinstance(tasks, list):
            return "unknown"
        actual = set()
        for task in tasks:
            if not isinstance(task, dict):
                return "unknown"
            task_id = task.get(
                "task_id", next(iter(expected)) if len(expected) == 1 else None
            )
            attempts = task.get("attempts", [])
            if task_id not in expected or not attempts:
                return "unknown"
            actual.add(task_id)
            if any(attempt.get("status") in ACTIVE for attempt in attempts):
                return status if status in ACTIVE else "unknown"
            if any(
                attempt.get("status") not in FAILED | {"completed"}
                for attempt in attempts
            ):
                return "unknown"
            if attempts[0].get("status") != "completed":
                return status if status in ACTIVE | FAILED else "unknown"
        if status == "completed" and actual == expected:
            return "completed"
        return status if status in ACTIVE | FAILED else "unknown"

    def _review_digest(self, phase):
        digest = hashlib.sha256()
        record = self._latest(phase)
        if record:
            digest.update(f"{record['run_id']}:{record['manifest_sha256']}".encode())
        else:
            digest.update(f"phase:{phase}".encode())
        if phase == "g0":
            files = [
                self.root / "docs/contracts/ml_stub.md",
                self.root / "docs/contracts/ticket.md",
                self.root / "docs/policies.md",
                self.baseline_path,
                self.profile_path,
            ]
        else:
            files = [self.root / "docs/acceptance.md", self.profile_path]
            if phase == "g4":
                ignored = {
                    ".git",
                    ".pao",
                    ".venv",
                    ".pytest_cache",
                    "__pycache__",
                    "node_modules",
                    "data",
                    "stubs",
                }
                for path in self.root.rglob("*"):
                    if path.is_file() and not any(
                        part in ignored for part in path.relative_to(self.root).parts
                    ):
                        files.append(path)
            else:
                contracts = self.root / "docs" / "contracts"
                if contracts.exists():
                    files.extend(
                        path for path in contracts.rglob("*") if path.is_file()
                    )
                for task in self.profile["phases"][phase]["tasks"]:
                    for relative in task["allowed_paths"]:
                        directory = self.root / relative
                        if directory.exists():
                            files.extend(
                                path for path in directory.rglob("*") if path.is_file()
                            )
        for path in sorted(set(files), key=lambda item: str(item)):
            if not path.is_file():
                continue
            digest.update(path.relative_to(self.root).as_posix().encode())
            digest.update(path.read_bytes())
        return digest.hexdigest()

    def verify(self, phase):
        if phase not in PHASES:
            self._unknown_phase(phase)
        automatic, failed, checks = self._automatic(phase)
        run_status = self._run_status(phase)
        spec = self.profile["phases"][phase]
        approvals = self._state()["approvals"].get(phase, {})
        review_digest = self._review_digest(phase)
        approvals = {
            check_id: approval
            for check_id, approval in approvals.items()
            if approval.get("review_digest") == review_digest
        }
        required = [check["id"] for check in spec["manual_checks"]]
        approved = sum(check_id in approvals for check_id in required)
        accepted = (
            automatic
            and run_status in {"completed", "not_required"}
            and approved == len(required)
        )
        return {
            "phase": phase,
            "automatic": automatic,
            "failed_checks": failed
            + (
                []
                if run_status in {"completed", "not_required"}
                else [f"run:{run_status}"]
            ),
            "checks": checks,
            "run": run_status,
            "manual": [approved, len(required)],
            "manual_checks": [
                {
                    **check,
                    "approved": check["id"] in approvals,
                    "approval": approvals.get(check["id"]),
                }
                for check in spec["manual_checks"]
            ],
            "gate": "accepted" if accepted else "pending",
        }

    def approve(self, phase, check_id, by, evidence, version, supersede=False):
        if phase not in PHASES:
            self._unknown_phase(phase)
        if not all(value.strip() for value in (by, evidence, version)):
            raise AdapterError(
                "approval_fields_required",
                phase,
                "by/evidence/version",
                "non-empty values",
                "empty field",
                "Provide accountable human, evidence and version",
            )
        allowed = {
            check["id"] for check in self.profile["phases"][phase]["manual_checks"]
        }
        if check_id not in allowed:
            raise AdapterError(
                "unknown_manual_check",
                phase,
                "check_id",
                sorted(allowed),
                check_id,
                "Choose a manual check declared in the phase profile",
            )
        current = self.verify(phase)
        if not current["automatic"] or current["run"] not in {
            "completed",
            "not_required",
        }:
            raise AdapterError(
                "approval_blocked",
                phase,
                "automatic/run",
                "PASS and completed/not_required",
                f"{current['automatic']}/{current['run']}",
                "Complete automatic checks and the phase run before manual approval",
            )
        state = self._state()
        approvals = state["approvals"].setdefault(phase, {})
        current_digest = self._review_digest(phase)
        if (
            check_id in approvals
            and approvals[check_id].get("review_digest") == current_digest
            and not supersede
        ):
            raise AdapterError(
                "already_approved",
                phase,
                "check_id",
                "new approval or explicit supersede",
                check_id,
                "Use --supersede only after reviewing the current state",
            )
        if check_id in approvals:
            state.setdefault("approval_history", []).append(approvals[check_id])
        approvals[check_id] = {
            "phase": phase,
            "check_id": check_id,
            "by": by,
            "evidence": evidence,
            "version": version,
            "run_id": self._latest(phase)["run_id"] if self._latest(phase) else None,
            "review_digest": self._review_digest(phase),
            "approved_at": datetime.now(UTC).isoformat(),
        }
        self._save_state(state)
        return approvals[check_id]

    def approve_batch(self, phase, items, by, supersede=False):
        if phase not in PHASES:
            self._unknown_phase(phase)
        if not by.strip() or not isinstance(items, list) or not items:
            raise AdapterError(
                "approval_batch_invalid",
                phase,
                "by/items",
                "non-empty by and item list",
                "empty",
                "Provide an approvals JSON file with id/evidence/version",
            )
        current = self.verify(phase)
        if not current["automatic"] or current["run"] not in {
            "completed",
            "not_required",
        }:
            raise AdapterError(
                "approval_blocked",
                phase,
                "automatic/run",
                "PASS and completed/not_required",
                f"{current['automatic']}/{current['run']}",
                "Complete automatic checks and the phase run before manual approval",
            )
        allowed = {
            check["id"] for check in self.profile["phases"][phase]["manual_checks"]
        }
        digest = self._review_digest(phase)
        state = self._state()
        approvals = state["approvals"].setdefault(phase, {})
        seen = set()
        for item in items:
            check_id = item.get("id") if isinstance(item, dict) else None
            evidence = item.get("evidence", "") if isinstance(item, dict) else ""
            version = item.get("version", "") if isinstance(item, dict) else ""
            if (
                check_id not in allowed
                or not evidence.strip()
                or not version.strip()
                or check_id in seen
            ):
                raise AdapterError(
                    "approval_batch_invalid",
                    phase,
                    "items",
                    "unique declared IDs with evidence/version",
                    check_id or "invalid item",
                    "Correct the approvals file; no approvals were written",
                )
            if (
                check_id in approvals
                and approvals[check_id].get("review_digest") == digest
                and not supersede
            ):
                raise AdapterError(
                    "already_approved",
                    phase,
                    "check_id",
                    "new state or explicit supersede",
                    check_id,
                    "Use --supersede only after reviewing the current state",
                )
            seen.add(check_id)
        latest = self._latest(phase)
        for item in items:
            check_id = item["id"]
            if check_id in approvals:
                state.setdefault("approval_history", []).append(approvals[check_id])
            approvals[check_id] = {
                "phase": phase,
                "check_id": check_id,
                "by": by,
                "evidence": item["evidence"],
                "version": item["version"],
                "run_id": latest["run_id"] if latest else None,
                "review_digest": digest,
                "approved_at": datetime.now(UTC).isoformat(),
            }
        self._save_state(state)
        return {"phase": phase, "approved": len(items), "review_digest": digest}

    def _phase_lock(self, phase):
        directory = self.root / ".pao" / "locks"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        stream = (directory / f"{phase}.lock").open("a+")
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            stream.close()
            raise AdapterError(
                "phase_locked",
                phase,
                "phase_lock",
                "single active launcher",
                "locked",
                "Wait for the other launcher to finish",
            ) from exc
        return stream

    def _backup(self, phase):
        destination = (
            self.root / ".pao" / "backups" / f"{phase}-{uuid.uuid4().hex[:12]}"
        )
        ignored = {
            ".git",
            ".pao",
            ".venv",
            ".pytest_cache",
            "__pycache__",
            "node_modules",
            "ocr-env",
            "source_materials",
            ".tools",
        }
        for path in self.root.rglob("*"):
            relative = path.relative_to(self.root)
            if any(part in ignored for part in relative.parts):
                continue
            if path.is_symlink():
                raise AdapterError(
                    "backup_symlink",
                    phase,
                    "backup",
                    "no symlinks in project inputs",
                    str(relative),
                    "Replace the symlink with a contained file or back up its target explicitly",
                    path,
                )
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copytree(
            self.root,
            destination,
            ignore=shutil.ignore_patterns(*ignored),
            symlinks=True,
        )
        for path in sorted(destination.rglob("*"), reverse=True):
            if path.is_dir() and not path.is_symlink():
                path.chmod(0o500)
            else:
                path.chmod(0o400)
        destination.chmod(0o500)
        return destination

    def run(
        self,
        phase,
        detach=False,
        force_new_run=False,
        acknowledge_dirty=False,
        notes=None,
    ):
        if phase not in PHASES:
            self._unknown_phase(phase)
        if not self.profile["phases"][phase]["tasks"]:
            raise AdapterError(
                "verify_only_phase",
                phase,
                "tasks",
                "G1/G2/G3",
                "verify-only",
                "Use verify; no Kimi session is started",
            )
        lock = self._phase_lock(phase)
        try:
            latest = self._latest(phase)
            if latest:
                status = self._run_status(phase)
                if status in ACTIVE:
                    raise AdapterError(
                        "phase_already_run",
                        phase,
                        "latest_run",
                        "no active/unknown run",
                        f"{latest['run_id']}:{status}",
                        "Use status/stop/resolve and verify the actual processes first",
                    )
                if status == "completed":
                    gate = self.verify(phase)["gate"]
                    if gate == "accepted" or not (force_new_run and acknowledge_dirty):
                        raise AdapterError(
                            "phase_already_run",
                            phase,
                            "latest_run",
                            "accepted run or explicit force+acknowledge for pending fixes",
                            f"{latest['run_id']}:{gate}",
                            "Finish verification or explicitly acknowledge a new fix run",
                        )
                elif status in FAILED and not (force_new_run and acknowledge_dirty):
                    raise AdapterError(
                        "rerun_acknowledgement_required",
                        phase,
                        "latest_run",
                        "force_new_run + acknowledge_dirty after review",
                        latest["run_id"],
                        "Inspect git status/diff and ParallelOS recovery first",
                    )
            previous = PHASES[PHASES.index(phase) - 1]
            previous_status = self.verify(previous)
            if previous_status["gate"] != "accepted":
                raise AdapterError(
                    "previous_gate_pending",
                    phase,
                    f"previous_gate:{previous}",
                    "accepted",
                    f"{previous_status['gate']}; failed={previous_status['failed_checks']}; manual={previous_status['manual']}",
                    f"Run verify {previous} and approve its manual checks with evidence",
                )
            backup = self._backup(phase)
            manifest = self.build_manifest(phase, notes=notes)
            manifest_path = (
                self.root
                / ".pao"
                / "manifests"
                / f"{phase}-{uuid.uuid4().hex[:12]}.json"
            )
            content = (
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
                + "\n"
            )
            self._atomic_write(manifest_path, content)
            argv = [self.cli, "run", str(manifest_path)]
            if detach:
                argv.append("--detach")
            argv.append("--json")
            result = self._execute(argv, timeout=None, allowed=(0, 4))
            payload = json.loads(result.stdout)
            if not isinstance(payload, dict):
                raise AdapterError(
                    "invalid_cli_response",
                    phase,
                    "json_type",
                    "object",
                    type(payload).__name__,
                    "Inspect the ParallelOS run; do not retry automatically",
                    manifest_path,
                )
            run_id = payload.get("run_id")
            if not run_id:
                raise AdapterError(
                    "invalid_cli_response",
                    phase,
                    "run_id",
                    "present",
                    payload,
                    "Inspect the ParallelOS run; do not retry automatically",
                    manifest_path,
                )
            status = payload.get("status", "unknown")
            record = {
                "phase": phase,
                "run_id": run_id,
                "status": status,
                "project": str(self.root),
                "manifest_path": str(manifest_path),
                "manifest_sha256": hashlib.sha256(content.encode()).hexdigest(),
                "backup_path": str(backup),
                "created_at": datetime.now(UTC).isoformat(),
            }
            self._save_run(phase, record)
            return {
                **record,
                "next_commands": {
                    "status": f"python tools/pao_hackathon.py status {run_id}",
                    "export": f"python tools/pao_hackathon.py export {run_id}",
                    "verify": f"python tools/pao_hackathon.py verify {phase}",
                },
            }
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            lock.close()


def _print_verify(result):
    print(f"PHASE={result['phase']}")
    print(f"AUTOMATED={'PASS' if result['automatic'] else 'FAIL'}")
    print(f"RUN={result['run']}")
    print(f"MANUAL={result['manual'][0]}/{result['manual'][1]}")
    print(f"GATE={result['gate'].upper()}")
    for check in result["checks"]:
        if not check["passed"]:
            print(
                f"FAIL {check['id']}: expected={check['expected']} actual={check['actual']} path={check['path']} hint={check['hint']}"
            )
    for check in result["manual_checks"]:
        print(
            f"{'APPROVED' if check['approved'] else 'PENDING'} {check['id']}: {check['description']}"
        )


def parser():
    result = argparse.ArgumentParser(prog="pao-hackathon")
    result.add_argument(
        "--project-root", default=Path(__file__).resolve().parent.parent
    )
    commands = result.add_subparsers(dest="command", required=True)
    commands.add_parser("validate")
    rebaseline = commands.add_parser("rebaseline-g0")
    rebaseline.add_argument("--by", required=True)
    rebaseline.add_argument("--reason", required=True)
    rebaseline.add_argument("--version", required=True)
    manifest = commands.add_parser("manifest")
    manifest.add_argument("phase")
    manifest.add_argument("--output")
    run = commands.add_parser("run")
    run.add_argument("phase")
    run.add_argument("--detach", action="store_true")
    run.add_argument("--force-new-run", action="store_true")
    run.add_argument("--acknowledge-dirty", action="store_true")
    run.add_argument(
        "--notes", help="UTF-8 file with confirmed defects/iteration constraints"
    )
    for name in ("status", "export", "verify"):
        command = commands.add_parser(name)
        command.add_argument("target" if name != "verify" else "phase")
    approve = commands.add_parser("approve")
    approve.add_argument("phase")
    approve.add_argument("--check", required=True)
    approve.add_argument("--by", required=True)
    approve.add_argument("--evidence-file", required=True)
    approve.add_argument("--version", required=True)
    approve.add_argument("--supersede", action="store_true")
    batch = commands.add_parser("approve-batch")
    batch.add_argument("phase")
    batch.add_argument("--file", required=True)
    batch.add_argument("--by", required=True)
    batch.add_argument("--supersede", action="store_true")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        adapter = HackathonAdapter(args.project_root)
        if args.command == "validate":
            print(json.dumps(adapter.validate(), ensure_ascii=False, indent=2))
            return 0
        if args.command == "rebaseline-g0":
            result = adapter.rebaseline_g0(args.by, args.reason, args.version)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "manifest":
            manifest = adapter.build_manifest(args.phase)
            content = (
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
                + "\n"
            )
            if args.output:
                adapter._atomic_write(Path(args.output), content, secure_parent=False)
            else:
                print(content, end="")
            return 0
        if args.command == "run":
            notes = Path(args.notes).read_text(encoding="utf-8") if args.notes else None
            result = adapter.run(
                args.phase,
                args.detach,
                args.force_new_run,
                args.acknowledge_dirty,
                notes,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["status"] in {"running", "completed"} else 4
        if args.command in {"status", "export"}:
            method = adapter.status if args.command == "status" else adapter.export
            print(json.dumps(method(args.target), ensure_ascii=False, indent=2))
            return 0
        if args.command == "verify":
            result = adapter.verify(args.phase)
            _print_verify(result)
            return 0 if result["gate"] == "accepted" else 1
        if args.command == "approve":
            evidence_path = Path(args.evidence_file)
            if evidence_path.stat().st_mode & 0o077:
                raise AdapterError(
                    "unsafe_evidence_file",
                    args.phase,
                    "permissions",
                    "owner-only",
                    oct(evidence_path.stat().st_mode & 0o777),
                    "Set evidence file permissions to 0600",
                    evidence_path,
                )
            approval = adapter.approve(
                args.phase,
                args.check,
                args.by,
                evidence_path.read_text(encoding="utf-8"),
                args.version,
                args.supersede,
            )
            print(
                json.dumps(
                    {
                        key: value
                        for key, value in approval.items()
                        if key != "evidence"
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.command == "approve-batch":
            file_path = Path(args.file)
            if file_path.stat().st_mode & 0o077:
                raise AdapterError(
                    "unsafe_approvals_file",
                    args.phase,
                    "permissions",
                    "owner-only",
                    oct(file_path.stat().st_mode & 0o777),
                    "Set approvals file permissions to 0600",
                    file_path,
                )
            items = json.loads(file_path.read_text(encoding="utf-8"))
            result = adapter.approve_batch(args.phase, items, args.by, args.supersede)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        return 2
    except AdapterError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, AttributeError, KeyError, TypeError, ValueError) as error:
        print(
            f"internal_error: {type(error).__name__}: {error} hint=Inspect inputs without retrying tasks",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
