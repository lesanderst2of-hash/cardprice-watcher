"""Storage backends for CardPrice Watcher.

Two implementations of the same tiny interface:

- ``ArchilStore`` — the real thing. State lives on a persistent Archil
  disk, reached through the Archil Control Plane REST API
  (``control.*.prod.archil.com``): disks are found/created with
  ``GET/POST /api/disks`` and every file operation runs as a serverless
  tool call (``POST /api/disks/{id}/exec``) with the disk mounted at
  ``/mnt/archil``. History analysis is another exec on the same mount,
  and each run takes a named checkpoint of the disk.

  Why exec for file I/O instead of the S3-compatible object API? The
  object API is served from a separate data-plane host
  (``s3.*.prod.archil.com``). This deployment authenticates through the
  Muse ``custom.archil`` connector, whose credential exchange is
  registered for the control-plane hosts only, so object calls cannot
  carry the key. Running the file operations inside exec — Archil's
  core "run code on your filesystem" path — keeps everything on the
  control plane and exercises the same persistence guarantees: writes
  commit to the disk before the call returns.

- ``LocalStore`` — a local-directory stand-in used by ``--dry-run`` so
  the whole pipeline can be exercised without an API key. It mirrors
  the same operations (including a directory-copy "branch") on the
  local filesystem.

Interface (keys are POSIX-style paths such as ``snapshots/2026-12-13.json``):

    put(key, text)          -> None
    get(key)                -> str | None
    exists(key)             -> bool
    list_keys(prefix)       -> list[str]
    exec_stats(script)      -> str   (stdout of an analysis script)
    checkpoint_and_branch(name) -> str  (human-readable status line)

Authentication for ``ArchilStore``: when running under Muse, requests
go through the ``custom.archil`` connector helper
(``~/workspace/custom-connectors/custom.archil/bin/archil_api.py``),
which exchanges a surrogate for the stored API key — the key itself
never enters this process. For standalone use outside Muse, set
``ARCHIL_API_KEY`` (and optionally ``ARCHIL_REGION``) and the same
REST calls are made directly with a bearer header.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

DISK_MOUNT = "/mnt/archil"
EXEC_IMAGE = "python:3.12-slim"

REGION_HOSTS = {
    "aws-us-east-1": "control.green.us-east-1.aws.prod.archil.com",
    "aws-us-west-2": "control.green.us-west-2.aws.prod.archil.com",
    "aws-eu-west-1": "control.green.eu-west-1.aws.prod.archil.com",
    "gcp-us-central1": "control.blue.us-central1.gcp.prod.archil.com",
}


class LocalStore:
    """Local filesystem simulation of an Archil disk (dry-run mode)."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / key

    def put(self, key: str, text: str) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def get(self, key: str) -> str | None:
        p = self._path(key)
        if not p.exists():
            return None
        return p.read_text(encoding="utf-8")

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def list_keys(self, prefix: str = "") -> list[str]:
        base = self._path(prefix)
        if not base.exists():
            return []
        return sorted(
            str(p.relative_to(self.root)) for p in base.rglob("*") if p.is_file()
        )

    def exec_stats(self, script: str) -> str:
        """Run the analysis script locally, mirroring a serverless exec."""
        env = dict(os.environ, CPW_DISK_ROOT=str(self.root))
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"stats script failed: {proc.stderr.strip()}")
        return proc.stdout

    def checkpoint_and_branch(self, name: str) -> str:
        """Simulate a checkpoint + branch with a directory copy."""
        dest = self.root / "branches" / name
        if dest.exists():
            return f"branch '{name}' already exists (local simulation)"
        dest.mkdir(parents=True, exist_ok=True)
        for item in self.root.iterdir():
            if item.name == "branches":
                continue
            if item.is_dir():
                shutil.copytree(item, dest / item.name)
            else:
                shutil.copy2(item, dest / item.name)
        return f"checkpoint taken, branch '{name}' created (local simulation)"


def _helper_request():
    """Return the Muse connector helper's request function, if present."""
    helper_dir = Path.home() / "workspace/custom-connectors/custom.archil/bin"
    if (helper_dir / "archil_api.py").exists():
        sys.path.insert(0, str(helper_dir))
        import archil_api  # noqa: PLC0415 - optional Muse-only transport

        return archil_api.request
    return None


def _env_key_request(region: str):
    """Direct REST transport using ARCHIL_API_KEY (standalone use)."""
    api_key = os.environ.get("ARCHIL_API_KEY", "")
    if not api_key:
        return None
    host = REGION_HOSTS[region]

    def request(method: str, path: str, body: dict | None = None, region: str = region):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"https://{host}{path}",
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read().decode())

    return request


