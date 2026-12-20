#!/usr/bin/env bash
# Resolve the supported configurations without creating any volumes, networks or services.
set -euo pipefail
cd "$(dirname "$0")"
export MARS_IMAGE=${MARS_IMAGE:-mars-staging:fixture}
export MARS_GRAPH_GROUPS=10000000-0000-4000-8000-000000000001
export MARS_PERSONAL_ACCOUNTS=10000000-0000-4000-8000-000000000001:10000000-0000-4000-8000-000000000002
for mode in registration hosted search clients search-clients postgres postgres-search-clients postgres-private postgres-private-tools postgres-graph postgres-graph-private postgres-graph-private-tools postgres-personal postgres-personal-clients postgres-personal-dm postgres-personal-writes postgres-graph-default-personal-dm; do
  files=(-f compose.yaml)
  if [[ "$mode" != registration ]]; then files+=(-f hosted.yaml); fi
  if [[ "$mode" == postgres* ]]; then files+=(-f postgres.yaml); fi
  if [[ "$mode" == *search* ]]; then files+=(-f search.yaml); fi
  if [[ "$mode" == *clients ]]; then files+=(-f clients.yaml); fi
  if [[ "$mode" == *personal* ]]; then files+=(-f personal-clients.yaml); fi
  if [[ "$mode" == *-writes ]]; then files+=(-f personal-writes.yaml); fi
  if [[ "$mode" == *default* ]]; then files+=(-f default-personal.yaml); fi
  if [[ "$mode" == *-dm ]]; then files+=(-f delegated-dm.yaml); fi
  if [[ "$mode" == *graph* ]]; then files+=(-f graph.yaml); fi
  if [[ "$mode" == *private* ]]; then files+=(-f private-trial.yaml); fi
  if [[ "$mode" == *-tools ]]; then files+=(-f private-tools.yaml); fi
  docker compose "${files[@]}" config --format json | python3 -c '
import json,os,sys
config=json.load(sys.stdin)
mode=sys.argv[1]
assert config["name"]=="mars-staging" and list(config["services"])==["mars"]
app=config["services"]["mars"]
assert app["read_only"] and app["user"]=="10001:10001" and not app.get("ports")
assert app["pull_policy"]=="never" and int(app["mem_limit"])==2**31 and float(app["cpus"])==2
assert "size=128m" in app["tmpfs"][0]
assert app["volumes"][0]["target"]=="/data" and app["volumes"][0]["source"]=="data"
assert not app["volumes"][0].get("read_only")
assert "mars" in app["networks"]["apps"]["aliases"]
for resource,name in [(config["networks"]["apps"],"coforge-staging-apps"),
                      (config["volumes"]["data"],"coforge-staging_mars_staging_data")]:
    assert resource["external"] and resource["name"]==name
env=app["environment"]
assert env["COFORGE_ISSUER"]=="https://staging.coforge.cn/oidc"
assert env["APP_ORIGIN"]=="https://mars-staging.coforge.cn"
assert env["COFORGE_CLIENT_ID"]=="mars-staging"
assert env["MARS_MODE"]==("registration" if mode=="registration" else "hosted")
assert env["MARS_SEARCH"]==("enabled" if "search" in mode else "disabled")
assert env.get("MARS_PUBLISHED_CLIENTS") == ("enabled" if mode.endswith("clients") else None)
assert env.get("MARS_PERSONAL_ACCOUNTS") == (os.environ["MARS_PERSONAL_ACCOUNTS"] if "personal" in mode else None)
assert env.get("MARS_PERSONAL_CLIENTS") == ("enabled" if "personal" in mode else None)
assert env.get("MARS_PERSONAL_WRITES") == ("enabled" if mode.endswith("-writes") else None)
required=[] if mode=="registration" else ["mars_client_secret"]
if "search" in mode: required.append("mars_search")
assert env.get("MARS_STORAGE","sqlite")==("postgres" if mode.startswith("postgres") else "sqlite")
if mode.startswith("postgres"): required.append("mars_postgres")
assert env.get("MARS_GRAPH_GROUPS") == (os.environ["MARS_GRAPH_GROUPS"] if "graph" in mode else None)
assert env.get("MARS_PRIVATE_TRIAL") == ("enabled" if "private" in mode else None)
assert env.get("MARS_PRIVATE_TOOLS") == ("enabled" if mode.endswith("-tools") else None)
assert env.get("MARS_DEFAULT_PERSONAL") == ("enabled" if "default" in mode else None)
assert env.get("MARS_DELEGATED_DM") == ("enabled" if mode.endswith("-dm") else None)
if mode.endswith("-dm"): required.append("mars_delegated_dm")
if "private" in mode: required.append("mars_private_trial")
assert sorted(s["source"] for s in app.get("secrets",[]))==sorted(required)
for key in required:
    assert config["secrets"][key]["file"].endswith("/secrets/"+key)
print(mode, "configuration passed")
' "$mode"
done
