"""Short-lived browser approval for a locally generated published-only device."""
from hashlib import sha256
import hmac
import re
from time import time
from uuid import UUID

from .revisions import Conflict

ROUTE = re.compile(r"/v1/published/([a-f0-9-]{36})/pairing")
TTL = 600


def fingerprint(space, token):
    return sha256(f"published-device:{space}:{token}".encode()).hexdigest()


def device_id(digest):
    return str(UUID(hex=digest[:32], version=4))


def signature(key, payload):
    return hmac.digest(key, b"published-pairing:" + payload.encode(), "sha256").hex()


def challenge(key, space, token):
    # No account lookup, server-side pending state or grant until signed-in approval.
    expires = int(time()) + TTL
    payload = f"G1.{space}.{expires}.{fingerprint(space, token)}"
    return {"code": payload + "." + signature(key, payload), "expires": expires}


def approve(db, key, space, subject, name, code):
    if not isinstance(code, str) or not re.fullmatch(
            r"G1\." + re.escape(space) + r"\.[0-9]{10}\.[a-f0-9]{64}\.[a-f0-9]{64}", code):
        raise ValueError("Check the group and device code")
    payload, mac = code.rsplit(".", 1)
    _, _, expiry, digest = payload.split(".")
    if not hmac.compare_digest(mac, signature(key, payload)) or int(expiry) <= time():
        raise Conflict("Pairing expired or changed. Start again on the device.")
    # Issuance and revocation already have durable audit rows. Use the same ID for
    # all challenges from this device key, even across service restarts.
    credential = device_id(digest)
    current = db.execute("""SELECT c.subject, c.token_digest, b.name FROM credentials c
        JOIN browser_personal_clients b ON b.credential=c.id
        WHERE c.id=? AND c.space=? AND c.role='published'""", (credential, space)).fetchone()
    result = {"space": space, "credential": credential, "role": "published", "name": name}
    if current and (current["subject"], current["token_digest"], current["name"]) == (subject, digest, name):
        return result, False
    if current or db.execute("""SELECT 1 FROM published_client_events
            WHERE space=? AND credential=? AND event='issued'""", (space, credential)).fetchone():
        raise Conflict("Device code already used. Start again on the device.")
    db.execute("""INSERT INTO credentials(id,token_digest,subject,space,role)
                  VALUES (?,?,?,?,'published')""", (credential, digest, subject, space))
    return result, True
