---
type: API
title: openstack-cinder-provider-kog — api
description: The CRDs openstack-cinder-provider-kog makes oasgen-provider generate — Volume at blockstorage.openstack.krateo.io/v3-0 and VolumeConfiguration at v1alpha1 — and the CompositionDefinition's Composition kind.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog
tags:
  - krateo
  - kog
  - crd
  - api
timestamp: 2026-11-25T00:00:00Z
---

# API

Use fully qualified names with kubectl: `volumes.blockstorage.openstack.krateo.io`. Another CRD may
also be called `volumes`.

What follows is the output of oasgen-render 0.80.0 and 0.93.0 for this chart, read on 2026-11-25
(`hack/render-check.py`).

## Volume

- **Group, version, kind:** `blockstorage.openstack.krateo.io`, `v3-0`, `Volume`. The version comes from
  the document's `info.version`, `"3.0"`.
- **Scope:** Namespaced. Plural `volumes`, singular `volume`.

### spec

| Field | Type | Required | Notes |
|---|---|---|---|
| `configurationRef.name` | string | yes | the `VolumeConfiguration` |
| `configurationRef.namespace` | string | no | defaults to the Volume's namespace |
| `volume.size` | integer, minimum 1 | yes | GiB |
| `volume.name` | string, max 255 | no | |
| `volume.description` | string, max 255 | no | |
| `volume.imageRef` | string, max 255 | no | a Glance image id; makes the volume bootable |
| `volume.volume_type` | string, max 255 | no | give the name; Cinder reports the type by name |
| `volume.availability_zone` | string, 1-255 | no | |
| `X-Openstack-Request-Id` | string, `req-` and a UUID | no | see "Request id" below |

`name` and `description` can be changed; the other fields of `volume` are fixed once the volume exists (`createOnlyPolicy`).
`spec.volume` is sent whole as the create body, `{"volume": {...}}`.

### status

Filled from the create response, then from every get.

| Field | Type | Notes |
|---|---|---|
| `volume.id` | string | the get and delete paths read it |
| `volume.name` | string, nullable | null when created without a name |
| `volume.status` | string | `creating`, `downloading`, `available`, `in-use`, `error`, ... |
| `volume.size` | integer | GiB |
| `volume.bootable` | string | `"true"` or `"false"` |
| `volume.attachments` | array | items: `id`, `attachment_id`, `volume_id`, `server_id`, `host_name`, `device`, `attached_at` |
| `volume.volume_type` | string, nullable | the type's name |
| `volume.availability_zone` | string, nullable | |

These lists are fixed once installed: oasgen-provider makes `identifiers` immutable and
`additionalStatusFields` append-only. A later version can add a status field, never remove one.

### Verbs

| Action | Request | Success |
|---|---|---|
| create | `POST /volumes` with `{"volume": spec.volume}` | `202` with the volume |
| get | `GET /volumes/{status.volume.id}` | `200`; `404` means absent |
| update | `PUT /volumes/{status.volume.id}` with `name` and `description` | `200` with the volume |
| delete | `DELETE /volumes/{status.volume.id}` | `202`; the CR stays until the get answers `404` |

## Request id

Both kinds have the optional field `spec.X-Openstack-Request-Id`: `req-` followed by a UUID. It is sent as the header of the
same name with the calls that create, change and delete the resource, and OpenStack records it as the global request id next
to its own, so those calls can be found in its records. The periodic reads don't carry it. Anyone who may write the object can
put any id in it: it is a label for finding records, not a proof of who asked.

Set it when you create the object. Added or changed later it is never sent, and the object is not `Ready`
(`SpecChangeOutsideCompareScope`) until the change is taken back.

## VolumeMetadataItem

One metadata key of one volume, `blockstorage.openstack.krateo.io/v3-0`. Source:
`chart/assets/volume-metadata-item.yaml`.

| spec | |
|------|---|
| `volume_id` | The volume's id, for example a `Volume`'s `status.volume.id`: letters, digits and `-`. Immutable. |
| `key` | The key. Letters, digits and `-_:.`, 1 to 255 characters, and not `.` or `..`. Cinder also allows a space and `/`, but the key is the last segment of the URL path: these need escaping there, and `.`/`..` are dot segments an HTTP client resolves (`.../metadata/..` would address the volume itself). Immutable: a different key is a different CR. |
| `value` | A string of at most 255 characters. Changing it updates the key in place. |

| Verb | Call |
|------|------|
| create, update | `PUT /volumes/{volume_id}/metadata/{key}` with `{"meta": {"<key>": "<value>"}}` (a requestTransform builds it) |
| get | `GET /volumes/{volume_id}/metadata/{key}`; 404 is absent. A responseTransform flattens the answer to `{key, value}`, so a value changed by hand is drift and is put back. |
| delete | `DELETE /volumes/{volume_id}/metadata/{key}`; a 404 means the key or the volume is already gone. |

**Who owns what.** A `VolumeMetadataItem` owns its one key, and nothing else. Keys set by anyone else on the
same volume are never read for writing, changed or removed; the whole-map calls (`PUT`/`POST .../metadata`)
are never made. The platform's keys are managed only through `VolumeMetadataItem`: do not also set them in
`Volume.spec.volume.metadata`.

**A key that existed before the CR.** If someone had already set the key by hand, the CR takes it over: the
next reconcile writes the CR's value, and deleting the CR removes the key, including a value that predates it.
Choose keys the platform owns.

There is no status field: the observe is reshaped by a transform, so the CR's state is in its conditions.

## VolumeConfiguration

`blockstorage.openstack.krateo.io/v1alpha1`. `spec.authentication.bearer.tokenRef` (`name`, `namespace`,
`key`, all required). It names the caller's token, which the auth-bridge checks
([configuration](configuration.md#volumeconfiguration)). `VolumeMetadataItemConfiguration` has the same shape.

## The Composition kind

Registering `compositiondefinition.yaml` serves `composition.krateo.io/v<version with dashes>`, Kind
`OpenstackCinderProviderKog` (chart 0.3.0 serves `v0-3-0`). Its `spec` is the chart's values.
