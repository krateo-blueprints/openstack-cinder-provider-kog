# hack/

CI gates and the release hook. `.github/workflows/lint.yaml` runs every gate on each pull request and
push to `main`. Each gate fails on an empty input, and each one that can bite is shown biting in the
same run.

| Script | What it refuses | Origin |
|---|---|---|
| `validate-create-returns-get-id.py` | a get, delete, update or findby parameter read from `status.<P>` when `P` is not a status field, or when any success response of the create lacks `P`. It then removes each `P` from the real create response and requires a refusal. | new here; the orphan shape nova-kog measured at oasgen 0.74.0 |
| `validate-create-only-fields.py` | an update body with a field Cinder refuses, create-only fields without `compareScope: updatable`, and a ValidatingAdmissionPolicy that does not guard exactly what an update cannot carry. Plants its own faults in the same run | adapted from openstack-neutron-operator-kog |
| `validate-kept-configmaps.py` | a kind added after 0.1.0 whose OpenAPI ConfigMap lacks `helm.sh/resource-policy: keep`: going back to a chart without the kind would remove it, and the objects still there could never finish deleting. Plants its own faults in the same run | new here |
| `check-yaml-block-style.py` | inline `{ }` or `[ ]` in committed YAML, in the chart's render, in the OpenAPI asset, and in docs' yaml blocks | new here |
| `validate-caller-token.py` | a caller's token that isn't required by default, a value in the render, or a Job with more rights than creating the Secret | shared with the sibling KOGs |
| `validate-status-fields.py` | an identifier or additionalStatusField the observe response cannot carry | openstack-glance-operator-kog `1b3ab13`, unchanged |
| `validate-findby-identifiers.py` | a findby that cannot match, and a spec-addressed get that cannot say "absent". Volume has no findby; it runs for the kind that gains one. It reads the oasgen-provider minimum from the README. | openstack-glance-operator-kog `1b3ab13`, unchanged |
| `render-check.py` | a generation error from oasgen-render, a missing CRD, a request envelope that is not an object in the spec (the Kind/property collision nova-kog met), a declared status field missing from the generated status | adapted from azuredevops-provider-kog |
| `check-retracted.py` | rendering against an oasgen-provider version its publisher retracted | azuredevops-provider-kog, unchanged |
| `validate-prerelease-channel.py` | a `prerelease.yaml` that could reach the index, a release or a tag (any trigger but dispatch, permissions other than exactly `contents: read` + `packages: write`, a reusable-workflow call other than the one to `release-oci` at `release-oci.yaml`'s pin with its inputs, `index_channel: none` and a literal `true`/`false` `dry_run`, a secret, a chart-push or helm push beside it, a persisted checkout credential), a ref resolved twice or a `resolved_sha` not asserted, a lint gate with an exemption, missing stamps or surviving placeholders, examples not agreeing with the CompositionDefinition, a dry run a consumer would take for a pre-release; `release-version.sh` shapes and `derive`; `release-preflight` with and without `ALLOW_PRERELEASE` (10 cases); 90 mutations of the workflow, 7 of the hook and 5 loosened patterns, each of which must be caught | openstack-nova-operator-kog `48cb11f`, ported (root CompositionDefinition, versioned examples, lint-only gate) |
| `release-version.sh` | the one definition of the release (`X.Y.Z`) and pre-release (`X.Y.Z-main.g<sha7>`, `-dev.g<sha7>`) shapes, and `derive` | rook-ceph-blueprint `2f4ce94`, adapted to `examples/composition` and one CompositionDefinition |
| `release-preflight` + `validate-example-versions.py` | a release whose version is not plain `X.Y.Z`, or whose example Composition names another version (PUBLISHING.md rule 12). A pre-release version passes only with `ALLOW_PRERELEASE=true`, which the shared release-preflight step exports for `release-oci`'s `index_channel: none` (`prerelease.yaml`) | openstack-neutron-operator-kog `9804a2e`, comments adapted |

The citations in `chart/assets/volume.yaml` say where each field comes from in Cinder. The gates check the
document, not Cinder: that the document is faithful to Cinder is what those citations are for.

Run them locally:

```console
$ export PYTHONDONTWRITEBYTECODE=1
$ cp -R chart /tmp/c && sed -i.bak 's/CHART_VERSION/0.0.0-ci/g' /tmp/c/Chart.yaml
$ python3 hack/validate-create-returns-get-id.py /tmp/c
$ python3 hack/validate-status-fields.py /tmp/c
$ helm template openstack-cinder-provider-kog /tmp/c -n openstack > /tmp/render.yaml
$ python3 hack/check-yaml-block-style.py /tmp/render.yaml .
```

`validate-findby-identifiers.py` walks up from the chart directory to find `README.md`, so run it on a
stamped chart inside the repository, as CI does.
