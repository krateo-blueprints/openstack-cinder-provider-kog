#!/usr/bin/env python3
"""A pre-release never reaches the Marketplace index, and a release is never a pre-release version.

    hack/validate-prerelease-channel.py [repo-root]

Ported from krateo-blueprints/openstack-nova-operator-kog hack/validate-prerelease-channel.py (main at 48cb11f), which
was adapted from this repository's earlier version, itself adapted from krateo-blueprints/rook-ceph-blueprint at
2f4ce94. Adapted to this layout: the CompositionDefinition is compositiondefinition.yaml at the repository root and
carries only CHART_VERSION; examples/composition names a versioned apiVersion that is restamped; examples/bootable-volume
is staged as it is; lint.yaml is the one gate workflow, required on every commit; release-oci.yaml is the release.

prerelease.yaml publishes a commit's chart to GHCR at X.Y.Z-main.g<sha7>, with the stamped CompositionDefinition and
examples as a run artifact, so a live test (krateo-openstack-blueprint #308 run B) installs a commit through its
CompositionDefinition before any tag. That is safe only while these hold, and each is a one-line edit away from
breaking, so each is checked on every pull request:

  1. THE PRE-RELEASE CANNOT WRITE THE INDEX, A RELEASE OR A TAG. prerelease.yaml: triggered by workflow_dispatch only,
     with a required `ref` input; permissions exactly `contents: read` and `packages: write`, with no job-level
     override; EXACTLY ONE reusable-workflow call, to the shared release-oci pinned by a 40-hex commit, passing exactly
     ref, chart_version, index_channel `none`, oci_repo and a dry_run that is the literal true or false (never auto,
     never empty), and no secret; no secret but GITHUB_TOKEN anywhere; only the checkout (keeping no credential) and
     upload-artifact actions; no chart-push, helm push or login (release-oci is the one push path); no step that
     writes the index, pushes git, tags or creates a release. No workflow calls krateo-blueprints/charts
     publish-chart.yaml directly, and none but release-oci.yaml and prerelease.yaml calls the shared release-oci.
  2. IT PUBLISHES WHAT A RELEASE WOULD, AS A PRE-RELEASE, STAMPED AND AGREEING. The release-oci call is pinned at the
     SAME commit as release-oci.yaml's, and passes the same value for every input the release passes except those
     that make it a pre-release (chart_version, index_channel, dry_run, ref): the same package. The derive job resolves
     the ref ONCE (`git rev-parse` occurs exactly once in the file), derives its version from that SHA with
     hack/release-version.sh, checks the pre-release shape, requires the version's g<sha7> to be that SHA, and asks
     lint.yaml for a successful run on every commit (it runs on push to main and on pull requests, so nothing is
     exempt); the call passes that SHA as `ref`; the stage job refuses to proceed unless release-oci's `resolved_sha`
     output equals it, checks the pushed commit out BY SHA, stamps CHART_VERSION in a copy of the root
     compositiondefinition.yaml and asserts no CHART_VERSION, SOURCE_REF or APP_VERSION survived, restamps
     examples/composition to the served apiVersion and refuses any other composition.krateo.io apiVersion left there,
     copies examples/bootable-volume, checks that the CompositionDefinition serves exactly that, writes PRERELEASE.txt
     (DRY RUN form on a dry run, PRE-RELEASE form otherwise) and uploads an artifact named dryrun-<v> or prerelease-<v>.
     Each of those scripts is RUN here, not read.
  3. THE SHAPES ARE RIGHT. hack/release-version.sh `check` accepts and refuses a table of versions per channel; `derive`
     runs in a throwaway git repository: a commit on main gets -main.g<sha7>, one off it -dev.g<sha7>; the base comes
     from examples/composition; a base not newer than the newest tag is refused; a missing origin/main is refused,
     never taken for "dev". hack/release-preflight refuses a pre-release version for its shape, and accepts one only
     when ALLOW_PRERELEASE is exactly "true" (what the shared release-preflight step exports for index_channel none),
     never skipping the release checks for a plain version.
  4. THE CHECKS FIRE. The table runs against copies of release-version.sh with each pattern loosened, the hook cases
     against mutated copies of hack/release-preflight, and the workflow checks against mutated copies of
     prerelease.yaml; a mutation not caught fails the gate.

(The SHA pinning of every `uses:` is the shared pinned-uses check, over every workflow.)

Fails when PyYAML or git is missing, and when a file it needs is missing.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("FAILED MEASUREMENT: PyYAML unavailable, so nothing was read")
    sys.exit(2)

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
WF = os.path.join(ROOT, ".github", "workflows")
PRE = os.path.join(WF, "prerelease.yaml")
REL = os.path.join(WF, "release-oci.yaml")
RV = os.path.join(ROOT, "hack", "release-version.sh")
HOOK = os.path.join(ROOT, "hack", "release-preflight")
EXAMPLE_VERSIONS = os.path.join(ROOT, "hack", "validate-example-versions.py")
CD = os.path.join(ROOT, "compositiondefinition.yaml")
CHART = os.path.join(ROOT, "chart", "Chart.yaml")
PUBLISHER = "krateo-blueprints/charts/.github/workflows/publish-chart.yaml"
ALLOWED_ACTIONS = ("actions/checkout@", "actions/upload-artifact@")
RELEASE_OCI = "krateo-platformops/.github/.github/workflows/release-oci.yaml"
# The ONE reusable-workflow call this channel may make: the shared release-oci, pinned by a full commit.
RELEASE_OCI_CALL = re.compile(r"^krateo-platformops/\.github/\.github/workflows/release-oci\.yaml@[0-9a-f]{40}$")
# What it is called with, exactly. ref is the one resolved SHA; dry_run is the literal true/false, never auto or empty.
# No chart_root: release-oci.yaml passes none, and the pre-release must package what the release packages.
EXPECT_WITH = {
    "ref": "${{ needs.derive.outputs.sha40 }}",
    "chart_version": "${{ needs.derive.outputs.version }}",
    "index_channel": "none",
    "oci_repo": "oci://ghcr.io/krateo-blueprints/charts",
    "dry_run": "${{ inputs.dry_run && 'true' || 'false' }}",
}
# The inputs that make the call a pre-release rather than the release; every OTHER input must agree with release-oci.yaml.
PRERELEASE_ONLY = ("ref", "chart_version", "index_channel", "dry_run")
# Outside the one call: nothing that writes the index, git or a release, and no second push path (chart-push, helm push).
FORBIDDEN = ("publish-chart", "krateo-blueprints.github.io/charts", "gh-pages", "gh release", "git tag", "git push",
             "CHARTS_PUBLISH_TOKEN", "/releases/", "releases/download", "workflows/release-oci.yaml", "index_channel",
             "charts_publish_token", "/git/refs", "chart-push", "CHART_PUSH", "helm push", "helm registry login")
STAMP = 'sed "s/CHART_VERSION/${VERSION}/g" compositiondefinition.yaml > "dist/compositiondefinition-${name}.yaml"'
SURVIVORS = "for placeholder in CHART_VERSION SOURCE_REF APP_VERSION; do"
SURVIVOR_GREP = 'if grep -q "${placeholder}" "dist/compositiondefinition-${name}.yaml"; then'
RESTAMP = (r'sed -E "s#^apiVersion: composition\.krateo\.io/v[0-9]+-[0-9]+-[0-9]+[[:space:]]*\$#apiVersion: ${SERVED}#" '
           r'"$f" > "dist/examples/$(basename "$f")"')
EXAMPLE_SURVIVOR = 'grep -vxF "apiVersion: ${SERVED}" || true)'
BOOTABLE = "cp examples/bootable-volume/*.yaml dist/examples/"
NAME_LINE = "name=$(sed -n 's/^name:[[:space:]]*//p' chart/Chart.yaml | head -n1)"


def measurement_failed(msg):
    print("FAILED MEASUREMENT: " + msg)
    sys.exit(2)


for need in (PRE, REL, RV, HOOK, EXAMPLE_VERSIONS, CD, CHART):
    if not os.path.isfile(need):
        measurement_failed("%s is missing" % os.path.relpath(need, ROOT))
if shutil.which("git") is None:
    measurement_failed("git not on PATH, so derive cannot be run")
CHART_NAME = re.search(r"^name:\s*(\S+)", open(CHART).read(), re.M)
if CHART_NAME is None:
    measurement_failed("chart/Chart.yaml has no name:")
CHART_NAME = CHART_NAME.group(1)

failures = []


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from strings(k)
            yield from strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings(v)


def clean_env(**extra):
    """The environment a script runs in here: ALLOW_PRERELEASE never leaks in from the caller's."""
    env = {k: v for k, v in os.environ.items() if k != "ALLOW_PRERELEASE"}
    env.update(extra)
    return env


