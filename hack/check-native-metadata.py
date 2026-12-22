#!/usr/bin/env python3
"""Gate: Volume carries Cinder's native metadata (the CMP's key=value tags) end to end.

Checks, from the rendered chart and the CRD oasgen-provider's own generator makes from it:

  1. the generated CRD has spec.volume.metadata, an object of string values (the create body);
  2. the RestDefinition declares an update verb, PUT /volumes/{volume_id}, whose request body in the
     OpenAPI document is exactly name, description and metadata (Cinder refuses any other key with a 400:
     cinder/api/schemas/volumes.py `update`), and whose response carries volume.metadata, so drift on
     metadata is observable;
  3. compareScope is `updatable`, so create-only fields (size, imageRef) never read as drift;
  4. the update's requestTransform (run with the real jq) sends only name, description and metadata, and
     never a create-only key;
  5. a model of rest-dynamic-controller's drift rule (internal/tools/comparison/comparison.go: only the
     CR's keys are compared, a key the remote lacks is skipped) reports drift when a remote VALUE differs
     from the spec, and none when it matches, so the update is reached with the spec's metadata. It also
     pins the known limit: a key removed or added out of band is not seen as drift.

SELF-TEST (negative control: the chart before this change). A mutant OpenAPI document without metadata
is rendered through the same generator and checks 1 and 2 must FAIL on it; a mutant RestDefinition
without the update verb must fail check 2. Otherwise the gate proves nothing.

Usage: hack/check-native-metadata.py <rendered-chart.yaml> <render-url>   (needs jq and pyyaml)
Exit 1 on any failure, or when the render holds no RestDefinition (a gate with no input must fail).
"""
import copy
import json
import re
import subprocess
import sys
import urllib.request

import yaml


def ref(doc, node):
    while "$ref" in node:
        node = doc["components"]["schemas"][node["$ref"].rsplit("/", 1)[1]]
    return node


def render_crd(rd, oas_text, url):
    req = json.dumps({"restDefinitions": [rd], "oas": {rd["spec"]["oasPath"]: oas_text}}).encode()
    request = urllib.request.Request(url, data=req, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as r:
        res = json.load(r)
    errs = [e for e in res.get("errors") or [] if e.get("severity") == "error"]
    crd = next((c for c in res.get("crds") or [] if c["spec"]["names"]["kind"] == rd["spec"]["resource"]["kind"]), None)
    return crd, errs


def crd_metadata(crd):
    if not crd:
        return None
    root = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]
    return root["properties"]["spec"]["properties"]["volume"]["properties"].get("metadata")


def metadata_ok(node):
    return bool(node) and node.get("type") == "object" and (node.get("additionalProperties") or {}).get("type") == "string"


def update_ok(rd, doc):
    verbs = {v["action"]: v for v in rd["spec"]["resource"]["verbsDescription"]}
    u = verbs.get("update")
    if not u or u["method"] != "PUT" or u["path"] != "/volumes/{volume_id}":
        return False
    op = doc["paths"].get("/volumes/{volume_id}", {}).get("put")
    if not op:
        return False
    body = ref(doc, op["requestBody"]["content"]["application/json"]["schema"])
    vol = ref(doc, body["properties"]["volume"])
    resp = ref(doc, op["responses"]["200"]["content"]["application/json"]["schema"])
    rvol = ref(doc, resp["properties"]["volume"])
    return set(vol["properties"]) == {"name", "description", "metadata"} and "metadata" in rvol["properties"]


