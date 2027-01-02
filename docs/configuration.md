---
type: Configuration
title: openstack-cinder-provider-kog — configuration
description: Every chart value of openstack-cinder-provider-kog (the Volume RestDefinition toggle and the auth-bridge), the VolumeConfiguration CR, and the settings for krateo-openstack-blueprint's KOG credentials.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog
tags:
  - krateo
  - kog
  - configuration
timestamp: 2026-11-25T00:00:00Z
---

# Configuration

`chart/values.schema.json` types every value. Through the CompositionDefinition, each value is also a
field of the Composition's `spec`.

## Chart values

| Value | Default | What it does |
|---|---|---|
| `restdefinitions.volume.enabled` | `true` | Render the Volume RestDefinition and its OpenAPI ConfigMap. |
| `restdefinitions.volume.resourceGroup` | `blockstorage.openstack.krateo.io` | API group of the generated CRDs. |
| `restdefinitions.volume.resourceKind` | `Volume` | Kind of the generated CRD. |
| `restdefinitions.volume_metadata_item.resourceGroup` | `""` | API group of the VolumeMetadataItem CRDs. Empty means `restdefinitions.volume.resourceGroup`: the kind arrived in 0.2.0, and an installation upgraded from 0.1.x renders the new chart once with its old values, which name no group for it. A fixed default put it in the default group on that render, the group cannot change once the CRD is generated, and the upgrade failed on every retry. An explicit value still wins; an installation that already went through the failed upgrade is not repaired by this. |
| `createOnlyPolicy.enabled` | `true` | Refuse, by name, an edit to a `Volume` that an update cannot carry. Needs Kubernetes 1.30. |
| `authBridge.enabled` | `true` | Deploy the proxy (Deployment, Service, script ConfigMap). The document's server URL points at it, so turning it off leaves the controller with nothing to call. |
| `authBridge.replicaCount` | `1` | Proxy replicas. It is stateless. |
| `authBridge.cloudsSecret` | `cinder-clouds` | Secret with key `clouds.yaml`, in the release namespace. |
| `authBridge.credentialRetrySeconds` | `300` | Seconds before the proxy retries credentials Keystone rejected. |
| `authBridge.callerToken.required` | `true` | The bridge can require the caller's token. Only an explicit `false` switches it off. See "The caller's token". |
| `authBridge.callerToken.secretName` | `""` | Secret in the release namespace with the accepted tokens. Empty: `<name of the credentials Secret>-caller-token`. |
| `authBridge.callerToken.create` | `true` | Make the Secret with a random value when it isn't there; an existing one is never read or changed. |
| `authBridge.osCloud` | `openstack` | Cloud name in `clouds.yaml`. |
| `authBridge.serviceType` | `block-storage` | Catalog service type. Keep `block-storage`: it matches a `volumev3` entry, and `volumev3` itself triggers version discovery ([overview](overview.md)). |
| `authBridge.osInterface` | `internal` | Catalog interface: `internal`, `public` or `admin`. |
| `authBridge.upstreamEndpoint` | `""` | Skip the catalog and use this URL. It must end in `/v3`, with no project id; the schema refuses anything else. |
| `authBridge.image.repository` / `.tag` / `.pullPolicy` | `quay.io/airshipit/openstack-client` / `2026.1-ubuntu_noble` / `IfNotPresent` | The proxy image. It needs `python3` and openstacksdk. |
| `authBridge.service.type` / `.port` | `ClusterIP` / `8080` | The Service the controller calls. |
| `authBridge.resources` | 20m / 64Mi requests, 500m / 256Mi limits | Proxy resources. |
| `authBridge.podAnnotations`, `nodeSelector`, `tolerations`, `affinity` | unset | Pod placement and annotations. |
| `nameOverride`, `fullnameOverride` | `""` | Resource name overrides. |

**Credential rotation.** The Secret is re-read while the proxy runs: a changed password is used within the kubelet's
Secret sync, about a minute, with no restart. If Keystone rejects the credentials, the proxy answers 503 with the reason
and does **not** ask again with the same credentials until `credentialRetrySeconds` passes, so an old password cannot lock
the account. The readiness probe is `GET /_bridge/ready`: 200 once the proxy serves. `GET /_bridge/auth` answers 200 when
the current credentials yield a token and 503 when they do not. Setting a password in Keystone ends all sessions of that
user, so use two users that take turns where no gap is acceptable.

**The caller's token.** The bridge can require the caller's token, and does by default: it answers only requests that carry
an accepted token as `Authorization: Bearer`; anything else gets 401 and does not reach OpenStack. Only the readiness probe
is exempt. The generated controllers send the token of their Configuration's `tokenRef`, so point the `tokenRef` of every
Configuration of this provider at the same Secret:

```yaml
spec:
  authentication:
    bearer:
      tokenRef:
        name: <credentials Secret>-caller-token
        namespace: <release namespace>
        key: token
```

`helm get notes` prints it with the real names. The credentials Secret is `cloudsSecret`. Providers in one
namespace that use the same credentials Secret share one token. Set `authBridge.callerToken.secretName` for a name you choose.

- **Who makes the Secret.** By default a Job of the chart, once, with a random value. A Secret that exists stays as it is
  through every upgrade, also one you made yourself, and charts installed at the same moment with the same name share the one
  that was made first. The value is in no rendered manifest, no values and no Helm record, and `helm template` prints the same
  text every time. The Secret belongs to no release and stays after an uninstall, also
  of the chart that made it, because other providers may use it; delete it when none does. With `authBridge.callerToken.create: false` you make it: a random value
  of at least 32 characters under the key `token`.
- **What that Job may do.** Its ServiceAccount has a Role with `create` on Secrets in the release's namespace: it can't read,
  change or delete one, and has no right in another namespace. Mind this where several parties share the namespace. The Job runs
  only during an install or an upgrade; the ServiceAccount and the Role stay until the chart is uninstalled. `create: false`
  renders none of the three.
- **No Secret, or no usable token in it:** the bridge runs and refuses every caller with 401. Its log says so: `caller tokens in
  /etc/caller-token: 0 accepted: every caller is refused`. If the Job could not make the Secret, the Job is `Failed` and its log
  names the answer of the API server. Tokens of fewer than 32 characters are not accepted; the log names the key, never the value.
- **Changing the token without a gap.** Every key of the Secret is an accepted token, and the Secret is re-read while the
  bridge runs. Add the new token under a second key, wait until the bridge has it, point `tokenRef` at that key, then remove
  the old key. **A key you forget stays valid**: the old token works until its key is removed. The bridge follows a change of the
  Secret within the kubelet's sync, about a minute and at most two and a half with the kubelet's defaults; its log then says how
  many tokens are accepted.
- **Who can call the bridge.** Whoever can read Secrets in the provider's namespace can call the bridge. Keep that right to those who
  need it. When somebody who had it leaves, change the token and the password in the clouds Secret: the token alone isn't enough.
- **Switching it off.** Only `authBridge.callerToken.required: false` does.

**Upgrading from a release without the caller's token.** Without a gap, before the upgrade:

1. Make the Secret `<credentials Secret>-caller-token` in the release's namespace, with a random value of at least 32 characters
   under the key `token`.
2. Point the `tokenRef` of every Configuration at it and wait until the resources are Ready.
3. Upgrade. The new bridge starts with that Secret. With a name of your own, set `authBridge.callerToken.secretName` in the same upgrade.

Or upgrade first and then point every `tokenRef` at the Secret the chart made. In between the bridge answers 401: resources
are no longer Ready and their conditions name the 401, nothing in OpenStack changes, and they go on by themselves once the token is right.
That goes for objects ordered meanwhile too: a 401 means that nothing was created, and the order is sent again.

## krateo-openstack-blueprint credentials

With `kogCredentials.enabled: true`, keystone renders in the Openstack release's namespace a Secret
`openstack-kog-clouds` (key `clouds.yaml`, cloud `openstack`, keystone's internal endpoint, interface
`internal`). This KOG reads it the way neutron- and glance-kog do. No new credential kind is needed:

| Value | Set it to |
|---|---|
| `authBridge.cloudsSecret` | `openstack-kog-clouds` |
| `authBridge.osCloud` | `openstack` (the default) |
| namespace | the Openstack release's namespace: a Pod mounts only a Secret in its own namespace |

After the admin password rotates, no restart is needed: see "Credential rotation" above. The Deployment name is `<release>-auth-bridge` when the release name contains the chart name, else
`<release>-openstack-cinder-provider-kog-auth-bridge`.

## VolumeConfiguration

oasgen-provider generates `VolumeConfiguration` (`v1alpha1`) because the document declares a bearer
scheme. Every Volume references one in `spec.configurationRef`. It names the caller's
token of the auth-bridge (see "The caller's token"), not a Keystone token:

```yaml
apiVersion: blockstorage.openstack.krateo.io/v1alpha1
kind: VolumeConfiguration
metadata:
  name: cinder-config
  namespace: openstack
spec:
  authentication:
    bearer:
      tokenRef:
        name: cinder-kog-token
        namespace: openstack
        key: token
```