class ArchilStore:
    """Real Archil-backed storage over the Control Plane REST API.

    File operations run inside serverless exec calls with the disk
    mounted at ``/mnt/archil`` (see module docstring for why). Each
    operation is one tool call; ``self.exec_calls`` counts them.
    """

    def __init__(self, disk_name: str = "cardprice-watcher"):
        self.region = os.environ.get("ARCHIL_REGION", "aws-us-east-1")
        self._request = _helper_request() or _env_key_request(self.region)
        if self._request is None:
            raise RuntimeError(
                "No Archil credential route found. Under Muse, connect the "
                "custom.archil connector; standalone, export ARCHIL_API_KEY. "
                "Or run with --dry-run."
            )
        self.exec_calls = 0
        self.disk_name = os.environ.get("ARCHIL_DISK_NAME", disk_name)
        self.disk_id = self._find_or_create_disk(self.disk_name)

    # -- control plane -------------------------------------------------

    def _call(self, method: str, path: str, body: dict | None = None):
        envelope = self._request(method, path, body, region=self.region)
        if not envelope.get("success", False):
            raise RuntimeError(f"Archil API {method} {path} failed: {envelope.get('error')}")
        return envelope.get("data")

    def _find_or_create_disk(self, name: str) -> str:
        disk_id = os.environ.get("ARCHIL_DISK_ID")
        if disk_id:
            return disk_id
        disks = self._call("GET", f"/api/disks?name={name}") or []
        for disk in disks:
            if disk.get("name") == name:
                return disk["id"]
        created = self._call("POST", "/api/disks", {"name": name})
        return created["diskId"]

    def _exec(self, command: str, base_image: str | None = EXEC_IMAGE) -> dict:
        body: dict = {"command": command}
        if base_image:
            body["baseImage"] = base_image
        self.exec_calls += 1
        result = self._call("POST", f"/api/disks/{self.disk_id}/exec", body)
        if result.get("exitCode") != 0:
            raise RuntimeError(
                f"serverless exec failed (exit {result.get('exitCode')}): "
                f"{(result.get('stderr') or '').strip()[:400]}"
            )
        return result

    def _exec_python(self, script: str) -> str:
        command = "python3 - <<'PYEOF'\n" + script + "\nPYEOF"
        return self._exec(command)["stdout"]

    # -- file interface (via exec on the mounted disk) ------------------

    def put(self, key: str, text: str) -> None:
        payload = base64.b64encode(text.encode("utf-8")).decode()
        script = (
            "import base64, os\n"
            f"p = {DISK_MOUNT + '/' + key!r}\n"
            "os.makedirs(os.path.dirname(p), exist_ok=True)\n"
            f"open(p, 'wb').write(base64.b64decode({payload!r}))\n"
            "print('written', p)\n"
        )
        self._exec_python(script)

    def get(self, key: str) -> str | None:
        script = (
            "import base64, os, sys\n"
            f"p = {DISK_MOUNT + '/' + key!r}\n"
            "if not os.path.isfile(p):\n"
            "    sys.exit(3)\n"
            "sys.stdout.write(base64.b64encode(open(p, 'rb').read()).decode())\n"
        )
        try:
            out = self._exec_python(script)
        except RuntimeError as exc:
            if "exit 3" in str(exc):
                return None
            raise
        return base64.b64decode(out.strip()).decode("utf-8")

    def exists(self, key: str) -> bool:
        return self.get(key) is not None

    def list_keys(self, prefix: str = "") -> list[str]:
        script = (
            "import os\n"
            f"root = {DISK_MOUNT!r}\n"
            f"base = os.path.join(root, {prefix!r})\n"
            "found = []\n"
            "for dirpath, _dirs, files in os.walk(base):\n"
            "    for name in files:\n"
            "        found.append(os.path.relpath(os.path.join(dirpath, name), root))\n"
            "print('\\n'.join(sorted(found)))\n"
        )
        out = self._exec_python(script)
        return [line for line in out.splitlines() if line.strip()]

    def exec_stats(self, script: str) -> str:
        """Run the analysis script as a serverless tool call on the disk."""
        command = f"CPW_DISK_ROOT={DISK_MOUNT} python3 - <<'PYEOF'\n" + script + "\nPYEOF"
        return self._exec(command)["stdout"]

    def checkpoint_and_branch(self, name: str) -> str:
        """Take a named checkpoint of the disk; branch if the API allows.

        Checkpoints are taken from a mounted disk, so this runs
        ``archil checkpoints create`` inside a serverless exec where the
        disk is mounted at /mnt/archil. Creating a branch from the
        checkpoint is not exposed as a control-plane REST endpoint (the
        public API reference lists checkpoint diff and sandbox fork,
        but no disk-branch create); the CLI path needs the API key in
        the environment, which the connector transport cannot supply.
        The checkpoint alone still preserves the day's state immutably
        and can be branched later from the console or CLI. Best-effort:
        the watcher keeps working if checkpointing is unavailable.
        """
        checkpoint = f"cp-{name}"
        try:
            result = self._exec(
                f"archil checkpoints create {DISK_MOUNT} {checkpoint}",
                base_image=None,
            )
        except RuntimeError as exc:
            return f"checkpoint skipped: {exc}"
        detail = (result.get("stdout") or "").strip().splitlines()
        note = detail[-1] if detail else "ok"
        return (
            f"checkpoint '{checkpoint}' taken ({note}); branch creation is "
            "not exposed via control-plane REST, checkpoint preserved for "
            "later branching"
        )
