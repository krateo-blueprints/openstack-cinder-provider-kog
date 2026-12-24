#!/usr/bin/env bash
# Measure the VolumeMetadataItem kind (one CR per metadata key) against a stateful stand-in of Cinder's
# per-key metadata API, on a cluster that already runs oasgen-provider. No cloud, no credential: the chart is
# installed with its auth-bridge off, and a Service with the auth-bridge's name points at
# hack/tag-standin/standin.py (byte-identical to openstack-neutron-operator-kog's), so the RestDefinition and its
# OpenAPI document are the chart's own.
#
# What it settles (each a numbered check; a check that cannot be made is VOID, never a pass):
#   1  the generated CRD carries spec.volume_id, spec.key and spec.value, and a changed key is refused
#   2  two keys created at the same moment on the same volume both arrive, with the body Cinder requires
#      ({"meta": {"<key>": "<value>"}}, exactly one key, equal to the path's: the stand-in answers 400 otherwise)
#   3  a foreign key set before the run is never changed or removed, and no whole-map call is made
#   4  a key removed by hand comes back, and a value changed by hand is put back (drift), within the resync
#   5  a value changed in the CR is updated in place
#   6  deleting a CR removes only its own key
#   7  a CR whose volume is already gone still finishes deleting (no hanging finalizer)
#
# Environment: KUBECONFIG (or the current context), NS (default krateo-system), OUT (results directory,
# default ./tag-standin-out), CHART (default chart), RELEASE (default cinder-tag-standin),
# RESYNC_BOUND (seconds to wait for a drift repair, default 300).
# Exit: 0 every check passed, 1 a check failed, 2 the measurement could not be made.
set -uo pipefail
export LC_ALL=C

NS=${NS:-krateo-system}
OUT=${OUT:-./tag-standin-out}
CHART=${CHART:-chart}
RELEASE=${RELEASE:-cinder-tag-standin}
RESYNC_BOUND=${RESYNC_BOUND:-300}
HERE=$(cd "$(dirname "$0")" && pwd)
GROUP=blockstorage.openstack.krateo.io
KIND=VolumeMetadataItem
PLURAL=volumemetadataitems
mkdir -p "$OUT"

pass=0; fail=0; BRIDGE=""; PORT=""
cleanup() {
  k get "$PLURAL.$GROUP" -o name 2>/dev/null | while read -r o; do
    k patch "$o" --type=merge -p '{"metadata":{"finalizers":null}}' >/dev/null 2>&1 || true
  done
  k delete "$PLURAL.$GROUP" --all --wait=false >/dev/null 2>&1 || true
  helm -n "$NS" uninstall "$RELEASE" >/dev/null 2>&1 || true
  k delete deploy/tag-standin cm/tag-standin secret/tag-standin-token --ignore-not-found >/dev/null 2>&1 || true
  [ -z "$BRIDGE" ] || k delete svc "$BRIDGE" --ignore-not-found >/dev/null 2>&1 || true
}
void() { echo "VOID: $*" | tee -a "$OUT/verdict.txt"; cleanup; exit 2; }
ok()   { echo "PASS $*" | tee -a "$OUT/verdict.txt"; pass=$((pass+1)); }
bad()  { echo "FAIL $*" | tee -a "$OUT/verdict.txt"; fail=$((fail+1)); }
k()    { kubectl -n "$NS" "$@"; }