def release_call():
    """(uses, with) of release-oci.yaml's one call to the shared release-oci; the reference the pre-release must match."""
    rel = yaml.safe_load(open(REL).read()) or {}
    calls = [j for j in (rel.get("jobs") or {}).values() if str(j.get("uses") or "").startswith(RELEASE_OCI + "@")]
    if len(calls) != 1:
        measurement_failed("release-oci.yaml makes %d calls to %s; exactly one is the reference" % (len(calls), RELEASE_OCI))
    return str(calls[0]["uses"]), (calls[0].get("with") or {})


REL_USES, REL_WITH = release_call()


def gate_problems(script):
    """Run the gate step's own shell against a stub `gh` and report every case it answers wrongly.

    The stub answers the count of successful lint.yaml runs from the environment, so the shell logic is what is
    measured, not jq or the API. lint.yaml is required on EVERY commit: a PR head (-dev) or a main commit (-main) with no
    successful run must be refused, and each with one must pass. A main commit with no lint run passing would be an
    exemption this repository does not need (lint.yaml runs on push to main).
    """
    cases = [
        ("a PR head whose lint run failed", "0.2.2-dev.gabc1234", 0, False),
        ("a PR head with lint passing", "0.2.2-dev.gabc1234", 1, True),
        ("a main commit with no lint run at all", "0.2.2-main.gabc1234", 0, False),
        ("a main commit with lint passing", "0.2.2-main.gabc1234", 1, True),
    ]
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        stub = os.path.join(tmp, "gh")
        open(stub, "w").write('#!/bin/bash\ncase "$2" in\n  *workflows/lint.yaml/*) echo "$STUB_LINT" ;;\n'
                              '  *) echo "stub gh: unexpected $*" >&2; exit 9 ;;\nesac\n')
        os.chmod(stub, 0o755)
        for label, version, n, want_ok in cases:
            env = clean_env(PATH=tmp + os.pathsep + os.environ["PATH"], VERSION=version, SHA="abc",
                            GITHUB_REPOSITORY="o/r", STUB_LINT=str(n))
            r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            if (r.returncode == 0) != want_ok:
                out.append("the gate %s %s (rc %d)" % ("accepts" if r.returncode == 0 else "refuses", label, r.returncode))
            # The log must say what the gate required, the same for -main and -dev.
            said = "required: lint.yaml (on every commit"
            if want_ok and said not in r.stdout:
                out.append("the gate does not print %r for %s" % (said, label))
    return out


def stage_tree(tmp, version, cd_text=None, extra_example=None):
    shutil.copytree(os.path.join(ROOT, "examples"), os.path.join(tmp, "examples"))
    if extra_example is not None:
        open(os.path.join(tmp, "examples", "composition", "zz-control.yaml"), "w").write(extra_example)
    os.makedirs(os.path.join(tmp, "chart"))
    os.makedirs(os.path.join(tmp, "dist"))
    shutil.copy(CHART, os.path.join(tmp, "chart"))
    cd = cd_text if cd_text is not None else open(CD).read().replace("CHART_VERSION", version)
    open(os.path.join(tmp, "dist", "compositiondefinition-%s.yaml" % CHART_NAME), "w").write(cd)


def stage_problems(script):
    """Run the staging step against the real examples and CompositionDefinition, once as a dry run and once not.

    Line 1 of PRERELEASE.txt is what a consumer (openstack-as-a-service's preart()) matches EXACTLY. A dry run must not
    produce the PRE-RELEASE form there, nor an installable chart line, or a version that was never pushed passes the
    consumer's check; and a real run must produce exactly the PRE-RELEASE form. The staged composition examples must be
    served at SERVED and the bootable-volume examples must be there. Then two controls: an example whose apiVersion the
    restamp cannot match (a trailing comment) beside one it can, and a CompositionDefinition installing another version;
    the step must refuse both.
    """
    out = []
    version = "0.9.9-main.gabc1234"
    served = "composition.krateo.io/v0-9-9-main-gabc1234"
    real_first = "PRE-RELEASE %s. NOT A RELEASE, NOT IN THE MARKETPLACE." % version
    env = clean_env(VERSION=version, SERVED=served, SHA="abc", OCI_REPO="oci://x/charts",
                    GITHUB_SERVER_URL="https://github.com", GITHUB_REPOSITORY="o/r", GITHUB_RUN_ID="1")
    bootable = sorted(f for f in os.listdir(os.path.join(ROOT, "examples", "bootable-volume")) if f.endswith(".yaml"))
    compositions = sorted(f for f in os.listdir(os.path.join(ROOT, "examples", "composition")) if f.endswith(".yaml"))
    if not bootable or not compositions:
        return ["examples/bootable-volume or examples/composition holds no .yaml, so the staging cannot be measured"]
    for dry in ("true", "false"):
        with tempfile.TemporaryDirectory() as tmp:
            stage_tree(tmp, version)
            r = subprocess.run(["bash", "-c", script], cwd=tmp, env=dict(env, DRY_RUN=dry), capture_output=True, text=True)
            if r.returncode != 0:
                out.append("the staging step fails with dry_run=%s (rc %d: %s)" % (dry, r.returncode, (r.stdout + r.stderr)[-160:]))
                continue
            lines = open(os.path.join(tmp, "dist", "PRERELEASE.txt")).read().splitlines()
            if dry == "true":
                if lines[0] == real_first or not lines[0].startswith("DRY RUN %s." % version):
                    out.append("a dry run's PRERELEASE.txt line 1 is %r, which a consumer would accept as a pre-release" % lines[0])
                if any("--version" in l or l.startswith("chart: oci://") for l in lines):
                    out.append("a dry run's PRERELEASE.txt carries an installable chart line")
            else:
                if lines[0] != real_first:
                    out.append("a real run's PRERELEASE.txt line 1 is %r, want %r" % (lines[0], real_first))
                if not any(l == "chart: oci://x/charts/%s --version %s" % (CHART_NAME, version) for l in lines):
                    out.append("a real run's PRERELEASE.txt has no chart: oci://… --version line")
            for f in compositions:
                staged = os.path.join(tmp, "dist", "examples", f)
                body = open(staged).read() if os.path.isfile(staged) else ""
                if "apiVersion: %s" % served not in body.splitlines():
                    out.append("the staged examples/composition/%s is not served at %s" % (f, served))
            for f in bootable:
                if not os.path.isfile(os.path.join(tmp, "dist", "examples", f)):
                    out.append("examples/bootable-volume/%s is not staged" % f)
    # CONTROL: one document the restamp matches, one it cannot (a trailing comment). The survivor check must refuse.
    with tempfile.TemporaryDirectory() as tmp:
        stage_tree(tmp, version, extra_example="apiVersion: composition.krateo.io/v0-2-1\nkind: A\n---\n"
                                               "apiVersion: composition.krateo.io/v0-2-1 # not restamped\nkind: B\n")
        r = subprocess.run(["bash", "-c", script], cwd=tmp, env=dict(env, DRY_RUN="false"), capture_output=True, text=True)
        if r.returncode == 0:
            out.append("the staging step accepts an example that still names composition.krateo.io/v0-2-1")
    # CONTROL: a CompositionDefinition that installs another version must fail the agreement check.
    with tempfile.TemporaryDirectory() as tmp:
        stage_tree(tmp, version, cd_text=open(CD).read().replace("CHART_VERSION", "0.1.0"))
        r = subprocess.run(["bash", "-c", script], cwd=tmp, env=dict(env, DRY_RUN="false"), capture_output=True, text=True)
        if r.returncode == 0:
            out.append("the staging step accepts a CompositionDefinition that does not serve %s" % served)
    return out


