#!/usr/bin/env python3
"""Fail if an update of a Volume could carry a field Cinder refuses, or an edit could be accepted and never reach Cinder.

1. The update body holds nothing but name, description and metadata: Cinder's schema for PUT /volumes/{id} has
   additionalProperties false (cinder/api/schemas/volumes.py `update`).
2. A RestDefinition whose create body has fields the update body lacks declares compareScope: updatable, or those
   fields read as drift that no update can fix.
3. The ValidatingAdmissionPolicy on the kind, with a binding that denies, guards exactly those create-only fields; and
   for every field of the update body it refuses removal and surrounding spaces.
4. Create, update and delete declare the same header parameters, and the get none: a verb without the request id
   makes calls that can't be found in OpenStack's records.
5. The policy and its binding, which belong to the whole cluster, have the release's namespace in their names: two
   namespaces may have a release of the same name.

The real chart is read, then each rule gets a planted fault that must be refused. Exit 1 on a fault, a plant that
passes, or nothing to check. Usage: validate-create-only-fields.py [chart]
"""
import copy
import re
import subprocess
import sys

import yaml

CINDER_UPDATE = {"name", "description", "metadata"}


def render(chart):
    proc = subprocess.run(["helm", "template", "release", chart, "--namespace", "openstack"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        sys.exit("FAIL: helm template %s failed, nothing was checked\n%s" % (chart, proc.stderr))
    return [d for d in yaml.safe_load_all(proc.stdout) if d]


def fields(oas, verb):
    """The properties of the `volume` envelope of one verb's request body."""
    body = oas["paths"][verb["path"]][verb["method"].lower()]["requestBody"]["content"]["application/json"]["schema"]

    def ref(node):
        while "$ref" in node:
            node = oas["components"]["schemas"][node["$ref"].rsplit("/", 1)[1]]
        return node

    return set(ref(ref(body)["properties"]["volume"])["properties"])


def headers(oas, verb):
    """The names of the header parameters of one verb."""
    path = oas["paths"][verb["path"]]
    params = path.get("parameters", []) + path[verb["method"].lower()].get("parameters", [])
    return {p["name"] for p in params if p.get("in") == "header"}


def faults(oas, rd, docs):
    res = rd["spec"]["resource"]
    verbs = {v["action"]: v for v in res["verbsDescription"]}
    if "update" not in verbs:
        return ["no update verb: a changed name or description never reaches Cinder"]
    created, updated = fields(oas, verbs["create"]), fields(oas, verbs["update"])
    out = []
    if updated - CINDER_UPDATE:
        out.append("the update body declares %s, which Cinder refuses" % sorted(updated - CINDER_UPDATE))
    sent = {a: headers(oas, v) for a, v in verbs.items()}
    if not sent["create"] or any(sent[a] != sent["create"] for a in ("update", "delete")) or sent["get"]:
        out.append("the request id isn't on create, update and delete alone: %s" % {a: sorted(h) for a, h in sent.items()})
    only = created - updated
    if only and res.get("compareScope") != "updatable":
        out.append("create-only %s but compareScope is not updatable" % sorted(only))
    lower = res["kind"].lower()
    plural = lower if lower.endswith("s") else lower + "s"
    denied = {b["spec"]["policyName"] for b in docs if b.get("kind") == "ValidatingAdmissionPolicyBinding"
              and "Deny" in b["spec"]["validationActions"]}
    for d in docs:
        if d.get("kind", "").startswith("ValidatingAdmissionPolicy") and not d["metadata"]["name"].startswith("openstack."):
            out.append("%s %s: its name doesn't say the namespace" % (d["kind"], d["metadata"]["name"]))
    rules = []
    for pol in (d for d in docs if d.get("kind") == "ValidatingAdmissionPolicy"):
        hit = any(rd["spec"]["resourceGroup"] in r["apiGroups"] and plural in r["resources"]
                  and {"CREATE", "UPDATE"} <= set(r["operations"])
                  for r in pol["spec"]["matchConstraints"]["resourceRules"])
        if hit and pol["metadata"]["name"] in denied:
            rules += [" ".join(v["expression"].split()) for v in pol["spec"]["validations"]]
    unchanged = {m[1] for e in rules
                 for m in re.finditer(r"variables\.before\['(\w+)'\] == variables\.after\['(\w+)'\]\)\)", e)
                 if m[1] == m[2]}
    if unchanged != only:
        out.append("create-only %s, but the policy keeps unchanged %s" % (sorted(only), sorted(unchanged)))
    for field in sorted(updated):
        if not any(e.endswith("|| '%s' in variables.after" % field) for e in rules):
            out.append("the policy does not refuse removing %s" % field)
        if not any("string(variables.after['%s']).matches(" % field in e for e in rules):
            out.append("the policy does not refuse surrounding spaces in %s" % field)
    return out


def main(chart):
    docs = render(chart)
    rds = [d for d in docs if d.get("kind") == "RestDefinition" and d["metadata"]["name"].endswith("-volume")]
    if len(rds) != 1:
        sys.exit("FAIL: expected one Volume RestDefinition, found %d: nothing was checked" % len(rds))
    rd = rds[0]
    _, _, rest = rd["spec"]["oasPath"].partition("://")
    _, cm, key = rest.split("/", 2)
    oas = yaml.safe_load(next(d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == cm)["data"][key])
    found = faults(oas, rd, docs)
    for f in found:
        print("FAIL  %s" % f)
    if found:
        return 1

    def planted(what, change):
        o, r, d = copy.deepcopy(oas), copy.deepcopy(rd), copy.deepcopy(docs)
        change(o, r, d)
        if not faults(o, r, d):
            sys.exit("FAIL self-test: %s was accepted" % what)
        print("ok    planted and refused: %s" % what)

    def drop(index):
        def change(o, r, d):
            for pol in d:
                if pol.get("kind") == "ValidatingAdmissionPolicy":
                    del pol["spec"]["validations"][index]
        return change

    planted("size in the update body",
            lambda o, r, d: o["components"]["schemas"]["VolumeUpdate"]["properties"].update(size={"type": "integer"}))
    planted("an update without the request id", lambda o, r, d: o["paths"]["/volumes/{volume_id}"]["put"].pop("parameters"))
    planted("a read with the request id", lambda o, r, d: o["paths"]["/volumes/{volume_id}"]["get"].update(
        parameters=copy.deepcopy(o["paths"]["/volumes/{volume_id}"]["put"]["parameters"])))
    planted("no compareScope", lambda o, r, d: r["spec"]["resource"].pop("compareScope"))
    planted("no update verb", lambda o, r, d: r["spec"]["resource"].update(
        verbsDescription=[v for v in r["spec"]["resource"]["verbsDescription"] if v["action"] != "update"]))
    planted("a policy named after the release alone", lambda o, r, d: [x["metadata"].update(name="release-volume-create-only")
            for x in d if x.get("kind") == "ValidatingAdmissionPolicy"])
    planted("no binding", lambda o, r, d: d.__setitem__(
        slice(None), [x for x in d if x.get("kind") != "ValidatingAdmissionPolicyBinding"]))
    count = len(next(d for d in docs if d.get("kind") == "ValidatingAdmissionPolicy")["spec"]["validations"])
    for i in range(count):
        planted("the policy without its rule %d" % i, drop(i))
    print("checked the Volume kind: update carries only what Cinder takes, %d policy rules" % count)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "chart"))
