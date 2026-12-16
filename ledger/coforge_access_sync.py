"""Refresh signed Agent access for an explicitly channel-bound MARS Space."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess
from time import sleep

from .coforge_identity import replace_channel_grants, reserve_channel_refresh, trusted_issuer
from .coforge_sync import MAX_RESPONSE, source_refusal
from .scoped import SpaceCatalog, uuid_argument

CHANNEL = re.compile(r"#[a-z0-9][a-z0-9_-]{0,31}")
CHANNEL_WITHDRAWN = {"NOT_FOUND", "ACCESS_DENIED", "FORBIDDEN"}


def source_roster(target, *, timeout=10):
    try:
        response = subprocess.run(["coforge", "channel", "members", "--target", target, "--json"],
                                  text=True, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise OSError("CoForge roster timed out") from None
    if response.returncode:
        reason, status = source_refusal(response)
        if reason in CHANNEL_WITHDRAWN or status in (403, 404):
            return None
        raise OSError("CoForge roster temporarily unavailable")
    if len(response.stdout.encode()) > MAX_RESPONSE:
        raise OSError("CoForge roster response was too large")
    return json.loads(response.stdout)


def roster_agents(roster, workspace, channel):
    if roster is None:
        return set()
    if (not isinstance(roster, dict) or roster.get("workspaceId") != workspace
            or roster.get("channelId") != channel or type(roster.get("archived")) is not bool
            or not isinstance(roster.get("agents"), list)):
        raise ValueError("CoForge response did not identify the configured channel")
    if roster["archived"]:
        return set()
    return {uuid_argument(agent["id"], "Agent roster ID") for agent in roster["agents"]}


def refresh(catalog, config, *, read_roster=source_roster):
    issuer = trusted_issuer(config["issuer"])
    workspace = uuid_argument(config["workspace"], "workspace")
    space = uuid_argument(config["space"], "Space")
    channel = uuid_argument(config["channel_id"], "channel")
    target = config["channel_target"]
    if not isinstance(target, str) or not CHANNEL.fullmatch(target):
        raise ValueError("Expected a named CoForge channel")
    seconds = config.get("lease_seconds", 60)
    if type(seconds) is not int or not 15 <= seconds <= 300:
        raise ValueError("Channel grant lease must be between 15 and 300 seconds")
    allowed = config.get("agents")
    if allowed is not None:
        if not isinstance(allowed, list):
            raise ValueError("Expected an Agent allowlist")
        allowed = {uuid_argument(agent, "approved Agent ID") for agent in allowed}
    with closing(catalog.connect()) as db, db:
        catalog.begin_write(db, space)
        generation = reserve_channel_refresh(db, issuer, workspace, space, channel)

    agents = roster_agents(read_roster(target), workspace, channel)
    with closing(catalog.connect()) as db, db:
        catalog.begin_write(db, space)
        result = replace_channel_grants(db, issuer, workspace, space, generation,
                                        agents if allowed is None else agents & allowed, seconds)
        if not result.get("superseded"):
            db.execute("""INSERT INTO coforge_live_rosters VALUES (?, ?)
                ON CONFLICT(space) DO UPDATE SET target=excluded.target""", (space, target))
    return result, seconds


def live_member(target, workspace, channel, agent):
    """A cached grant is only a ceiling. Never rely on it during a roster outage."""
    if not isinstance(target, str) or not CHANNEL.fullmatch(target):
        return False
    try:
        return agent in roster_agents(source_roster(target, timeout=3), workspace, channel)
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="MARS scoped catalog directory")
    parser.add_argument("--config", type=Path, required=True, help="Explicit CoForge channel binding")
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    catalog = SpaceCatalog(args.data)
    try:
        while True:
            try:
                result, lease = refresh(catalog, json.loads(args.config.read_text()))
                print(json.dumps(result), flush=True)
            except (OSError, sqlite3.DatabaseError, KeyError, TypeError, ValueError) as error:
                print(json.dumps({"failed": type(error).__name__}), flush=True)
                if not args.watch:
                    return 1
                lease = 30
            if not args.watch:
                return 0
            sleep(lease / 3)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
