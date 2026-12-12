"""Operator-only preparation for a Computer and MARS on the same trusted host."""
from contextlib import closing
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .coforge_identity import trusted_issuer
from .private_records import PrivateRecords, RevisionConflict, transfer_manifest


def _computer(binary, operation, root, binding, path):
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


def prepare(catalog, binding, computer: Path, root: Path, *, restore=False, freeze_id=None, activate=False):
    from .scoped import uuid_argument

    if restore and activate:
        raise ValueError("Restore staging cannot activate personal access")
    if not computer.is_absolute() or not root.is_absolute() or not root.is_dir():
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

    with TemporaryDirectory(prefix=".coforge-transfer-", dir=catalog.root.absolute()) as directory:
        path = Path(directory) / "snapshot.json"
        if restore:
            records = catalog.private_records(space)
            receipt = records.manifest(binding)
            if receipt.pop("freezeId", None) != freeze_id:
                raise RevisionConflict("Private memory freeze has changed")
            records.export_file(path, binding)
            _verify(transfer_manifest(PrivateRecords.read_transfer(path, binding), binding), receipt)
            result = _computer(computer, "stage-restore", root, binding, path)
            stage = result.pop("stage", None)
            if not isinstance(stage, str) or not re.fullmatch(r"\.private-memory-restore-[a-zA-Z0-9]{6}", stage):
                raise ValueError("Computer returned an invalid restore stage")
            _verify(result, receipt)
            if records.manifest(binding) != {**receipt, "freezeId": freeze_id}:
                raise RevisionConflict("Private memory changed during restore staging")
            return {"space": space, "manifest": receipt, "stage": stage, "freezeId": freeze_id}

        receipt = _computer(computer, "export", root, binding, path)
        bundle = PrivateRecords.read_transfer(path, binding)
        expected = transfer_manifest(bundle, binding)
        _verify(receipt, expected)
        if space is None:
            space = catalog.create_space(workspace, "agent", agent, issuer=issuer)["space"]
        records = catalog.private_records(space)
        records.import_bundle(bundle, binding=binding, freeze_id=freeze_id, exact=True)
        if not activate:
            return {"space": space, "manifest": expected}
        return {"space": space, **catalog.activate_snapshot(space, expected, freeze_id=freeze_id)}