def precondition_problems(script):
    """Run the ref-precondition step's shell in an empty directory and in one holding the script."""
    out = []
    with tempfile.TemporaryDirectory() as empty, tempfile.TemporaryDirectory() as full:
        os.makedirs(os.path.join(full, "hack"))
        open(os.path.join(full, "hack", "release-version.sh"), "w").write("#!/bin/bash\n")
        r = subprocess.run(["bash", "-c", script], cwd=empty, capture_output=True, text=True)
        if r.returncode != 1 or "predates the pre-release channel" not in r.stdout + r.stderr:
            out.append("the ref precondition does not refuse a ref without hack/release-version.sh with its message "
                       "(rc %d, not the 127 of the bare failure)" % r.returncode)
        r = subprocess.run(["bash", "-c", script], cwd=full, capture_output=True, text=True)
        if r.returncode != 0:
            out.append("the ref precondition refuses a ref that has hack/release-version.sh (rc %d)" % r.returncode)
    return out


def sha_assert_problems(script):
    """Run the stage job's resolved_sha comparison: equal passes; different, empty, or BOTH empty refuse.

    Both-empty is the case an `-z` guard exists for: two empty strings compare equal, and an unset output and an unset
    SHA must not read as agreement.
    """
    out = []
    sha = "a" * 40
    for label, have, resolved, want_ok in (("equal", sha, sha, True), ("different", sha, "b" * 40, False),
                                           ("empty", sha, "", False), ("both empty", "", "", False)):
        env = clean_env(SHA=have, RESOLVED_SHA=resolved, VERSION="0.2.2-dev.gaaaaaaa")
        r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
        if (r.returncode == 0) != want_ok:
            out.append("the resolved_sha assertion %s a %s resolved_sha (rc %d)" % (
                "accepts" if r.returncode == 0 else "refuses", label, r.returncode))
    return out


def stamp_problems(script):
    """Run the CompositionDefinition stamp against this tree's real CompositionDefinition: no placeholder may survive.

    Then controls, each of which must be REFUSED, or "no placeholder survived" is a sentence the script cannot fail: a
    sed that leaves CHART_VERSION in place; a CompositionDefinition that gained a SOURCE_REF, and one that gained an
    APP_VERSION (placeholders this stamp does not fill); and one that installs a literal other version.
    """
    out = []
    version = "0.2.2-dev.gabc1234"

    def run(cd_text, shim_sed=False):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "chart"))
            os.makedirs(os.path.join(tmp, "hack"))
            shutil.copy(CHART, os.path.join(tmp, "chart"))
            shutil.copy(RV, os.path.join(tmp, "hack", "release-version.sh"))
            open(os.path.join(tmp, "compositiondefinition.yaml"), "w").write(cd_text)
            env = clean_env(VERSION=version)
            if shim_sed:
                shim = os.path.join(tmp, "shim")
                os.makedirs(shim)
                open(os.path.join(shim, "sed"), "w").write(
                    '#!/bin/bash\ncase "$*" in *s/CHART_VERSION/*) cat "${@: -1}" ;; *) exec %s "$@" ;; esac\n'
                    % shutil.which("sed"))
                os.chmod(os.path.join(shim, "sed"), 0o755)
                env["PATH"] = shim + os.pathsep + env["PATH"]
            r = subprocess.run(["bash", "-c", script], cwd=tmp, env=env, capture_output=True, text=True)
            dst = os.path.join(tmp, "dist", "compositiondefinition-%s.yaml" % CHART_NAME)
            body = open(dst).read() if os.path.isfile(dst) else ""
            source = open(os.path.join(tmp, "compositiondefinition.yaml")).read()
            return r, body, source

    real = open(CD).read()
    r, body, source = run(real)
    if r.returncode != 0:
        return ["the CompositionDefinition stamp fails on this tree's real compositiondefinition.yaml (rc %d: %s)"
                % (r.returncode, (r.stdout + r.stderr)[-160:])]
    if not body:
        out.append("the stamp does not write dist/compositiondefinition-<chart name>.yaml")
    if any(p in body for p in ("CHART_VERSION", "SOURCE_REF", "APP_VERSION")):
        out.append("a version placeholder survives in the staged CompositionDefinition")
    if "    version: %s" % version not in body.splitlines():
        out.append("the staged CompositionDefinition does not install %s" % version)
    if source != real:
        out.append("the stamp edited the source compositiondefinition.yaml in place")
    controls = [
        ("a CompositionDefinition whose CHART_VERSION was NOT replaced", real, True),
        ("a CompositionDefinition carrying a SOURCE_REF it does not stamp", real + "# SOURCE_REF\n", False),
        ("a CompositionDefinition carrying an APP_VERSION it does not stamp", real + "# APP_VERSION\n", False),
        ("a CompositionDefinition that installs a literal 9.9.9", real.replace("CHART_VERSION", "9.9.9"), False),
    ]
    for label, text, shim in controls:
        r, _, _ = run(text, shim)
        if r.returncode == 0:
            out.append("the stamp accepts %s" % label)
    return out


def agreement_problems(call):
    """The pre-release call packages what release-oci.yaml's call packages: the same pin, the same other inputs."""
    out = []
    if str(call.get("uses")) != REL_USES:
        out.append("calls %s, but release-oci.yaml calls %s; the pin must be the same commit, so the pre-release "
                   "packages what the release would" % (call.get("uses"), REL_USES))
    w = call.get("with") or {}
    pre_rest = {k: str(v) for k, v in w.items() if k not in PRERELEASE_ONLY}
    rel_rest = {k: str(v) for k, v in REL_WITH.items() if k not in PRERELEASE_ONLY}
    if pre_rest != rel_rest:
        out.append("passes %s besides %s, but release-oci.yaml passes %s; every other input must agree" % (
            pre_rest, "/".join(PRERELEASE_ONLY), rel_rest))
    return out


