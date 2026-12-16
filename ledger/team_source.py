"""Team search preference only. Never grant access or change a private source here."""
from contextlib import closing
import hmac
import json
from urllib.parse import parse_qs

from .agent_owner import Binding, source_status, verify_owner
from .browser_spaces import BrowserSpaces
from .publications import PreviewChanged
from .scoped import uuid_argument
from .task_recall import shared_grants


def team_request(catalog, login, human, query, body):
    """An optional server adapter supplies candidate bindings, fresh UserInfo and host evidence.

    Browser input can identify a candidate but can never establish ownership. No
    adapter is configured on the hosted service until it has real Agent sessions.
    """
    params = parse_qs(query, strict_parsing=True, keep_blank_values=True, max_num_fields=2)
    if params.keys() - {"team", "after"} or any(len(v) != 1 for v in params.values()):
        raise ValueError("Invalid team request")
    key = params["team"][0]
    adapter = getattr(login, "team_sources", None)
    listing = key == "agents"
    if (listing or body is not None) and "after" in params:
        raise ValueError("Unexpected cursor")
    if listing and body is not None:
        raise ValueError("Expected a specific Agent")
    if adapter is None:
        if listing:
            return {"items": []}
        raise PermissionError
    issuer = login.verifier.issuer
    workspace, owner = human["workspace_id"], human["sub"]
    try:
        candidates = dict(adapter.candidates(issuer, workspace, owner))
    except Exception:
        raise PermissionError from None

    def verify(agent):
        target = Binding(issuer, workspace, agent)
        verify_owner(target, issuer, human, adapter.live_userinfo)
        return target

    if listing:
        items = []
        for agent, label in candidates.items():
            try:
                verify(agent)
            except (PermissionError, ValueError):
                continue
            items.append(dict(agent=agent, name=label))
        return {"items": items}

    if key not in candidates:
        raise PermissionError
    target = verify(key)
    binding = issuer, workspace, key
    after = uuid_argument(params["after"][0], "after") if "after" in params else None
    with closing(catalog.connect()) as db, db:
        if body is None:
            db.execute("BEGIN")
        else:
            # Keep the proposed group's grants stable through confirmation.
            proposed = body.get("space") if isinstance(body, dict) else None
            catalog.begin_write(db, binding, *([proposed] if isinstance(proposed, str) else []))
        row = db.execute("""SELECT owner, revision, space FROM browser_team_sources
            WHERE issuer=? AND workspace=? AND agent=?""", binding).fetchone()
        revision = row["revision"] if row else 0
        # Never inherit a previous owner's choice or return their group name.
        transferred = bool(row and row["owner"] != owner)
        space = row["space"] if row and not transferred else None

        def group(space_id):
            hits = shared_grants(db, *binding, owner, space=space_id)["items"]
            return hits[0] if hits else None

        if body is not None:
            if (set(body) not in ({"revision", "source", "space"}, {"revision", "source", "space", "confirmation"})
                    or type(body["revision"]) is not int):
                raise ValueError("Invalid source selection")
            if body["revision"] != revision:
                raise PreviewChanged("Team source changed")
            if body["source"] == "native" and body["space"] is None:
                proposed = None
            elif body["source"] == "mars":
                proposed = group(uuid_argument(body["space"], "space"))
                if not proposed:
                    raise PermissionError
            else:
                raise ValueError("Choose an authorized group or native memory")
            try:
                restart = adapter.restart_required(target, body["source"], body["space"])
            except Exception:
                raise PermissionError from None
            if type(restart) is not bool:
                raise PermissionError
            preview = dict(agent=key, name=candidates[key], revision=revision, source=body["source"],
                           group=proposed, restart=restart)
            human_role = None
            if proposed:
                viewer = BrowserSpaces(catalog, issuer, human)
                human_role = viewer.require_space(db, proposed["space"])["role"]
            payload = json.dumps([issuer, workspace, owner, human_role, preview], sort_keys=True).encode()
            proof = hmac.digest(catalog.preview_key, payload, "sha256").hex()
            if "confirmation" not in body:
                return {**preview, "confirmation": proof}
            if body["confirmation"] != proof:
                raise PreviewChanged("Review the new team source")
            revision += 1
            space = body["space"]
            transferred = False
            db.execute("""INSERT INTO browser_team_sources VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(issuer, workspace, agent) DO UPDATE SET
                owner=excluded.owner, revision=excluded.revision, space=excluded.space""",
                       (*binding, owner, revision, space))

        page = shared_grants(db, *binding, owner, after=after)
        current = group(space) if space else None
        # A host receipt is evidence, never inferred from saving a preference.
        revoked = bool(space and not current)
        try:
            receipt = None if transferred or revoked else adapter.receipt(target, revision)
        except Exception:
            receipt = None
        status = source_status(target, "team", "mars" if space else "native", revision, receipt)
        return dict(**page, **status, agent=key, revision=revision, group=current, revoked=revoked)
