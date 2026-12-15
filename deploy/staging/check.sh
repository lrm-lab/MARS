#!/usr/bin/env bash
# Resolve the three configurations without creating any volumes, networks or services.
set -euo pipefail
cd "$(dirname "$0")"
export MARS_IMAGE=${MARS_IMAGE:-mars-staging:fixture}
files=(-f compose.yaml)
for mode in registration hosted search; do
  if [[ "$mode" != registration ]]; then files+=(-f "$mode.yaml"); fi
  docker compose "${files[@]}" config --format json | python3 -c '
import json,sys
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
assert env["MARS_SEARCH"]==("enabled" if mode=="search" else "disabled")
required=[] if mode=="registration" else ["mars_client_secret"]
if mode=="search": required.append("mars_search")
assert sorted(s["source"] for s in app.get("secrets",[]))==required
for key in required:
    assert config["secrets"][key]["file"].endswith("/secrets/"+key)
print(mode, "configuration passed")
' "$mode"
done