def workflow_problems(text):
    """Every reason prerelease.yaml (as text) breaks parts 1 and 2. Empty: it holds."""
    out = []
    try:
        wf = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return ["does not parse: %s" % e]
    on = wf.get("on", wf.get(True))
    if not isinstance(on, dict) or set(on) != {"workflow_dispatch"}:
        out.append("triggers %s; only workflow_dispatch is allowed" % (sorted(on) if isinstance(on, dict) else on))
    else:
        ref = ((on.get("workflow_dispatch") or {}).get("inputs") or {}).get("ref") or {}
        if not ref.get("required"):
            out.append("has no required `ref` input")
    if wf.get("permissions") != {"contents": "read", "packages": "write"}:
        out.append("permissions %s, want exactly contents: read and packages: write" % wf.get("permissions"))
    jobs = wf.get("jobs") or {}
    if not jobs:
        out.append("has no job")
    for name, job in jobs.items():
        if "permissions" in job:
            out.append("job %s overrides permissions" % name)
    # ONE reusable-workflow call, and it is the shared release-oci, pinned by commit, with exactly these inputs. A
    # second call, a different workflow, an unpinned one, an indexed channel or an extra input each fails.
    calls = {n: j for n, j in jobs.items() if "uses" in j}
    if len(calls) != 1:
        out.append("makes %d reusable-workflow calls (%s); exactly one, to release-oci, is allowed" % (len(calls), sorted(calls)))
    for n, j in calls.items():
        if not RELEASE_OCI_CALL.match(str(j["uses"])):
            out.append("job %s calls %s; only release-oci.yaml pinned by a 40-hex commit is allowed" % (n, j["uses"]))
        w = j.get("with") or {}
        if set(w) != set(EXPECT_WITH):
            out.append("job %s passes inputs %s, want exactly %s" % (n, sorted(w), sorted(EXPECT_WITH)))
        for k, want in EXPECT_WITH.items():
            if k in w and str(w[k]).replace(" ", "") != want.replace(" ", ""):
                out.append("job %s passes %s: %r, want %r%s" % (n, k, w[k], want,
                           " (index_channel must be none: the index is never reached)" if k == "index_channel" else
                           " (dry_run must be exactly the literal true or false, never auto or empty)" if k == "dry_run" else ""))
        for extra in ("secrets", "permissions", "if", "steps"):
            if extra in j:
                out.append("job %s sets %s; the call takes no secret, widens nothing and is not conditional" % (n, extra))
        if "derive" not in ((j.get("needs") if isinstance(j.get("needs"), list) else [j.get("needs")])):
            out.append("job %s does not need derive, so it could push before the gate and the derivation" % n)
        out.extend("job %s %s" % (n, p) for p in agreement_problems(j))
    rest = {n: j for n, j in jobs.items() if n not in calls}
    for s in strings({"on": on, "jobs": rest}):
        for m in re.finditer(r"secrets\.([A-Za-z0-9_]+)", s):
            if m.group(1) != "GITHUB_TOKEN":
                out.append("references secrets.%s; only GITHUB_TOKEN is allowed" % m.group(1))
        for f in FORBIDDEN:
            if f in s:
                out.append("contains %r, which writes the index, git or a release, or is a second push path" % f)
    for s in strings({n: j for n, j in calls.items()}):
        for m in re.finditer(r"secrets\.([A-Za-z0-9_]+)", s):
            out.append("the release-oci call references secrets.%s; it is passed none" % m.group(1))
    steps = [st for job in rest.values() for st in job.get("steps") or []]
    for st in steps:
        u = str(st.get("uses") or "")
        if u.startswith("actions/checkout@") and (st.get("with") or {}).get("persist-credentials") is not False:
            out.append("checks out with persist-credentials not false, leaving a token in .git for a later step")
        if u and not u.startswith(ALLOWED_ACTIONS):
            out.append("uses %s; only checkout and upload-artifact are allowed" % u)
        if "if" in st and "dry_run" in str(st["if"]):
            out.append("a step is skipped by dry_run; release-oci alone decides whether anything is pushed")
    runs = [str(st.get("run") or "") for st in steps]
    # --- the derive job --------------------------------------------------------------------------------------------
    derive_job = rest.get("derive") or {}
    dsteps = derive_job.get("steps") or []
    derive = [i for i, r in enumerate(runs) if "hack/release-version.sh derive" in r]
    if not derive:
        out.append("never derives its version with hack/release-version.sh derive")
    for i in derive:
        r = runs[i]
        if "check prerelease" not in r or r.index("check prerelease") < r.index("release-version.sh derive"):
            out.append("the derive step does not check the pre-release shape of what it derived")
        if 'derive "$sha"' not in r:
            out.append("the derive step derives from something other than the one resolved $sha")
        if '*".g${sha:0:7}")' not in r:
            out.append("the derive step does not require the version's g<sha7> to be the resolved commit")
        if 'echo "sha40=${sha}"' not in r or 'echo "version=${version}"' not in r:
            out.append("the derive step does not output sha40 and version")
        if str((steps[i].get("env") or {}).get("DRY_RUN")).replace(" ", "") != "${{inputs.dry_run}}" \
                or 'artifact="dryrun-${version}"' not in r or 'artifact="prerelease-${version}"' not in r \
                or 'echo "artifact=${artifact}"' not in r:
            out.append("the derive step does not carry inputs.dry_run into the artifact name (dryrun-<v> vs prerelease-<v>)")
    resolutions = sum(r.count("git rev-parse") for r in runs)
    if resolutions != 1:
        out.append("resolves a ref %d times (git rev-parse); it must be exactly once, so the label and the bytes cannot differ" % resolutions)
    pre = [i for i, r in enumerate(runs) if "predates the pre-release channel" in r]
    if not pre:
        out.append("never refuses a ref without the channel scripts with a message (it would die with exit 127)")
    else:
        if derive and min(pre) > min(derive):
            out.append("requires the channel scripts after it has already run them")
        for i in pre:
            out.extend(precondition_problems(runs[i]))
    gate = [i for i, r in enumerate(runs) if "need=(lint.yaml)" in r and "workflows/${wf}/runs" in r
            and 'conclusion == "success"' in r and '-eq 0' in r]
    if not gate:
        out.append("never requires a successful lint.yaml run on the commit")
    for i in gate:
        out.extend(gate_problems(runs[i]))
        if i >= len(dsteps) and derive_job:
            out.append("the gate is not in the derive job, which the publish job needs")
    # --- the stage job ----------------------------------------------------------------------------------------------
    stage_job = rest.get("stage") or {}
    need = stage_job.get("needs")
    if not isinstance(need, list) or set(need) != {"derive", "publish"}:
        out.append("the stage job must need exactly derive and publish, so it runs after the push and reads both")
    senv = stage_job.get("env") or {}
    for k, want in (("RESOLVED_SHA", "${{needs.publish.outputs.resolved_sha}}"), ("SHA", "${{needs.derive.outputs.sha40}}"),
                    ("VERSION", "${{needs.derive.outputs.version}}"), ("ARTIFACT", "${{needs.derive.outputs.artifact}}"),
                    ("DRY_RUN", "${{inputs.dry_run}}")):
        if str(senv.get(k)).replace(" ", "") != want:
            out.append("the stage job's %s is %r, want %s" % (k, senv.get(k), want))
    ssteps = stage_job.get("steps") or []
    sres = [i for i, s in enumerate(ssteps) if '"${RESOLVED_SHA}" != "${SHA}"' in str(s.get("run") or "")]
    if not sres:
        out.append("never asserts that release-oci's resolved_sha equals the commit the version was derived from")
    else:
        for i in sres:
            out.extend(sha_assert_problems(str(ssteps[i]["run"])))
        first_use = [i for i, s in enumerate(ssteps) if "dist/" in str(s.get("run") or "") or "upload-artifact" in str(s.get("uses") or "")]
        if first_use and min(first_use) < min(sres):
            out.append("stages or attaches something before asserting resolved_sha")
    sck = [s for s in ssteps if str(s.get("uses") or "").startswith("actions/checkout@")]
    if not sck or any(str((s.get("with") or {}).get("ref")).replace(" ", "") != "${{needs.derive.outputs.sha40}}" for s in sck):
        out.append("the stage job does not check out the pushed commit by its SHA (needs.derive.outputs.sha40)")
    dck = [s for s in dsteps if str(s.get("uses") or "").startswith("actions/checkout@")]
    if not dck or any(str((s.get("with") or {}).get("ref")).replace(" ", "") != "${{github.event.inputs.ref}}" for s in dck):
        out.append("the derive job does not check out the requested ref")
    # --- stamping ----------------------------------------------------------------------------------------------------
    stamps = [i for i, r in enumerate(runs) if STAMP in r]
    if not stamps:
        out.append("never stamps CHART_VERSION into dist/compositiondefinition-${name}.yaml from the root compositiondefinition.yaml")
    for i in stamps:
        r = runs[i]
        if SURVIVORS not in r or SURVIVOR_GREP not in r:
            out.append("the stamp does not assert that no CHART_VERSION, SOURCE_REF or APP_VERSION survived")
        if "check prerelease" not in r:
            out.append("the stamp does not check the pre-release shape before writing anything")
        out.extend(stamp_problems(r))
    # --- the examples, agreement, the consumer file --------------------------------------------------------------------
    restamp = [i for i, r in enumerate(runs) if "examples/composition/*.yaml" in r and RESTAMP in r]
    survivor = [i for i, r in enumerate(runs) if EXAMPLE_SURVIVOR in r]
    bootable = [i for i, r in enumerate(runs) if BOOTABLE in r]
    agree = [i for i, r in enumerate(runs) if 'composition.krateo.io/v${cd_version//./-}" = "${SERVED}"' in r]
    if not restamp:
        out.append("never restamps examples/composition to the served apiVersion ${SERVED}")
    if not survivor:
        out.append("never refuses a staged example that still names another composition.krateo.io apiVersion")
    if not bootable:
        out.append("never stages examples/bootable-volume")
    if not agree:
        out.append("never checks that the stamped CompositionDefinition's version serves ${SERVED}")
    derived = [i for i, r in enumerate(runs) if NAME_LINE in r]
    for i, r in enumerate(runs):
        if re.search(r"^\s*name=[A-Za-z]", r, re.M):
            out.append("step %d hard-codes the chart name; it must be read from chart/Chart.yaml" % i)
        if "${name}" in r and (i not in derived or '[ -n "${name}" ]' not in r):
            out.append("step %d uses ${name} without deriving it from chart/Chart.yaml and asserting it is non-empty" % i)
    uploads = [i for i, st in enumerate(steps) if str(st.get("uses", "")).startswith("actions/upload-artifact@")]
    if not uploads:
        out.append("uploads no artifact, so the stamped CompositionDefinition and examples are nowhere")
    elif (restamp + agree + survivor + bootable + stamps) and max(restamp + agree + survivor + bootable + stamps) > min(uploads):
        out.append("uploads the artifact before the examples are restamped and checked")
    for i in uploads:
        if str((steps[i].get("with") or {}).get("name")).replace(" ", "") != "${{env.ARTIFACT}}":
            out.append("the artifact is not named by ${{ env.ARTIFACT }}, so a dry run's is not distinguishable by name")
    # The input: boolean, default true.
    inp = (((on.get("workflow_dispatch") or {}).get("inputs") or {}).get("dry_run") or {}) if isinstance(on, dict) else {}
    if inp.get("default") is not True or inp.get("type") != "boolean":
        out.append("dry_run input must be a boolean defaulting to true, got %s" % inp)
    stages = [i for i, r in enumerate(runs) if "dist/PRERELEASE.txt" in r]
    if not stages:
        out.append("never writes dist/PRERELEASE.txt")
    for i in stages:
        out.extend(stage_problems(runs[i]))
    return out