def jq(expr, doc):
    r = subprocess.run(["jq", "-c", expr], input=json.dumps(doc), capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def compare_existing(cr, remote):
    """Model of Comparer.CompareExisting on rest-dynamic-controller 1.0.0 (measured with the real comparer):
    keys absent on either side ignored, maps by key (the CR's keys only) unless the remote object is empty,
    scalars by value."""
    for k, v in cr.items():
        if k not in remote:
            continue
        rv = remote[k]
        if isinstance(v, dict):
            if not isinstance(rv, dict) or (v and not rv) or not compare_existing(v, rv):
                return False  # (v and not rv): a remote object emptied of every key the CR names is drift
        elif v != rv:
            return False
    return True


def main(rendered, url):
    docs = [d for d in yaml.safe_load_all(open(rendered)) if d]
    rds = [d for d in docs if d.get("kind") == "RestDefinition"]
    if not rds:
        print("FAIL: no RestDefinition in %s -- nothing was checked" % rendered)
        return 1
    cms = {d["metadata"]["name"]: d for d in docs if d.get("kind") == "ConfigMap"}
    fails = []

    def check(desc, ok):
        print(("  ok   " if ok else "  FAIL ") + desc)
        if not ok:
            fails.append(desc)

    for rd in rds:
        m = re.fullmatch(r"configmap://([^/]+)/([^/]+)/(.+)", rd["spec"]["oasPath"])
        oas_text = cms[m.group(2)]["data"][m.group(3)]
        doc = yaml.safe_load(oas_text)
        res = rd["spec"]["resource"]
        verbs = {v["action"]: v for v in res["verbsDescription"]}
        print(res["kind"])

        crd, errs = render_crd(rd, oas_text, url)
        check("the generator renders the CRD without an error", crd is not None and not errs)
        check("generated CRD has spec.volume.metadata (object of strings)", metadata_ok(crd_metadata(crd)))
        check("update verb is PUT /volumes/{volume_id}, body is exactly name/description/metadata, response has metadata", update_ok(rd, doc))
        check("compareScope is updatable", res.get("compareScope") == "updatable")

        expr = verbs.get("update", {}).get("requestTransform", {}).get("inline", ".")
        spec = {"volume": {"size": 1, "name": "v", "imageRef": "i", "volume_type": "t", "availability_zone": "az",
                           "metadata": {"b": "2", "a": "1"}}}
        body = jq(expr, spec)
        check("update body sends only name and metadata of a full spec", body == {"volume": {"name": "v", "metadata": {"b": "2", "a": "1"}}})
        check("update body adds no metadata the CR does not set", "metadata" not in jq(expr, {"volume": {"size": 1, "name": "v"}})["volume"])

        print("  drift (model of the controller's comparison)")
        cr = {"volume": {"size": 1, "name": "v", "metadata": {"env": "prod", "team": "a"}}}
        remote = lambda md: {"volume": {"id": "1", "name": "v", "size": 1, "status": "available", "metadata": md}}
        check("remote metadata equals the spec -> no update", compare_existing(cr, remote({"team": "a", "env": "prod"})))
        check("remote value changed -> drift -> update", not compare_existing(cr, remote({"team": "a", "env": "dev"})))
        # KNOWN LIMIT, asserted so a change in the controller's rule shows up here (measured on
        # rest-dynamic-controller 1.0.0): a key the remote lacks is skipped by the comparison, so ONE key
        # deleted, or any key added, out of band is not seen as drift. Metadata emptied completely IS drift.
        # requirePresentFields cannot close it: its paths are static and metadata keys are the CR's data.
        # It is restored by the next update, which sends the whole map (Cinder replaces it).
        check("all metadata removed out of band IS drift", not compare_existing(cr, remote({})))
        check("known limit: remote key removed out of band is NOT seen as drift", compare_existing(cr, remote({"env": "prod"})))
        check("known limit: remote key added out of band is NOT seen as drift", compare_existing(cr, remote({"team": "a", "env": "prod", "x": "1"})))
        check("the update then carries the spec's metadata", jq(expr, cr)["volume"].get("metadata") == {"env": "prod", "team": "a"})

        print("  self-test (negative control: the chart before this change)")
        mut = copy.deepcopy(doc)
        for s in mut["components"]["schemas"].values():
            s.get("properties", {}).pop("metadata", None)
        mcrd, _ = render_crd(rd, yaml.safe_dump(mut), url)
        check("mutant OpenAPI without metadata FAILS: generated CRD has spec.volume.metadata", not metadata_ok(crd_metadata(mcrd)))
        mrd = copy.deepcopy(rd)
        mrd["spec"]["resource"]["verbsDescription"] = [v for v in mrd["spec"]["resource"]["verbsDescription"] if v["action"] != "update"]
        check("mutant RestDefinition without update FAILS: update verb check", not update_ok(mrd, doc))

    if fails:
        print("\n%d failure(s)" % len(fails))
        return 1
    print("\nall green")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
