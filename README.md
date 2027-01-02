# openstack-cinder-provider-kog

## What is this

A Krateo KOG provider for **OpenStack Cinder** (block storage v3). It turns Cinder volumes into
Kubernetes custom resources. The chart ships:

- one curated OpenAPI 3.0 subset, `chart/assets/volume.yaml`, with the source of every field;
- one `RestDefinition` and the ConfigMap that holds the document;
- a stateless Keystone **auth-bridge** proxy, the same script as openstack-glance-operator-kog's.

oasgen-provider reads the RestDefinition, generates the CRDs, and runs one rest-dynamic-controller
for the kind. There is no hand-written controller and no image of its own.

| Kind | Cinder API | Verbs |
|------|------------|-------|
| `Volume` (`blockstorage.openstack.krateo.io/v3-0`) | `POST /volumes`, `GET`, `PUT` and `DELETE /volumes/{volume_id}` | create, get, update, delete |
| `VolumeMetadataItem` (`blockstorage.openstack.krateo.io/v3-0`) | `PUT`, `GET` and `DELETE /volumes/{volume_id}/metadata/{key}` | create, get, update, delete |

- **Spec:** `spec.volume.size` (GiB, required), `name`, `description`, `imageRef` (makes the volume
  bootable), `volume_type`, `availability_zone`.
- **Status:** `status.volume.id`, `status`, `size`, `bootable`, `attachments`, `volume_type`,
  `availability_zone`, `name`.