# --- 1 and 2 -------------------------------------------------------------------------------------------------------
pre_text = open(PRE).read()
for p in workflow_problems(pre_text):
    failures.append("1/2: prerelease.yaml " + p)
for fn in sorted(os.listdir(WF)):
    if not fn.endswith((".yaml", ".yml")):
        continue
    text = open(os.path.join(WF, fn)).read()
    if PUBLISHER in text:
        failures.append("1: %s calls %s; no workflow here may call it directly (the shared release-oci does, from "
                        "release-oci.yaml)" % (fn, PUBLISHER))
    # release-oci.yaml (releases) and prerelease.yaml (pre-releases, index_channel none, checked in workflow_problems)
    # are the only callers of the shared release-oci.
    if fn not in ("release-oci.yaml", "prerelease.yaml") and RELEASE_OCI in text:
        failures.append("1: %s calls %s; only release-oci.yaml and prerelease.yaml may" % (fn, RELEASE_OCI))

# The chart name is READ, so renaming the chart must rename the artifact: run the workflow's own derivation line
# against a Chart.yaml whose name is not ours.
_line = next((l.strip() for l in pre_text.splitlines() if l.strip() == NAME_LINE), None)
if _line is None:
    failures.append("2: no chart-name derivation line in prerelease.yaml to run")
else:
    with tempfile.TemporaryDirectory() as _tmp:
        os.makedirs(os.path.join(_tmp, "chart"))
        for _nm in ("renamed-chart-x", "another-one"):
            open(os.path.join(_tmp, "chart", "Chart.yaml"), "w").write("apiVersion: v2\nname: %s\nversion: 1\n" % _nm)
            _r = subprocess.run(["bash", "-c", _line + '\nprintf "%s" "$name"'], cwd=_tmp, capture_output=True, text=True)
            if _r.stdout != _nm:
                failures.append("2: the derived chart name is %r after Chart.yaml's name became %r" % (_r.stdout, _nm))

# --- 3 -------------------------------------------------------------------------------------------------------------
TABLE = [
    ("release", "0.1.0", True), ("release", "10.20.30", True),
    ("release", "0.1.0-main.gabc1234", False), ("release", "v0.1.0", False), ("release", "0.1", False),
    ("release", "01.1.0", False), ("release", "0.1.0 ", False),
    ("prerelease", "0.1.0-main.gabc1234", True), ("prerelease", "0.1.0-dev.g0123456", True),
    ("prerelease", "0.1.0", False), ("prerelease", "0.1.0-main.abc1234", False),
    ("prerelease", "0.1.0-main.gabc123", False), ("prerelease", "0.1.0-main.gabc12345", False),
    ("prerelease", "0.1.0-feature.gabc1234", False), ("prerelease", "0.1.0-main.gABC1234", False),
    ("prerelease", "v0.1.0-main.gabc1234", False), ("prerelease", "0.1.0-main.gabc1234x", False),
]


def table_misses(script):
    miss = []
    for channel, version, ok in TABLE:
        r = subprocess.run(["bash", script, "check", channel, version], capture_output=True, text=True)
        if (r.returncode == 0) != ok:
            miss.append("check %s %r %s" % (channel, version, "refused" if ok else "accepted"))
    return miss


for m in table_misses(RV):
    failures.append("3: hack/release-version.sh " + m)


def git(cwd, *a):
    return subprocess.run(["git", "-c", "user.name=gate", "-c", "user.email=gate@example.invalid", *a], cwd=cwd,
                          capture_output=True, text=True, check=True).stdout.strip()


def derive_cases():
    """[(label, rc, stdout, stderr)] of derive in a throwaway repository with this tree's examples and CD."""
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "r")
        os.makedirs(os.path.join(repo, "hack"))
        shutil.copy(RV, os.path.join(repo, "hack", "release-version.sh"))
        shutil.copytree(os.path.join(ROOT, "examples"), os.path.join(repo, "examples"))
        shutil.copy(CD, repo)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "one")
        main_sha = git(repo, "rev-parse", "HEAD")

        def run(*a):
            r = subprocess.run(["bash", "hack/release-version.sh", "derive", *a], cwd=repo, capture_output=True, text=True)
            return r.returncode, r.stdout.strip(), r.stderr.strip()

        out.append(("no origin/main", *run(main_sha)))
        git(repo, "update-ref", "refs/remotes/origin/main", main_sha)
        out.append(("on main", *run(main_sha)))
        git(repo, "checkout", "-q", "-b", "topic")
        open(os.path.join(repo, "x"), "w").write("x")
        git(repo, "add", "x")
        git(repo, "commit", "-q", "-m", "two")
        out.append(("off main", *run(git(repo, "rev-parse", "HEAD"))))
        out.append(("explicit base", *run(main_sha, "99.0.0")))
        served = re.search(r"composition\.krateo\.io/v(\d+)-(\d+)-(\d+)",
                           open(sorted(os.path.join(repo, "examples", "composition", f) for f in
                                       os.listdir(os.path.join(repo, "examples", "composition")) if f.endswith(".yaml"))[0]
                                ).read())
        base = ".".join(served.groups())
        git(repo, "tag", base, main_sha)
        out.append(("base already tagged", *run(main_sha)))
        out.append(("base older than a tag", *run(main_sha, "0.0.1")))
        return main_sha, base, out


