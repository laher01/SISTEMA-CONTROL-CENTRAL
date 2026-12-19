"""Offline safety tests: fake all privileged/remote commands; never contact VPS."""
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

SCRIPT = Path(__file__).with_name("recover-pr543-existing-services.sh").resolve()
MOCK = r"""#!/usr/bin/env python3
import os, sys
from pathlib import Path
cmd = Path(sys.argv[0]).name
a = sys.argv[1:]
scenario = os.environ["SCENARIO"]
state = Path(".running")
running = set(state.read_text().split()) if state.exists() else set()
if cmd == "git":
    if a == ["rev-parse", "HEAD"]:
        print("wrong" if scenario == "sha" else "bb8d14dc84cfaf4e9cda615d256aa25c8eab4fa6")
    elif a[0] == "diff":
        sys.exit(scenario == "dirty")
    else:
        sys.exit(91)
elif cmd == "sha256sum":
    assert a[0] == "-c"
    sys.exit(scenario == "checksum")
elif cmd == "docker":
    if a[0] == "compose":
        if a[1:5] != ["--env-file", "deploy/.env.production", "-f", "deploy/docker-compose.production.yml"]:
            sys.exit(92)
        b = a[5:]
        if b[0] == "ps":
            if "-q" in b:
                service = b[-1]
                if service in {"db","backend","tunnel"}:
                    print(service)
                elif scenario != "missing" and ("-a" in b or service in running or scenario == "already"):
                    print(service)
        elif b[:5] == ["exec", "-T", "db", "sh", "-c"]:
            assert "default_transaction_read_only=on" in b[-1]
            assert "select version_num from alembic_version" in b[-1]
            print("0053" if scenario == "version" else "0054")
        else:
            sys.exit(93)
    elif a[0] == "image" and a[1] == "inspect":
        print("sha256:" + a[-1].removeprefix("fact-central-staging-"))
    elif a[0] == "inspect":
        fmt, service = a[2], a[3]
        if ".State.Running" in fmt:
            print("true" if service in {"db","backend","tunnel"} or service in running or scenario == "already" else "false")
        elif ".State.Health.Status" in fmt:
            print("unhealthy" if scenario == "health" and service == "backend" else "healthy")
        elif "compose.project" in fmt:
            print("other-project" if scenario == "project" else "fact-central-staging")
        elif "compose.service" in fmt:
            print(service)
        elif ".Image" in fmt:
            print("sha256:wrong" if scenario == "image" else "sha256:" + service)
        else:
            sys.exit(94)
    elif a[0] == "start":
        assert set(a[1:]) <= {"frontend","correo_google_worker"}
        assert a[1:]
        running.update(a[1:])
        state.write_text(" ".join(sorted(running)))
        Path(".started").write_text(" ".join(a[1:]))
    else:
        sys.exit(95)
elif cmd == "curl":
    assert a[-1] == "http://127.0.0.1:18080/health"
    sys.exit(scenario == "http")
elif cmd == "sleep":
    pass
else:
    sys.exit(96)
"""


class RecoverySafety(unittest.TestCase):
    def run_recovery(self, scenario):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mocks = root / "bin"
            mocks.mkdir()
            for name in ("git", "sha256sum", "docker", "curl", "sleep"):
                exe = mocks / name
                exe.write_text(MOCK)
                exe.chmod(0o700)
            backups = root / "deploy" / "backups" / "audit"
            backups.mkdir(parents=True)
            (root / "deploy" / ".env.production").write_text("synthetic fixture")
            for stamp in ("factcentral_predeploy_20261219T041619Z", "factcentral_20261219T152255Z"):
                for ext in (".dump", ".dump.sha256"):
                    (backups / (stamp + ext)).write_text("synthetic fixture")
            env = dict(os.environ, PATH=str(mocks) + os.pathsep + os.environ["PATH"], SCENARIO=scenario)
            result = subprocess.run(["bash", str(SCRIPT)], cwd=root, env=env,
                                    capture_output=True, text=True, timeout=60)
            started = (root / ".started").read_text() if (root / ".started").exists() else ""
            return result, started

    def test_healthy_dependencies_start_only_two_existing_containers(self):
        result, started = self.run_recovery("normal")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(started, "frontend correo_google_worker")
        self.assertIn("RECUPERACION_VPS_OK", result.stdout)

    def test_repeat_is_idempotent(self):
        result, started = self.run_recovery("already")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(started, "")

    def test_reject_wrong_commit_dirty_tree_bad_backup_unhealthy_or_wrong_container(self):
        for scenario in ("sha", "dirty", "checksum", "health", "version", "missing", "project", "image"):
            with self.subTest(scenario=scenario):
                result, started = self.run_recovery(scenario)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(started, "")
                self.assertNotIn("RECUPERACION_VPS_OK", result.stdout)

    def test_http_failure_cannot_report_success(self):
        result, started = self.run_recovery("http")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(started, "frontend correo_google_worker")
        self.assertNotIn("RECUPERACION_VPS_OK", result.stdout)


class RecoveryDeployGuard(unittest.TestCase):
    def test_ci_group_is_separate_from_protected_execution(self):
        workflow = SCRIPT.parent.parent / '.github' / 'workflows' / 'recover-pr543-existing-services.yml'
        content = workflow.read_text()
        self.assertIn("github.event_name == 'pull_request' && format('recover-pr543-ci-{0}', github.ref) || 'fact-central-staging'", content)
        self.assertIn("github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'", content)
        self.assertIn('environment: staging', content)

    def test_no_full_deploy_only_for_exact_recovery_push(self):
        workflow = SCRIPT.parent.parent / ".github" / "workflows" / "deploy-staging.yml"
        shell = workflow.read_text().split("name: Detectar exclusivamente el cambio operativo PR543", 1)[1]
        shell = shell.split("run: |\n", 1)[1].split("\n\n  verify-backend:", 1)[0]
        shell = textwrap.dedent(shell)
        paths = [
            ".github/workflows/deploy-staging.yml",
            ".github/workflows/recover-pr543-existing-services.yml",
            "deploy/recover-pr543-existing-services.sh",
            "deploy/test_recover_pr543.py",
            "docs/COORDINACION/03_TRABAJOS_EN_CURSO.md",
            "tests/test_recovery_isolated.py",
        ]
        old = "bb8d14dc84cfaf4e9cda615d256aa25c8eab4fa6"
        cases = [
            ("push", old, paths, "true"),
            ("push", old, paths + ["backend/app/main.py"], "false"),
            ("push", old, paths[:-1], "false"),
            ("push", "different-sha", paths, "false"),
            ("workflow_dispatch", old, paths, "false"),
            ("pull_request", old, paths, "false"),
        ]
        for event, before, changed, expected in cases:
            with self.subTest(event=event, before=before, changed=changed), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                git = root / "git"
                git.write_text('#!/bin/sh\nprintf "%s\\n" "$MOCK_DIFF"\n')
                git.chmod(0o700)
                output = root / "output"
                env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                           EVENT=event, BEFORE=before, AFTER="new-sha",
                           MOCK_DIFF="\n".join(changed), GITHUB_OUTPUT=str(output))
                result = subprocess.run(["bash", "-c", shell], env=env,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text().strip(), "skip=" + expected)



if __name__ == "__main__":
    unittest.main()