- **Update changes `name` and `description`** and needs oasgen-provider 1.1.0 or later. `size`, `imageRef`,
  `volume_type` and `availability_zone` are fixed once the volume exists, and an edit is refused by name
  (`createOnlyPolicy`, Kubernetes 1.30). Extending a volume isn't supported. Remove neither `name` nor `description`:
  set an empty string to clear it. [docs/overview.md](docs/overview.md#update-name-and-description) explains it.
- **One metadata key per `VolumeMetadataItem`** (`spec.volume_id`, `spec.key`, `spec.value`). It writes
  and removes only its own key; every other key on the volume, whoever set it, is left alone. This is how a
  platform copies its tags onto volumes: the platform's keys are managed **only** through
  `VolumeMetadataItem`, one CR per key. See [docs/api.md](docs/api.md#volumemetadataitem).
- **Ready means the volume exists**, not that it is `available`. Wait for
  `status.volume.status == available` before you boot from it or attach it.

Built for krateo-openstack-blueprint #308: cinder stores volumes in Ceph, and volumes must be created
through KOG controllers.

## Install

Requires **oasgen-provider >= 1.1.0**: a change of a volume's name or description sends only the fields that can be
changed, and older versions add others to the request (krateo-platformops/oasgen-provider#960), which Cinder refuses. CI
also renders the chart with 0.80.0 and 0.93.0; that proves the kinds are generated, not that a change works.
`hack/validate-findby-identifiers.py` reads this line, so keep it the one place the minimum is stated.

On krateo-openstack-blueprint, set `kogCredentials.enabled: true`. Keystone then renders the Secret
`openstack-kog-clouds` in the Openstack release's namespace. Install the KOG in that namespace:

```bash
helm upgrade --install openstack-cinder-provider-kog \
  oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog --version 0.3.0 \
  -n openstack --set authBridge.cloudsSecret=openstack-kog-clouds
```

**The callers need a token.** The auth-bridge answers only requests that carry it. The chart makes the Secret
`<credentials Secret>-caller-token` (here `openstack-kog-clouds-caller-token`, key `token`) if it isn't there. Name it in the
`tokenRef` of every `VolumeConfiguration` and `VolumeMetadataItemConfiguration`, or their resources get 401;
`helm get notes` prints the lines. See "The caller's token" in [docs/configuration.md](docs/configuration.md#chart-values).

Elsewhere, put an admin `clouds.yaml` in a Secret first:

```bash
kubectl -n openstack create secret generic cinder-clouds --from-file=clouds.yaml=clouds.yaml
```

Or install through Krateo with the `CompositionDefinition`: see
[examples/composition](examples/composition/README.md). Full walkthrough:
[docs/usage.md](docs/usage.md).

## Upgrading from 0.2.2 or earlier

In this order; no volume is made, changed or deleted by it:

1. **oasgen-provider** to a version the line under "Install" allows.
2. **The callers' token.** Make the Secret `<credentials Secret>-caller-token` in the release's namespace, with a random value
   of at least 32 characters under the key `token`. Name it in the `tokenRef` of every Configuration of this provider and wait
   until the resources are `Ready`. 0.2.2 ignores it.
3. **This chart.**
4. **One restart of the volume controller.** The running one read its verbs when it started and doesn't use the new update
   until it restarts. Until then a changed name stays on the object, which says `UpdateNotDeclared`:

   ```bash
   kubectl -n <namespace> rollout restart deployment <release>-volume-controller
   ```

If you upgrade the chart before step 2, resources are not `Ready` (401) until every `tokenRef` names the Secret, and go on by
themselves afterwards. `authBridge.callerToken.required: false` switches the check off.

## Configure

The values are typed by `chart/values.schema.json`. See [docs/configuration.md](docs/configuration.md).

```yaml
restdefinitions:
  volume:
    enabled: true
    resourceGroup: blockstorage.openstack.krateo.io
    resourceKind: Volume
authBridge:
  cloudsSecret: openstack-kog-clouds
  osCloud: openstack
  serviceType: block-storage
  upstreamEndpoint: ""
```

## Going back a version, and uninstalling

Delete the `VolumeMetadataItem` objects first and wait until they are gone; then go back to a chart before 0.2.0, or
uninstall. If you went back with some still there, delete them before you go forward again: the kind's
`RestDefinition` is already being deleted and goes away with the last object.

**One ConfigMap stays on purpose:** `<release>-volume-metadata-item`, the OpenAPI document of `VolumeMetadataItem`. The controller needs
it to delete the objects that are still there, so Helm leaves it in place (`helm.sh/resource-policy: keep`) when you
go back to a chart before 0.2.0, switch the kind off, or uninstall. It holds no credential and runs nothing. The
same release takes it over when it has the kind again; an install under another name or in another namespace is not
affected. Once no `VolumeMetadataItem` is left, remove it:

```bash
kubectl -n <namespace> get configmap -l app.kubernetes.io/name=openstack-cinder-provider-kog   # what is there
kubectl -n <namespace> delete configmap <release>-volume-metadata-item
```

Versions 0.2.0 and 0.2.1 do not have this. Before going back from one of them, set it on the installed ConfigMap:
`kubectl -n <namespace> annotate configmap <release>-volume-metadata-item helm.sh/resource-policy=keep`.

## Project-less URLs: `/v3/volumes`, not `/v3/{project_id}/volumes`

The document's paths are `/volumes` and `/volumes/{volume_id}`, relative to the block-storage endpoint,
and that endpoint is the v3 root with **no project id**. Chosen on purpose:

- **Cinder 2026.1 accepts both forms, for every microversion.** Its router registers each resource twice,
  with a `/{project_id}` prefix and without one (cinder stable/2026.1 `cinder/api/v3/router.py`
  `ProjectMapper.resource` L57-97, and `cinder/api/openstack/wsgi.py` `create_route` L1289-1307). The
  project comes from the Keystone token either way; a project id in the URL must match it
  (`wsgi.py` L897-901). Microversion 3.67 only announces this. The Block Storage API v3 reference says
  so in its opening note: <https://docs.openstack.org/api-ref/block-storage/v3/> (source:
  `api-ref/source/v3/index.rst`).
- **The blueprint's catalog is project-less.** Its cinder registers `volumev3` at path `/v3`
  (krateo-openstack-blueprint `blueprints/cinder/chart/values.yaml`, `endpoints.volumev3.path.default`).
  The auth-bridge forwards to the catalog URL as it is, so `/volumes` reaches `.../v3/volumes`.
- **The proxy has no project id to add.** It holds a Keystone session, not a project id, and a project id
  in the OpenAPI path would become a spec field on every Volume.

`values.schema.json` refuses an `upstreamEndpoint` that does not end in `/v3`. A cloud whose catalog
carries `/v3/<project_id>` works too.

## Examples

- [examples/composition](examples/composition/README.md): install the KOG through its
  CompositionDefinition, with the blueprint's credentials.
- [examples/bootable-volume](examples/bootable-volume/README.md): a bootable Volume from a Glance
  image and an empty data Volume, the shape of #308's run B.
- `chart/samples/volume-resources.yaml`: ready-to-edit CRs.

## Docs

- [docs/index.md](docs/index.md): the map of the bundle
- [docs/overview.md](docs/overview.md): how it works and why it is shaped this way
- [docs/usage.md](docs/usage.md): install and drive it
- [docs/configuration.md](docs/configuration.md): every value
- [docs/api.md](docs/api.md): the generated CRDs
- [docs/examples.md](docs/examples.md): the examples
- [docs/release.md](docs/release.md): how a release ships
- [docs/log.md](docs/log.md): history
- [docs/llms.txt](docs/llms.txt): the LLM index

## Develop & release

`lint.yaml` runs on every pull request and push to `main`: the shared `pinned-uses`,
`repository-standard` and `lint-docs` checks, `helm lint` and `helm template`, the `hack/` gates
(block-style YAML, the create response carries the get id, status fields, findby identifiers, the release
hook), and a render through oasgen-provider's own generator at two versions. `security.yml` and
`preflight-refs.yaml` run beside it. [hack/README.md](hack/README.md) lists the gates.

A plain `X.Y.Z` tag releases through the shared `release-oci` 2.1.0, index channel `blueprints`. Bump
`examples/composition/composition.yaml` to the new version first: the release refuses it otherwise.
See [docs/release.md](docs/release.md). To test a commit before its tag, `prerelease.yaml` pushes
`X.Y.Z-main.g<sha7>` to GHCR only, with the stamped CompositionDefinition and examples as a run artifact
([docs/release.md](docs/release.md), "Pre-releases").

## License

Apache-2.0. See [LICENSE](LICENSE).