main_sha, base, cases = derive_cases()
want = {
    "no origin/main": (False, None),
    "on main": (True, "%s-main.g%s" % (base, main_sha[:7])),
    "off main": (True, r"%s-dev\.g[0-9a-f]{7}" % re.escape(base)),
    "explicit base": (True, "99.0.0-main.g%s" % main_sha[:7]),
    "base already tagged": (False, None),
    "base older than a tag": (False, None),
}
for label, rc, outp, err in cases:
    ok, pattern = want[label]
    if ok and (rc != 0 or not re.fullmatch(pattern if label == "off main" else re.escape(pattern), outp)):
        failures.append("3: derive (%s) gives %r (rc %d, %s), want %s" % (label, outp, rc, err[-120:], pattern))
    if not ok and rc == 0:
        failures.append("3: derive (%s) succeeds with %r; it must refuse" % (label, outp))


_pre_v = "%s-main.gabc1234" % base
HOOK_CASES = [
    ("a pre-release with ALLOW_PRERELEASE unset", _pre_v, None, False, "must be plain X.Y.Z"),
    ("a pre-release with ALLOW_PRERELEASE=false", _pre_v, "false", False, "must be plain X.Y.Z"),
    ("a pre-release with ALLOW_PRERELEASE=1", _pre_v, "1", False, "must be plain X.Y.Z"),
    ("a pre-release with ALLOW_PRERELEASE=true", _pre_v, "true", True, None),
    ("a -dev pre-release with ALLOW_PRERELEASE=true", "%s-dev.g0123456" % base, "true", True, None),
    ("another pre-release shape with ALLOW_PRERELEASE=true", "%s-rc.1" % base, "true", False, None),
    ("the release the examples name", base, None, True, None),
    ("the release the examples name, ALLOW_PRERELEASE=true", base, "true", True, None),
    ("a release the examples do not name", "99.0.0", None, False, None),
    ("a release the examples do not name, ALLOW_PRERELEASE=true", "99.0.0", "true", False, None),
]


def hook_problems(hook_text):
    """Run hack/release-preflight (as text) in a copy of this tree, and report every case it answers wrongly.

    The shared release-preflight step runs the hook with ALLOW_PRERELEASE in its environment: "true" exactly for
    release-oci's index_channel none. A pre-release is accepted ONLY then, and only of the pre-release shape; with it
    unset, "false" or any other spelling a pre-release is refused FOR ITS SHAPE; and a plain version still takes the
    release checks (the examples must name it) whatever ALLOW_PRERELEASE says.
    """
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "hack"))
        hook = os.path.join(tmp, "hack", "release-preflight")
        open(hook, "w").write(hook_text)
        os.chmod(hook, 0o755)
        shutil.copy(RV, os.path.join(tmp, "hack", "release-version.sh"))
        shutil.copy(EXAMPLE_VERSIONS, os.path.join(tmp, "hack", "validate-example-versions.py"))
        shutil.copytree(os.path.join(ROOT, "examples"), os.path.join(tmp, "examples"))
        for label, version, allow, want_ok, said in HOOK_CASES:
            env = clean_env(PYTHONDONTWRITEBYTECODE="1")
            if allow is not None:
                env["ALLOW_PRERELEASE"] = allow
            r = subprocess.run([hook, version], cwd=tmp, env=env, capture_output=True, text=True)
            if (r.returncode == 0) != want_ok:
                out.append("%s %s (rc %d)" % ("accepts" if r.returncode == 0 else "refuses", label, r.returncode))
            elif said and said not in r.stdout + r.stderr:
                out.append("refuses %s, but not for its shape (no %r)" % (label, said))
    return out


hook_text = open(HOOK).read()
for p in hook_problems(hook_text):
    failures.append("3: hack/release-preflight " + p)

# --- 4 -------------------------------------------------------------------------------------------------------------
LOOSEN = [
    ("PRERELEASE_RE end anchor", r'-(main|dev)\.g[0-9a-f]{7}\$"', r'-(main|dev)\.g[0-9a-f]{7}"'),
    ("any pre-release label", "(main|dev)", "[a-z]+"),
    ("any sha length", "g[0-9a-f]{7}", "g[0-9a-f]+"),
    ("RELEASE_RE end anchor", 'RELEASE_RE="^${CORE}\\$"', 'RELEASE_RE="^${CORE}"'),
    ("leading zeros", "(0|[1-9][0-9]*)", "[0-9]+"),
]
src = open(RV).read()
with tempfile.TemporaryDirectory() as tmp:
    for label, a, b in LOOSEN:
        if a not in src:
            failures.append("4: cannot loosen %s: %r is not in hack/release-version.sh" % (label, a))
            continue
        p = os.path.join(tmp, "rv.sh")
        open(p, "w").write(src.replace(a, b))
        if not table_misses(p):
            failures.append("4: the table does not notice hack/release-version.sh with %s loosened" % label)

HOOK_GUARD = '[ "${ALLOW_PRERELEASE:-false}" = "true" ] && '
HOOK_SHAPE = 'bash hack/release-version.sh check prerelease "$1" 2>/dev/null'
HOOK_MUTATE = [
    ("the ALLOW_PRERELEASE guard removed", HOOK_GUARD, ""),
    ("ALLOW_PRERELEASE defaulting to true", "${ALLOW_PRERELEASE:-false}", "${ALLOW_PRERELEASE:-true}"),
    ("any ALLOW_PRERELEASE accepted", '[ "${ALLOW_PRERELEASE:-false}" = "true" ]', '[ -n "${ALLOW_PRERELEASE:-}" ]'),
    ("the pre-release shape check removed", HOOK_SHAPE, "true"),
    ("the release shape check removed", 'bash hack/release-version.sh check release "$1"\n', ""),
    ("the examples check removed", 'python3 hack/validate-example-versions.py "$1" examples\n', ""),
    ("the examples check skipped for every ALLOW_PRERELEASE=true run", HOOK_GUARD + HOOK_SHAPE, '[ "${ALLOW_PRERELEASE:-false}" = "true" ]'),
]
hook_caught = 0
for label, a, b in HOOK_MUTATE:
    if a not in hook_text:
        failures.append("4: cannot plant %s: its anchor is not in hack/release-preflight" % label)
        continue
    if not hook_problems(hook_text.replace(a, b, 1)):
        failures.append("4: the hook cases do not notice hack/release-preflight with %s" % label)
    else:
        hook_caught += 1

PERMS = "permissions:\n  contents: read\n  packages: write\n"
# The mutations below plant changes against the release-oci call AS IT IS PINNED in prerelease.yaml, read from the
# file rather than written here: a literal pin would break this self-test on every pin bump, and a bump is exactly
# the change this table must keep checking. Finding no pinned call is itself a failure, never a silent skip.
_pin = re.search(r"release-oci\.yaml@([0-9a-f]{40}) # (\S+)\n", pre_text)
if _pin is None:
    failures.append("4: prerelease.yaml has no release-oci call pinned as <40-hex sha> # <tag>; nothing to plant against")
    PIN_SHA, PIN_TAG = "0" * 40, "0.0.0"
else:
    PIN_SHA, PIN_TAG = _pin.group(1), _pin.group(2)
PINNED = "release-oci.yaml@%s # %s" % (PIN_SHA, PIN_TAG)
CALL = "%s@%s # %s\n" % (RELEASE_OCI, PIN_SHA, PIN_TAG)
OTHER_SHA = "0123456789abcdef0123456789abcdef01234567"
if OTHER_SHA == PIN_SHA:
    OTHER_SHA = "f" * 40