# The Service must carry the auth-bridge's own name and port, so the OpenAPI document's server URL resolves to the
# stand-in. Both are read from the chart's own render, never typed here.
read -r BRIDGE PORT < <(helm template "$RELEASE" "$CHART" -n "$NS" --set authBridge.enabled=true 2>"$OUT/render.err" | python3 -c '
import sys, yaml
for d in yaml.safe_load_all(sys.stdin):
    if d and d.get("kind") == "Service" and d["metadata"]["name"].endswith("auth-bridge"):
        print(d["metadata"]["name"], d["spec"]["ports"][0]["port"]); break
')
[ -n "${BRIDGE:-}" ] && [ -n "${PORT:-}" ] || void "could not render the auth-bridge Service name and port from $CHART ($(head -c 600 "$OUT/render.err" 2>/dev/null))"

# ---- the stand-in -------------------------------------------------------------------------------------------
k create configmap tag-standin --from-file=standin.py="$HERE/standin.py" --dry-run=client -o yaml | k apply -f - >/dev/null \
  || void "could not create the stand-in ConfigMap"
cat <<EOF | k apply -f - >/dev/null || void "could not create the stand-in"
apiVersion: apps/v1
kind: Deployment
metadata: {name: tag-standin}
spec:
  replicas: 1
  selector: {matchLabels: {app: tag-standin}}
  template:
    metadata: {labels: {app: tag-standin}}
    spec:
      containers:
        - name: standin
          image: docker.io/library/python:3.13-alpine
          command: ["python3", "/s/standin.py"]
          env: [{name: PORT, value: "$PORT"}]
          ports: [{containerPort: $PORT}]
          readinessProbe: {httpGet: {path: /_state, port: $PORT}, periodSeconds: 2}
          volumeMounts: [{name: s, mountPath: /s}]
      volumes: [{name: s, configMap: {name: tag-standin}}]
---
apiVersion: v1
kind: Service
metadata: {name: $BRIDGE}
spec:
  selector: {app: tag-standin}
  ports: [{port: $PORT, targetPort: $PORT}]
EOF
k rollout status deploy/tag-standin --timeout=180s >/dev/null || void "the stand-in did not become ready"

si() { # si GET /_state  |  si POST /_seed '{"..."}'   (control endpoints, from inside the stand-in's own pod)
  k exec deploy/tag-standin -- python3 -c '
import sys, urllib.request
m, path = sys.argv[1], sys.argv[2]
data = sys.argv[3].encode() if m == "POST" else None
r = urllib.request.Request("http://127.0.0.1:%s%s" % (sys.argv[4], path), data=data, method=m,
                           headers={"Content-Type": "application/json"})
print(urllib.request.urlopen(r, timeout=10).read().decode())
' "$1" "$2" "${3:-}" "$PORT"
}
# meta_of <volume>: one "key=value" line per key, or "<absent>" when the volume does not exist
meta_of() { si GET /_state | python3 -c '
import json, sys
m = json.load(sys.stdin).get(sys.argv[1])
print("<absent>" if m is None else "\n".join("%s=%s" % kv for kv in sorted(m.items())))' "cinder/volumes/$1"; }
has_kv() { meta_of "$1" | grep -qxF -- "$2"; }
has_key() { meta_of "$1" | grep -q -- "^$2="; }
wait_until() { # wait_until <seconds> <description> <function...>: polls every 3s; the function runs in THIS shell
  local t=$1 d=$2; shift 2; local i=0
  while [ "$i" -lt "$t" ]; do "$@" && return 0; sleep 3; i=$((i+3)); done
  echo "  (waited ${t}s for: $d)"; return 1
}
both_new()    { has_kv vol-1 cost-center=cc-1042 && has_kv vol-1 owner=team-a; }
owner_back()  { has_kv vol-1 owner=team-a; }
cc_restored() { has_kv vol-1 cost-center=cc-1042; }
cc_updated()  { has_kv vol-1 cost-center=cc-2000; }

si POST /_seed '{"api":"cinder","type":"volumes","id":"vol-control","meta":{}}' >/dev/null || void "the stand-in refused a seed"
[ "$(meta_of vol-control)" = "" ] || void "the stand-in's control volume is not empty"

# ---- the chart, auth-bridge off, only this kind on ----------------------------------------------------------
set_off=()
for b in $(python3 -c 'import sys,yaml; print(" ".join(yaml.safe_load(open(sys.argv[1]))["restdefinitions"]))' "$CHART/values.yaml"); do
  [ "$b" = volume_metadata_item ] || set_off+=(--set "restdefinitions.$b.enabled=false")
done
[ "${#set_off[@]}" -gt 0 ] || void "read no other restdefinitions block from $CHART/values.yaml"
helm -n "$NS" upgrade --install "$RELEASE" "$CHART" --set authBridge.enabled=false \
  "${set_off[@]}" --wait --timeout 5m >"$OUT/helm.log" 2>&1 || void "helm install failed ($(tail -c 600 "$OUT/helm.log"))"
for i in $(seq 1 60); do kubectl get crd "$PLURAL.$GROUP" >/dev/null 2>&1 && break; sleep 5; done
kubectl wait --for=condition=Established "crd/$PLURAL.$GROUP" --timeout=180s >/dev/null 2>&1 \
  || void "the generated CRD $PLURAL.$GROUP never appeared"
kubectl get crd "$PLURAL.$GROUP" -o json > "$OUT/crd.json"
# The Configuration CRD is generated separately and can be served later than the kind's: wait for it too, or the
# apply below races it (run 51582854883: "Resource kind ...Configuration not found").
CFGCRD=$(echo "$KIND" | tr 'A-Z' 'a-z')configurations.$GROUP
for i in $(seq 1 60); do kubectl get crd "$CFGCRD" >/dev/null 2>&1 && break; sleep 5; done
kubectl wait --for=condition=Established "crd/$CFGCRD" --timeout=180s >/dev/null 2>&1 || void "the generated CRD $CFGCRD never appeared"
VER=$(python3 -c 'import json,sys; print([v["name"] for v in json.load(open(sys.argv[1]))["spec"]["versions"] if v.get("served")][0])' "$OUT/crd.json")

k create secret generic tag-standin-token --from-literal=token=stand-in-not-a-credential --dry-run=client -o yaml | k apply -f - >/dev/null
cfg() { cat <<EOF
apiVersion: $GROUP/v1alpha1
kind: ${KIND}Configuration
metadata: {name: tag-standin}
spec:
  authentication:
    bearer:
      tokenRef: {name: tag-standin-token, namespace: $NS, key: token}
EOF
}
cfg_ok=""
for i in 1 2 3 4 5 6; do  # Established can precede API discovery by a few seconds
  if cfg | k apply -f - >"$OUT/cfg.log" 2>&1; then cfg_ok=1; break; fi; sleep 5
done
[ -n "$cfg_ok" ] || void "could not create the ${KIND}Configuration ($(head -c 300 "$OUT/cfg.log"))"

itemcr() { # itemcr <name> <volume> <key> <value>
  cat <<EOF
apiVersion: $GROUP/$VER
kind: $KIND
metadata: {name: $1}
spec:
  configurationRef: {name: tag-standin, namespace: $NS}
  volume_id: $2
  key: "$3"
  value: "$4"
EOF
}

# ---- 1: the CRD ---------------------------------------------------------------------------------------------
python3 - "$OUT/crd.json" > "$OUT/crd-spec.txt" <<'PY'
import json, sys
crd = json.load(open(sys.argv[1]))
v = [v for v in crd["spec"]["versions"] if v.get("served")][0]
spec = v["schema"]["openAPIV3Schema"]["properties"]["spec"]["properties"]
for f in ("volume_id", "key", "value"):
    print(f, json.dumps(spec.get(f), sort_keys=True))
PY
if ! grep -q ' null$' "$OUT/crd-spec.txt"; then ok "1a spec.volume_id, spec.key and spec.value are in the CRD"
else bad "1a the generated spec lacks a field: $(tr '\n' ' ' < "$OUT/crd-spec.txt")"; fi

# ---- 2 and 3: two keys at the same moment, a foreign key beside them -------------------------------------
si POST /_seed '{"api":"cinder","type":"volumes","id":"vol-1","meta":{"team":"blue"}}' >/dev/null
{ itemcr m-cc vol-1 cost-center cc-1042; echo '---'; itemcr m-owner vol-1 owner team-a; } | k apply -f - >/dev/null \
  || void "could not create the two $KIND CRs"
if wait_until 180 "both keys on vol-1" both_new; then ok "2 two keys created at the same moment both arrive"
else bad "2 vol-1 metadata after 180s: $(meta_of vol-1 | tr '\n' ' ')"; fi
if k patch volumemetadataitem m-cc --type=merge -p '{"spec":{"key":"cost-centre"}}' >"$OUT/1b.log" 2>&1; then
  bad "1b changing spec.key was ADMITTED (the old key would be left behind)"
else ok "1b a changed spec.key is refused at admission"; fi

# 1c: names that would leave their own URL path segment are refused: the dot segments, a "/", a space, and a
#     volume id that is not letters, digits and "-" (an HTTP client resolves ".." and "x/.." would climb out).
refuse_n=0; admitted=""
for f in 'key=.' 'key=..' 'key=a/b' 'key=a b' 'volume_id=..' 'volume_id=x/..' 'volume_id=vol 1'; do
  fld=${f%%=*}; val=${f#*=}
  if itemcr probe-refuse vol-1 x y | python3 -c 'import sys,yaml; d=yaml.safe_load(sys.stdin); d["spec"][sys.argv[1]]=sys.argv[2]; print(yaml.safe_dump(d))' "$fld" "$val" \
     | k apply --dry-run=server -f - >>"$OUT/1c.log" 2>&1; then admitted="$admitted [$fld=$val]"; else refuse_n=$((refuse_n+1)); fi
done
if itemcr probe-refuse vol-1 cost-center cc-1042 | k apply --dry-run=server -f - >>"$OUT/1c.log" 2>&1; then
  if [ -z "$admitted" ]; then ok "1c all $refuse_n unsafe names are refused at admission, and the control is admitted"
  else bad "1c ADMITTED:$admitted"; fi
else void "1c the control CR is refused too, so the refusals above prove nothing (1c.log)"; fi

# ---- 4: drift, both kinds ---------------------------------------------------------------------------------
si POST /_untag '{"api":"cinder","type":"volumes","id":"vol-1","key":"owner"}' >/dev/null
if wait_until "$RESYNC_BOUND" "owner restored" owner_back; then ok "4a a key removed by hand is restored"
else bad "4a owner not restored within ${RESYNC_BOUND}s: $(meta_of vol-1 | tr '\n' ' ')"; fi
si POST /_set '{"api":"cinder","type":"volumes","id":"vol-1","key":"cost-center","value":"by-hand"}' >/dev/null
if wait_until "$RESYNC_BOUND" "cost-center put back" cc_restored; then ok "4b a value changed by hand is put back"
else bad "4b cost-center not put back within ${RESYNC_BOUND}s: $(meta_of vol-1 | tr '\n' ' ')"; fi

# ---- 5: a value change in the CR --------------------------------------------------------------------------
k patch volumemetadataitem m-cc --type=merge -p '{"spec":{"value":"cc-2000"}}' >/dev/null 2>&1 || bad "5 the value patch was refused"
if wait_until 180 "cost-center=cc-2000" cc_updated; then ok "5 a value changed in the CR is updated in place"
else bad "5 vol-1 metadata: $(meta_of vol-1 | tr '\n' ' ')"; fi

# ---- 6: deleting a CR removes only its own key --------------------------------------------------------------
k delete volumemetadataitem m-owner --timeout=180s >/dev/null 2>&1 || bad "6 deleting m-owner did not finish in 180s"
if ! has_key vol-1 owner && has_kv vol-1 cost-center=cc-2000 && has_kv vol-1 team=blue; then
  ok "6 deleting a CR removed only its own key"
else bad "6 vol-1 metadata after deleting m-owner: $(meta_of vol-1 | tr '\n' ' ')"; fi

# ---- 3: the foreign key, and no whole-map call ever ------------------------------------------------------
if has_kv vol-1 team=blue; then ok "3a the foreign key team=blue is untouched"; else bad "3a the foreign key team was changed or removed"; fi
si GET /_log > "$OUT/requests.json"
python3 - "$OUT/requests.json" > "$OUT/3b.txt" <<'PY'
import json, re, sys
log = json.load(open(sys.argv[1]))
whole = [r for r in log if re.search(r"/volumes/[^/]+/metadata$", r[1])]
foreign = [r for r in log if r[0] in ("PUT", "DELETE", "POST") and r[1].endswith("/metadata/team")]
bodies = [r for r in log if r[0] == "PUT"]
bad = [r for r in bodies if not (lambda b: isinstance(b, dict) and isinstance(b.get("meta"), dict) and list(b["meta"]) == [r[1].rsplit("/", 1)[1]])(json.loads(r[2] or "null"))]
print(len(log), len(whole), len(foreign), len(bodies), len(bad))
PY
read -r nreq nwhole nforeign nput nbad < "$OUT/3b.txt"
[ "${nreq:-0}" -gt 0 ] || void "the stand-in logged no request at all"
if [ "$nwhole" = 0 ] && [ "$nforeign" = 0 ]; then ok "3b $nreq requests, none on the whole map, none writing the foreign key"
else bad "3b whole-map calls: $nwhole, writes to the foreign key: $nforeign (see requests.json)"; fi
if [ "${nput:-0}" -gt 0 ] && [ "$nbad" = 0 ]; then ok "2b all $nput PUT bodies were {\"meta\": {<the path's key>: ...}}"
else bad "2b PUT bodies: $nput sent, $nbad not in Cinder's shape (see requests.json)"; fi

# ---- 7: the volume is gone, the CR must still delete ---------------------------------------------------
si POST /_drop '{"api":"cinder","type":"volumes","id":"vol-1"}' >/dev/null
if k delete volumemetadataitem m-cc --timeout=240s >"$OUT/7.log" 2>&1; then ok "7 a CR whose volume is gone finishes deleting"
else bad "7 deleting m-cc after its volume vanished hung for 240s"; fi

k get "$PLURAL" -o yaml > "$OUT/crs-at-end.yaml" 2>&1 || true
k get events --sort-by=.lastTimestamp > "$OUT/events.txt" 2>&1 || true
si GET /_log > "$OUT/requests-at-end.json" 2>/dev/null || true   # includes the calls check 7 caused
k get pods -o name | grep -i volumemetadataitem | while read -r p; do k logs "$p" --all-containers --tail=-1; done > "$OUT/controller.log" 2>&1 || true
cleanup
echo "passed $pass, failed $fail" | tee -a "$OUT/verdict.txt"
[ "$fail" = 0 ] || exit 1
exit 0
