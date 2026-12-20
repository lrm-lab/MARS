"""Agent-facing discovery for the optional MARS CoForge App."""
from urllib.parse import urlsplit

from .read_guidance import ANSWER, SEARCH

MANIFEST_PATH = "/.well-known/coforge-agent-manifest.json"
APP_PREFIX = "/coforge/actions"
TEXT = {"type": "string"}
ID = {**TEXT, "minLength": 36, "maxLength": 36}


def manifest(origin):
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.query
            or url.fragment or url.path not in ("", "/") or any(c.isspace() for c in origin)):
        raise ValueError("Expected the CoForge App public HTTPS origin")
    origin = origin.rstrip("/")
    specs = [
        ("spaces.list", "List the team Spaces available to this Agent.", "/spaces", {}, []),
        ("memory.search", "Search approved team memory in one permitted Space." + SEARCH, "/spaces/{space}/entries",
         {"space": ID, "q": {**TEXT, "maxLength": 400},
          "limit": {"type": "integer", "minimum": 1, "maximum": 50},
          "offset": {"type": "integer", "minimum": 0}}, ["space"]),
        ("memory.read", "Read a memory and its available provenance." + ANSWER +
         " Cite the returned citation URL and revision. Recheck changed references.",
         "/spaces/{space}/entries/{id}", {"space": ID, "id": ID,
                                           "revision": {"type": "integer", "minimum": 1}}, ["space", "id"]),
    ]
    actions = [
        {"name": name, "description": description, "effect": "read",
         "endpoint": {"method": "GET", "path": path}, "idempotency": "safe", "required_scopes": [],
         "input_schema": {"type": "object", "properties": fields, "required": required,
                          "additionalProperties": False}}
        for name, description, path, fields, required in specs
    ]
    return {"schema": "coforge-agent-manifest.v1", "name": "MARS Memory", "app_origin": origin,
            "execution": {"mode": "http_api", "base_url": origin + APP_PREFIX},
            "auth": {"type": "login_with_coforge"}, "actions": actions}