DRY = "      dry_run: ${{ inputs.dry_run && 'true' || 'false' }}\n"
PUBLISH_NEEDS = "  publish:\n    needs: derive\n"
STAGE_FIRST = "      - name: The commit release-oci packaged is the commit the version names\n"
ECHO_DERIVED = '          echo "pre-release ${version} of ${sha} (dry_run=${DRY_RUN})"\n'
MUTATE = [
    # --- permissions, triggers, structure ---
    ("contents: write", PERMS, "permissions:\n  contents: write\n  packages: write\n"),
    ("an extra permission", PERMS, PERMS + "  id-token: write\n"),
    ("a missing packages: write", PERMS, "permissions:\n  contents: read\n"),
    ("a push trigger", "on:\n  workflow_dispatch:\n", "on:\n  push:\n    branches:\n      - main\n  workflow_dispatch:\n"),
    ("a tag trigger", "on:\n  workflow_dispatch:\n", "on:\n  push:\n    tags:\n      - '*'\n  workflow_dispatch:\n"),
    ("a job-level permission", "  derive:\n    runs-on: ubuntu-latest\n",
     "  derive:\n    permissions:\n      contents: write\n    runs-on: ubuntu-latest\n"),
    ("an optional ref", "        required: true\n        default: main\n", "        required: false\n        default: main\n"),
    # --- the ONE reusable-workflow call, narrowed ---
    ("a second reusable-workflow call", "jobs:\n", "jobs:\n  again:\n    needs: derive\n    uses: " + CALL),
    ("a call to a different workflow", "uses: " + CALL,
     "uses: %s@5825f8963e30193120c0460f6c6f31b596bf1ed8 # 1.13.2\n" % PUBLISHER),
    ("the index workflow called directly", "jobs:\n",
     "jobs:\n  index:\n    needs: derive\n    uses: %s@5825f8963e30193120c0460f6c6f31b596bf1ed8 # 1.13.2\n" % PUBLISHER),
    ("release-oci unpinned", PINNED, "release-oci.yaml@main"),
    ("release-oci pinned by a tag", PINNED, "release-oci.yaml@" + PIN_TAG),
    ("release-oci pinned at another commit than release-oci.yaml's", PINNED, "release-oci.yaml@%s # %s" % (OTHER_SHA, PIN_TAG)),
    ("an indexed channel", "      index_channel: none\n", "      index_channel: blueprints\n"),
    ("a secret passed to the call", DRY, DRY + "    secrets:\n      charts_publish_token: ${{ secrets.CHARTS_PUBLISH_TOKEN }}\n"),
    ("secrets: inherit", DRY, DRY + "    secrets: inherit\n"),
    ("an extra input to the call", DRY, DRY + "      app_version: latest\n"),
    ("a chart_root the release does not pass", DRY, DRY + "      chart_root: chart\n"),
    ("the call made conditional", PUBLISH_NEEDS, PUBLISH_NEEDS + "    if: ${{ always() }}\n"),
    ("a push before the gate (publish needs nothing)", PUBLISH_NEEDS, "  publish:\n"),
    ("the call's permissions widened", PUBLISH_NEEDS, PUBLISH_NEEDS + "    permissions:\n      contents: write\n"),
    ("no ref to release-oci", "      ref: ${{ needs.derive.outputs.sha40 }}\n", ""),
    ("a branch name as ref", "      ref: ${{ needs.derive.outputs.sha40 }}\n", "      ref: ${{ github.event.inputs.ref }}\n"),
    ("no explicit chart_version", "      chart_version: ${{ needs.derive.outputs.version }}\n", ""),
    ("the default oci_repo (the wrong org)", "      oci_repo: oci://ghcr.io/krateo-blueprints/charts\n", ""),
    ("an oci_repo the release does not use", "      oci_repo: oci://ghcr.io/krateo-blueprints/charts\n",
     "      oci_repo: oci://ghcr.io/krateo-blueprints/prerelease-charts\n"),
    # --- dry_run is the literal true or false ---
    ("dry_run passed as auto", DRY, "      dry_run: auto\n"),
    ("dry_run passed as empty", DRY, "      dry_run: ''\n"),
    ("dry_run omitted", DRY, ""),
    ("dry_run inverted", DRY, "      dry_run: ${{ !inputs.dry_run && 'true' || 'false' }}\n"),
    ("dry_run passed as the bare boolean", DRY, "      dry_run: ${{ inputs.dry_run }}\n"),
    ("dry_run defaulting to false", "        type: boolean\n        default: true\n", "        type: boolean\n        default: false\n"),
    # --- nothing outside the call writes the index, git or a release ---
    ("the publish token", "          GH_TOKEN: ${{ github.token }}\n",
     "          GH_TOKEN: ${{ github.token }}\n          T: ${{ secrets.CHARTS_PUBLISH_TOKEN }}\n"),
    ("a git tag", ECHO_DERIVED, ECHO_DERIVED + '          git tag "${version}"\n'),
    ("a GitHub release", ECHO_DERIVED, ECHO_DERIVED + '          gh release create "${version}" --prerelease\n'),
    ("a tag through the API", ECHO_DERIVED,
     ECHO_DERIVED + '          gh api "repos/${GITHUB_REPOSITORY}/git/refs" -f ref="refs/tags/${version}" -f sha="${sha}"\n'),
    ("a gh-pages push", "      - name: Summary\n",
     "      - name: Index\n        run: git push origin HEAD:gh-pages\n      - name: Summary\n"),
    ("a second push path: the chart-push action", "      - name: Summary\n",
     "      - name: Push\n        uses: krateo-platformops/.github/.github/actions/chart-push@f4979a8c9bbc823669f53aa2786fcb60988211f7 # 3.10.8\n"
     "      - name: Summary\n"),
    ("a second push path: a bare helm push", "      - name: Summary\n",
     "      - name: Push\n        run: helm push pkg/x.tgz oci://ghcr.io/x\n      - name: Summary\n"),
    ("a second push path: a registry login", "      - name: Summary\n",
     "      - name: Login\n        run: helm registry login ghcr.io --username x --password-stdin\n      - name: Summary\n"),
    ("a persisted checkout credential (derive)", "          fetch-depth: 0\n          persist-credentials: false\n",
     "          fetch-depth: 0\n"),
    ("a persisted checkout credential (stage)", "          ref: ${{ needs.derive.outputs.sha40 }}\n          persist-credentials: false\n",
     "          ref: ${{ needs.derive.outputs.sha40 }}\n"),
    ("an action that is not on the list", "      - name: Summary\n",
     "      - name: Helm\n        uses: azure/setup-helm@2f5e7bc67f1f9972ab16657bb795f36d8f04de0e # v5.1.0\n      - name: Summary\n"),
    # --- ONE resolution of the ref, and the bytes agree with the label ---
    ("a second resolution of the ref", ECHO_DERIVED, ECHO_DERIVED + '          echo "$(git rev-parse HEAD)"\n'),
    ("a version derived from a name, not the resolved sha", 'version=$(bash hack/release-version.sh derive "$sha" "$BASE")',
     'version=$(bash hack/release-version.sh derive "${{ github.event.inputs.ref }}" "$BASE")'),
    ("a literal version", 'version=$(bash hack/release-version.sh derive "$sha" "$BASE")', 'version="0.1.0"'),
    ("a label that need not match the commit", '            *".g${sha:0:7}") ;;\n', '            *) ;;\n'),
    ("no shape check after derive", '          bash hack/release-version.sh check prerelease "$version"\n', ""),
    ("the resolved_sha comparison removed", 'if [ -z "${RESOLVED_SHA}" ] || [ "${RESOLVED_SHA}" != "${SHA}" ]; then',
     'if false; then'),
    ("the resolved_sha comparison against the wrong thing", '"${RESOLVED_SHA}" != "${SHA}"', '"${RESOLVED_SHA}" != "${RESOLVED_SHA}"'),
    ("an empty resolved_sha accepted", 'if [ -z "${RESOLVED_SHA}" ] || [ "${RESOLVED_SHA}" != "${SHA}" ]; then',
     'if [ "${RESOLVED_SHA}" != "${SHA}" ]; then'),
    ("resolved_sha read from the wrong output", "      RESOLVED_SHA: ${{ needs.publish.outputs.resolved_sha }}\n",
     "      RESOLVED_SHA: ${{ needs.derive.outputs.sha40 }}\n"),
    ("stage not waiting for the push", "    needs:\n      - derive\n      - publish\n", "    needs:\n      - derive\n"),
    ("stage checking out a name, not the pushed sha", "          ref: ${{ needs.derive.outputs.sha40 }}\n          persist-credentials: false\n",
     "          ref: ${{ github.event.inputs.ref }}\n          persist-credentials: false\n"),
    ("the derive job not checking out the requested ref", "          ref: ${{ github.event.inputs.ref }}\n          fetch-depth: 0\n",
     "          ref: main\n          fetch-depth: 0\n"),
    ("something attached before the assertion", STAGE_FIRST,
     "      - name: Early\n        run: mkdir -p dist && echo x > dist/PRERELEASE.txt\n" + STAGE_FIRST),
    # --- stamping ---
    ("no stamping", STAMP, 'cp compositiondefinition.yaml "dist/compositiondefinition-${name}.yaml"'),
    ("the source edited in place", STAMP,
     'sed -i "s/CHART_VERSION/${VERSION}/g" compositiondefinition.yaml; cp compositiondefinition.yaml "dist/compositiondefinition-${name}.yaml"'),
    ("no survivor assertion", SURVIVOR_GREP, 'if grep -q NEVERPRESENT "dist/compositiondefinition-${name}.yaml"; then'),
    ("CHART_VERSION dropped from the survivor list", SURVIVORS, "for placeholder in SOURCE_REF APP_VERSION; do"),
    ("SOURCE_REF dropped from the survivor list", SURVIVORS, "for placeholder in CHART_VERSION APP_VERSION; do"),
    ("APP_VERSION dropped from the survivor list", SURVIVORS, "for placeholder in CHART_VERSION SOURCE_REF; do"),
    ("no shape check before the stamp", '          bash hack/release-version.sh check prerelease "${VERSION}"\n', ""),
    ("the installed version not checked", '            || ! grep -qxF "    version: ${VERSION}" "dist/compositiondefinition-${name}.yaml"; then\n',
     "            || false; then\n"),
    # --- chart name derived, never typed ---
    ("a hard-coded chart name", "          " + NAME_LINE + "\n          [ -n \"${name}\" ] || { echo \"::error::no name: in chart/Chart.yaml\"; exit 1; }\n          mkdir -p dist\n",
     "          name=openstack-cinder-provider-kog\n          mkdir -p dist\n"),
    ("no non-empty assertion on the chart name", '[ -n "${name}" ] || { echo "::error::no name: in chart/Chart.yaml"; exit 1; }\n          mkdir',
     'mkdir'),
    # --- examples, agreement, artifact ---
    ("no example restamp", RESTAMP, 'cp "$f" "dist/examples/$(basename "$f")"'),
    ("no example survivor assertion", EXAMPLE_SURVIVOR, 'grep -vxF "apiVersion: ${SERVED}" | grep NEVERPRESENT || true)'),
    ("a survivor assertion that never fires", 'if [ -n "${other}" ]; then', 'if [ -n "" ]; then'),
    ("no bootable-volume examples", "          " + BOOTABLE + "\n", ""),
    ("no agreement check", '[ "composition.krateo.io/v${cd_version//./-}" = "${SERVED}" ]', "true"),
    ("no artifact", "        uses: actions/upload-artifact@", "        uses: actions/cache@"),
    ("an upload before the restamp", "      - name: Stamp the CompositionDefinition\n",
     "      - name: Early upload\n        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2\n"
     "        with:\n          name: early\n          path: dist/\n"
     "      - name: Stamp the CompositionDefinition\n"),
    ("a dry run's artifact named like a pre-release", "          name: ${{ env.ARTIFACT }}\n", "          name: prerelease-${{ env.VERSION }}\n"),
    ("a dry run named like a pre-release at the source", 'artifact="dryrun-${version}"', 'artifact="prerelease-${version}"'),
    ("dry_run not carried into the derive step", "          DRY_RUN: ${{ inputs.dry_run }}\n        run: |\n          set -euo pipefail\n          # THE ONE",
     '          DRY_RUN: "false"\n        run: |\n          set -euo pipefail\n          # THE ONE'),
    ("dry_run not carried into the stage job", "      DRY_RUN: ${{ inputs.dry_run }}\n      OCI_REPO", '      DRY_RUN: "false"\n      OCI_REPO'),
    ("a step skipped by dry_run", "      - name: Summary\n", "      - name: Summary\n        if: ${{ !inputs.dry_run }}\n"),
    # --- the consumer's line 1 ---
    ("a dry run that leaves line 1 as the PRE-RELEASE form", 'first="DRY RUN ${VERSION}. NOT PUBLISHED, NOT A RELEASE, NOT IN THE MARKETPLACE."',
     'first="PRE-RELEASE ${VERSION}. NOT A RELEASE, NOT IN THE MARKETPLACE."'),
    ("a dry run with an installable chart line", 'chartline="chart: NOT PUSHED (dry run), nothing to install"',
     'chartline="chart: ${OCI_REPO}/${name} --version ${VERSION}"'),
    ("a dry run decided by the wrong variable", 'if [ "${DRY_RUN}" = "true" ]; then\n            first=', 'if [ "${DRY_RUN}" = "never" ]; then\n            first='),
    ("a real run labelled as a dry run", 'first="PRE-RELEASE ${VERSION}. NOT A RELEASE, NOT IN THE MARKETPLACE."\n            chartline="chart: ${OCI_REPO}',
     'first="DRY RUN ${VERSION}. NOT PUBLISHED, NOT A RELEASE, NOT IN THE MARKETPLACE."\n            chartline="chart: ${OCI_REPO}'),
    # --- the lint gate, on every commit ---
    ("no lint gate", 'if [ "${ok}" -eq 0 ]; then', 'if false; then'),
    ("lint not required", "          need=(lint.yaml)\n", "          need=()\n"),
    ("lint exempt for main commits", "          need=(lint.yaml)\n",
     '          need=(lint.yaml)\n          case "${VERSION}" in *-main.g*) need=() ;; esac\n'),
    ("a gate that does not say what it required",
     '          echo "required: ${need[*]} (on every commit: lint.yaml runs on push to main and on pull requests)"\n', "          true\n"),
    # --- the ref precondition ---
    ("no ref precondition", "          if [ ! -f hack/release-version.sh ]; then\n", "          if false; then\n"),
    ("a ref precondition that checks the wrong file", "if [ ! -f hack/release-version.sh ]; then", "if [ ! -f hack/release-version.sh.bak ]; then"),
    ("a ref precondition after derive", "      - name: Require the channel scripts in this ref\n",
     "      - name: Derive after\n        run: echo bash hack/release-version.sh derive\n      - name: Require the channel scripts in this ref\n"),
    ("the ref precondition deleted", "predates the pre-release channel", "has a problem"),
]
caught = 0
for label, a, b in MUTATE:
    if a not in pre_text:
        failures.append("4: cannot plant %s: its anchor is not in prerelease.yaml" % label)
        continue
    if not workflow_problems(pre_text.replace(a, b, 1)):
        failures.append("4: the workflow check does not notice prerelease.yaml with %s" % label)
    else:
        caught += 1

if failures:
    for f in failures:
        print("FAIL: " + f)
    sys.exit(1)
print("OK: prerelease.yaml can publish only a pre-release to GHCR (dispatch only, contents: read + packages: write, no "
      "reusable workflow call but one, to release-oci at release-oci.yaml's pin with its inputs, index_channel none and "
      "a literal true/false dry_run, no secret, no persisted credential, the ref resolved once, resolved_sha asserted, "
      "stamped, examples agreeing with the CompositionDefinition, artifact); %d version(s) in the table; derive measured "
      "in %d cases (%s-main.g<sha7> on main); hack/release-preflight in %d cases; %d loosened pattern(s), %d hook "
      "mutation(s) and %d workflow mutation(s) all caught" % (
          len(TABLE), len(cases), base, len(HOOK_CASES), len(LOOSEN), hook_caught, caught))
