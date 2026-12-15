#!/usr/bin/env bash
set -eu
image=${1:?Supply the local image name}
umask 077
tmp=$(mktemp -d)
vol=$(docker volume create)
id=''
stop_service() {
 if [ -n "$id" ];then docker rm -f "$id" >/dev/null;id='';fi
}
cleanup() {
 stop_service
 docker volume rm "$vol" >/dev/null
 rm -rf -- "$tmp"
}
trap cleanup EXIT
openssl rand -hex 32 > "$tmp/fixture"
chmod 0444 "$tmp/fixture"
for mode in registration hosted; do
 opt=()
 if [ "$mode" = hosted ]; then opt=(--mount "type=bind,source=$tmp/fixture,target=/run/secrets/mars_client_secret,readonly");fi
 id=$(docker run -d --read-only --cap-drop=ALL --security-opt=no-new-privileges -p 127.0.0.1::14244 --mount "type=volume,source=$vol,target=/data" "${opt[@]}" -e MARS_MODE="$mode" -e COFORGE_CLIENT_ID=mars-staging -e COFORGE_ISSUER=https://staging.example.test/oidc -e APP_ORIGIN=https://mars-staging.example.test "$image")
 port=$(docker port "$id" 14244/tcp | cut -d: -f2)
 for i in {1..20}; do if docker exec "$id" python hosted.py check >/dev/null 2>&1;then break;fi;sleep .4;done
 docker exec "$id" python hosted.py check
 python3 - "$mode" "$port" <<'PY'
from http.client import HTTPConnection
from urllib.parse import urlsplit,parse_qs
import sys,json
mode,port=sys.argv[1:]
def call(path,status):
 c=HTTPConnection('127.0.0.1',int(port),timeout=3)
 c.request('GET',path)
 r=c.getresponse()
 body=r.read()
 c.close()
 assert r.status in status, (path,r.status)
 return r,body
_,body=call('/.well-known/coforge-agent-manifest.json',[200])
m=json.loads(body)
assert m['app_origin']=='https://mars-staging.example.test'
assert len(m['actions'])==3
if mode=='registration':
 _,welcome=call('/',[200])
 assert '正在等待工作区注册' in welcome.decode()
 call('/coforge/portal.css',[200])
 for p in ['/coforge/session','/coforge/login','/v1/agent-shared-spaces','/coforge/actions/spaces']:
  call(p,[503])
else:
 for p in ['/','/coforge/portal.css','/coforge/portal.js']:call(p,[200])
 r,_=call('/coforge/login',[302])
 u=urlsplit(r.getheader('location'))
 q=parse_qs(u.query)
 assert u.hostname=='staging.example.test' and u.scheme=='https' and u.path=='/oidc/auth'
 assert q['client_id']==['mars-staging'] and q['redirect_uri']==['https://mars-staging.example.test/coforge/login/callback']
 assert q['code_challenge_method']==['S256']
 call('/v1/agent-shared-spaces',[401,403])
 call('/coforge/actions/spaces',[401,403])
 call('/v1/agent-private-space',[404])
print(mode, 'passed')
PY
 stop_service
done
