# hack/

CI gates and the release hook. `.github/workflows/lint.yaml` runs every gate on each pull request and
push to `main`. Each gate fails on an empty input, and each one that can bite is shown biting in the
same run.

| Script | What it refuses | Origin |
|---|---|---|
| `validate-create-returns-get-id.py` | a get, delete, update or findby parameter read from `status.<P>` when `P` is not a status field, or when any success response of the create lacks `P`. It then removes each `P` from the real create response and requires a refusal. | new here; the orphan shape nova-kog measured at oasgen 0.74.0 |
| `check-yaml-block-style.py` | inline `{ }` or `[ ]` in committed YAML, in the chart's render, in the OpenAPI asset, and in docs' yaml blocks | new here |
| `validate-status-fields.py` | an identifier or additionalStatusField the observe response cannot carry | openstack-glance-operator-kog `1b3ab13`, unchanged |
| `validate-findby-identifiers.py` | a findby that cannot match, and a spec-addressed get that cannot say "absent". Volume has no findby; it runs for the kind that gains one. It reads the oasgen-provider minimum from the README. | openstack-glance-operator-kog `1b3ab13`, unchanged |
| `check-native-metadata.py` | a generated CRD without `spec.volume.metadata`; an update verb that is not `PUT /volumes/{volume_id}` with exactly name, description and metadata; a `compareScope` other than `updatable`; an update body that carries a create-only key; and it pins, against a model of the controller's drift rule, that a changed metadata value is drift and a key removed out of band is not. A mutant without metadata and one without the update verb must each be caught | new here |
| `render-check.py` | a generation error from oasgen-render, a missing CRD, a request envelope that is not an object in the spec (the Kind/property collision nova-kog met), a declared status field missing from the generated status | adapted from azuredevops-provider-kog |
| `check-retracted.py` | rendering against an oasgen-provider version its publisher retracted | azuredevops-provider-kog, unchanged |
| `preflight-refs.py` | a chart or image reference that does not resolve anonymously | azuredevops-provider-kog, unchanged |
| `validate-prerelease-channel.py` | a `prerelease.yaml` that could reach the index, a release or a tag (any trigger but dispatch, permissions other than exactly `contents: read` + `packages: write`, a reusable workflow, a secret but `GITHUB_TOKEN`, a persisted checkout credential, a push before the pre-release shape check, missing stamps, examples not agreeing with the CompositionDefinition); `release-version.sh` shapes and `derive`; 26 mutations of the workflow and 5 loosened patterns, each of which must be caught | krateo-blueprints/rook-ceph-blueprint `2f4ce94`, adapted |
| `release-version.sh` | the one definition of the release (`X.Y.Z`) and pre-release (`X.Y.Z-main.g<sha7>`, `-dev.g<sha7>`) shapes, and `derive` | rook-ceph-blueprint `2f4ce94`, adapted to `examples/composition` and one CompositionDefinition |
| `release-preflight` + `validate-example-versions.py` | a release whose version is not plain `X.Y.Z`, or whose example Composition names another version (PUBLISHING.md rule 12) | openstack-neutron-operator-kog `9804a2e`, comments adapted |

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
