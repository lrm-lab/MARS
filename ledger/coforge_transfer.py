"""Operator-only preparation for a Computer and MARS on the same trusted host."""
from contextlib import closing
import json
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory

from . import workspace_transfer as local
from .coforge_identity import trusted_issuer
from .private_records import PrivateRecords, RevisionConflict, transfer_manifest


def _computer(binary, operation, root, binding, path):
    if binary is None:
        method = local.export if operation == "export" else local.stage
        return method(_agent_dir(root, binding), binding, path)
    command = [str(binary), "memory-transfer", operation, "--workspace-root", str(root),
               "--workspace-id", binding["workspace"], "--agent-id", binding["agent"],
               "--issuer", binding["issuer"], "--file", str(path)]
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=300)
        if result.returncode or len(result.stdout) > 4096:
            raise ValueError
        receipt = json.loads(result.stdout)
        if not isinstance(receipt, dict):
            raise ValueError
        return receipt
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise ValueError("Computer transfer failed or returned an invalid receipt") from None


def _verify(receipt, expected):
    if (type(receipt.get("count")) is not int or type(receipt.get("revisions")) is not int
            or receipt != expected):
        raise ValueError("Computer receipt does not match the private snapshot")


def _agent_dir(root, binding):
    agent = root / binding["workspace"] / "agents" / binding["agent"]
    for directory in (root, agent.parent.parent, agent.parent, agent):
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise ValueError("Expected an ordinary Computer workspace directory")
    return agent


def _stage(records, binding, computer, root, path, receipt, freeze_id):
    # Only expose a usable stage after all checks. A failed Computer (including a
    # timeout or an unusable receipt) cannot strand a copy in the live workspace.
    target = _agent_dir(root, binding)
    original = target.lstat()
    with TemporaryDirectory(prefix=".coforge-stage-", dir=root) as scratch:
        temporary = Path(scratch)
        agent = temporary / binding["workspace"] / "agents" / binding["agent"]
        agent.mkdir(parents=True)
        result = _computer(computer, "stage-restore", temporary, binding, path)
        name = result.pop("stage", None)
        if not isinstance(name, str) or not re.fullmatch(r"\.private-memory-restore-[a-zA-Z0-9]{6}", name):
            raise ValueError("Computer returned an invalid restore stage")
        _verify(result, receipt)
        source = _agent_dir(temporary, binding) / name
        marker = source / "restore-manifest.json"
        if (not stat.S_ISDIR(source.lstat().st_mode)
                or not stat.S_ISREG(marker.lstat().st_mode) or marker.stat().st_size > 4096
                or json.loads(marker.read_bytes()) != {"binding": binding, "sha256": receipt["sha256"]}):
            raise ValueError("Restore stage does not match the Computer receipt")
        # The writer lock keeps the freeze stable until the same-volume rename.
        # Never remove anything in the real workspace, even on a name collision.
        with records.store.connect(write=True) as db:
            records.require_freeze(db, freeze_id)
            records.verify_manifest(db, receipt, binding)
            current = _agent_dir(root, binding).lstat()
            if (current.st_dev, current.st_ino) != (original.st_dev, original.st_ino):
                raise RevisionConflict("Computer workspace changed during restore staging")
            destination = target / name
            if destination.exists() or destination.is_symlink():
                raise RevisionConflict("Restore stage already exists")
            before = local.live(target, binding)[1]
            local.write(source / "mars-restore.json", json.dumps({"freezeId": freeze_id, "before": before}).encode())
            local.move(source, destination)
        return name


def prepare(catalog, binding, computer: Path, root: Path, *, restore=False, freeze_id=None, activate=False):
    from .scoped import uuid_argument

    if restore and activate:
        raise ValueError("Restore staging cannot activate personal access")
    if (computer is not None and not computer.is_absolute()) or not root.is_absolute() or not root.is_dir():
        raise ValueError("Use absolute Computer executable and workspace root paths")
    issuer = trusted_issuer(binding["issuer"])
    workspace = uuid_argument(binding["workspace"], "workspace")
    agent = uuid_argument(binding["agent"], "agent")
    if freeze_id is not None:
        uuid_argument(freeze_id, "freeze")
    with closing(catalog.connect()) as db:
        row = db.execute("SELECT id FROM spaces WHERE workspace=? AND kind='agent' AND owner=?",
                         (workspace, agent)).fetchone()
    space = row["id"] if row else None
    if space and catalog.agent_binding(space) != binding:
        raise ValueError("Existing Agent Space belongs to a different issuer")
    if (restore and not freeze_id) or (freeze_id and not space):
        raise ValueError("A frozen Agent Space is required")

    agent_dir = _agent_dir(root, binding)
    with local.locked(agent_dir), TemporaryDirectory(prefix=".coforge-transfer-", dir=catalog.root.absolute()) as directory:
        path = Path(directory) / "snapshot.json"
        if restore:
            records = catalog.private_records(space)
            receipt = records.manifest(binding)
            if receipt.pop("freezeId", None) != freeze_id:
                raise RevisionConflict("Private memory freeze has changed")
            records.export_file(path, binding)
            _verify(transfer_manifest(PrivateRecords.read_transfer(path, binding), binding), receipt)
            stage = _stage(records, binding, computer, root, path, receipt, freeze_id)
            return {"space": space, "manifest": receipt, "stage": stage, "freezeId": freeze_id}

        receipt = _computer(computer, "export", root, binding, path)
        bundle = PrivateRecords.read_transfer(path, binding)
        expected = transfer_manifest(bundle, binding)
        _verify(receipt, expected)
        if space is None:
            space = catalog.create_space(workspace, "agent", agent, issuer=issuer)["space"]
        records = catalog.private_records(space)
        records.import_bundle(bundle, binding=binding, freeze_id=freeze_id, exact=True)
        if computer is None and local.live(agent_dir, binding)[1] != expected:
            raise RevisionConflict("Source changed during import")
        if not activate:
            return {"space": space, "manifest": expected}
        return {"space": space, **catalog.activate_snapshot(space, expected, freeze_id=freeze_id)}


def workspace_operation(catalog, binding, root, *, path=None, space=None, stage=None, freeze_id=None, digest=None):
    from .scoped import uuid_argument
    trusted_issuer(binding["issuer"])
    for key in ("workspace", "agent"):
        uuid_argument(binding[key], key)
    if not root.is_absolute():
        raise ValueError("Use an absolute workspace root")
    agent = _agent_dir(root, binding)
    if path is not None:
        with local.locked(agent):
            return local.export(agent, binding, path)
    uuid_argument(space, "space")
    uuid_argument(freeze_id, "freeze")
    if catalog.agent_binding(space) != binding:
        raise ValueError("Agent binding changed")
    return local.commit(agent, catalog.private_records(space), binding, stage, freeze_id, digest)
