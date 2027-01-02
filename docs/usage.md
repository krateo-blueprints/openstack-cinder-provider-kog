---
type: Usage
title: openstack-cinder-provider-kog — usage
description: How to install openstack-cinder-provider-kog on a cluster with oasgen-provider, feed it krateo-openstack-blueprint's KOG credentials, create and wait for volumes, and delete them in the right order.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog
tags:
  - krateo
  - kog
  - usage
  - install
timestamp: 2026-11-25T00:00:00Z
---

# Usage

Status on 2027-01-02: run on a cluster against Cinder 2026.1. A volume is made, its name, description and metadata are
changed, and it is deleted.

## Prerequisites

- **oasgen-provider** in the cluster, at a version the README allows. krateo-openstack-blueprint
  installs 0.80.0 from OCI, with its CRDs in step (that README's "Driving this OpenStack with Krateo KOG
  operators"). Before you pick another version, read oasgen-provider's
  [retracted-versions.yaml](https://github.com/krateo-platformops/oasgen-provider/blob/main/retracted-versions.yaml).
- **A Cinder** reachable from the cluster, registered in Keystone's catalog.
- **A Secret with `clouds.yaml`** in the namespace you install into. On krateo-openstack-blueprint, set
  `kogCredentials.enabled: true` and use `openstack-kog-clouds` in the Openstack release's namespace.

## Install with helm

```console
$ helm upgrade --install openstack-cinder-provider-kog \
    oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog --version 0.3.0 \
    -n openstack --set authBridge.cloudsSecret=openstack-kog-clouds \
    --set authBridge.callerToken.secretName=cinder-kog-token
```

## Install through Krateo

Register the CompositionDefinition, then apply a Composition: see
[examples/composition](../examples/composition/README.md). The portal shows a CompositionDefinition only
to users who may list CompositionDefinitions in its namespace (PUBLISHING.md rule 11); grant that where
you register it.

## Check the install

```console
$ kubectl -n openstack get deploy openstack-cinder-provider-kog-auth-bridge
$ kubectl -n openstack logs deploy/openstack-cinder-provider-kog-auth-bridge | grep endpoint=
[proxy] cloud=openstack service=block-storage endpoint=http://cinder-api.openstack.svc.cluster.local:8776/v3
$ kubectl -n openstack get restdefinitions
$ kubectl get crd volumes.blockstorage.openstack.krateo.io volumeconfigurations.blockstorage.openstack.krateo.io
```

The log line's format is the proxy's (`openstack-auth-proxy.py`); the endpoint shown is what the
blueprint's catalog holds. If the endpoint ends in `/v3/<project id>`, set `authBridge.upstreamEndpoint`
to the `/v3` root.

## Create volumes

```console
$ kubectl apply -f examples/bootable-volume/volumes.yaml
```

The `VolumeConfiguration` names the caller's token, which the bridge requires; the install above made its Secret
([configuration](configuration.md#volumeconfiguration)).

## Wait for `available`

`Ready` means the volume exists. Wait on Cinder's own status before you boot from or attach a volume:

```console
$ kubectl -n openstack wait volumes.blockstorage.openstack.krateo.io/boot-volume \
    --for=jsonpath='{.status.volume.status}'=available --timeout=15m
```

If it stops at `error`, Cinder failed to create it (no space, the image could not be copied). The CR
stays `Ready`: it reports that the volume exists. Read `cinder-volume`'s log, delete the CR and fix the
cause.

## Change a volume

A changed `spec.volume.name` or `spec.volume.description` is sent to Cinder. A change to `size`, `imageRef`,
`volume_type` or `availability_zone` is refused once the volume exists, with a message that names the field. Set an empty
string to clear a description.

## Delete

```console
$ kubectl -n openstack delete volumes.blockstorage.openstack.krateo.io data-volume
```

The CR stays until Cinder's get answers `404`. Cinder refuses to delete an attached volume, one with
snapshots or one in migration; the CR then stays and the delete is retried. Detach first: delete the nova
attachment, then the Instance, then the Volume.

## Troubleshooting

- **The auth-bridge is not Ready:** its probe is `GET /_bridge/ready`, which the proxy answers itself, so the proxy isn't
  running or can't mount the Secret with `clouds.yaml`. Look at the pod's events and its log.
- **The auth-bridge is Ready, but resources aren't:** read their conditions. 401 means the `tokenRef` of their
  Configuration doesn't name an accepted token ([configuration](configuration.md#chart-values), "The caller's token"). 503
  means Keystone refuses the login or can't be reached; the proxy's log and `GET /_bridge/auth` say which.
- **An object is not Ready with `SpecChangeOutsideCompareScope` on `X-Openstack-Request-Id`:** the request id was added or
  changed after the object was created. Take the change back.
- **A Volume shows a not-up-to-date condition on `volume_type`:** the spec names the type by ID, and
  Cinder reports it by name. Use the name.
- **A Volume came back after it was deleted in Cinder:** expected while its CR exists. The get answered
  `404`, and the controller read that as "create it".
- **A Volume stays at `CreateOutcomeUnanswerable`:** see the next section.

## A volume that stays at `CreateOutcomeUnanswerable`

When the order for a volume gets no clear answer, the controller doesn't send it again: the volume may exist, and a second one
would be made. This happens when the connection breaks, when Cinder or the auth-bridge answers 5xx, and when Keystone refuses the
login of the auth-bridge (503). Cinder has no unique names, so the controller can't look for the volume itself. The object is then
`Ready=False` with the reason `CreateOutcomeUnanswerable`, also after the cause is gone. Correct the cause first, then:

1. Look in Cinder for a volume with that name that no other object holds: `openstack volume list --name <name> --long`.
2. **No such volume:** remove the mark, and the order is sent again.

   ```console
   $ kubectl -n <namespace> annotate volume.blockstorage.openstack.krateo.io <object> krateo.io/external-create-pending-
   ```

   Or delete the object and apply it again.
3. **The volume is there:** delete it in Cinder, then do step 2. If the object is deleted instead, the volume stays in Cinder.

A 401 from the auth-bridge isn't such a case: nothing was created, and the order is sent again by itself.
