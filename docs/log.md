---
type: Log
title: openstack-cinder-provider-kog — log
description: Curated history of openstack-cinder-provider-kog — notable changes and decisions, not a generated changelog.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog
tags:
  - log
  - history
timestamp: 2026-11-25T00:00:00Z
---

# Log

Release notes live in GitHub Releases.

## 0.3.0: a changed name or description reaches Cinder, and the auth-bridge can require the caller's token

Update an installation in this order: oasgen-provider, the callers' token, this chart, one restart of the volume
controller. The README has the steps.

### A changed name or description reaches Cinder

- **Why:** `Volume` had no update verb, so an edit never reached OpenStack.
- **What:** `PUT /volumes/{volume_id}` with `name` and `description`, `compareScope: updatable`, and a
  ValidatingAdmissionPolicy (`createOnlyPolicy`) that refuses, by name, what an update cannot carry. Needs
  oasgen-provider 1.1.0 or later for the update, and Kubernetes 1.30 for the policy.
- **Upgrade:** restart the volume controller once; a running one doesn't use a verb that was added later (README).
- **Gate:** `hack/validate-create-only-fields.py`.

### The request id

- **What:** the optional field `spec.X-Openstack-Request-Id` on both kinds. OpenStack writes it into its own records as the
  global request id of the calls that create, change and delete the resource.
- **Limit:** set it when you create the object. Added or changed later it is never sent, and the object is not `Ready`
  (`SpecChangeOutsideCompareScope`) until the change is taken back.

### The caller's token of the auth-bridge

- **What:** the auth-bridge can require the caller's token (`authBridge.callerToken`), and does by default. A Job of the chart makes the
  Secret once; or you name one of your own. See "The caller's token" in [configuration.md](configuration.md).
- **Breaking:** with the default, a request without an accepted token gets 401. A Configuration whose `tokenRef` names another value stops
  working at the upgrade, until it is changed. `authBridge.callerToken.required: false` keeps the earlier behaviour.
- **Upgrading:** point the `tokenRef` of every Configuration at that Secret. configuration.md has the steps, one of them without a gap.
- **Also:** the auth-bridge passes the caller's `X-Openstack-Request-Id` on to OpenStack.
- **The same bridge as the sibling KOGs:** `clouds.yaml` is re-read while it runs, it waits after Keystone refused the credentials
  (`authBridge.credentialRetrySeconds`), and the readiness probe is `GET /_bridge/ready`. So its pod is `Ready` also while
  Cinder can't be reached or Keystone refuses the login, and `helm --wait` no longer shows such a failure; `GET /_bridge/auth`
  with the caller's token does (200 or 503).
- **Corrected:** the bridge accepts only request paths that begin with a slash, and ends an interrupted upload. And a refused caller is told that the connection ends
  (`Connection: close`). Otherwise the controller could send its next create on a connection that was being closed. It got no
  answer then, and the object stayed at `CreateOutcomeUnanswerable` for good, also with the right token.

## 0.2.2: the ConfigMap of `VolumeMetadataItem` survives going back a version

- **Why:** going back to a chart before 0.2.0 while `VolumeMetadataItem` objects exist left them in deletion for good
  (`configmaps "<release>-volume-metadata-item" not found`). The older chart does not have the kind, so Helm removed its ConfigMap,
  and the controller reads that document for the delete call. Everything else the delete needs stays: oasgen-provider
  holds the RestDefinition, the CRD, the controller and its rights until the last object is gone, and the auth-bridge,
  the credentials and the `VolumeMetadataItemConfiguration` belong to both versions or to the installation.
- **What:** `helm.sh/resource-policy: keep` on that ConfigMap. It also stays after an uninstall; the README says how to
  remove it. The kind, its CRD and the calls to OpenStack do not change.
- **Gate:** `hack/validate-kept-configmaps.py` refuses a kind added after 0.1.0 whose ConfigMap is not kept.

## 0.2.1: an upgrade from 0.1.x keeps the installation's own API group (#14)

`restdefinitions.volume_metadata_item.resourceGroup` is empty by default now, which means the group of `volume`. With 0.2.0 an
installation with its own groups could end up with `VolumeMetadataItem` in `blockstorage.openstack.krateo.io` and stay at
`ResourceGroup is immutable`. The CRDs themselves don't change.

- An installation that installed 0.2.0 with its own group for `volume` and none for `volume_metadata_item` keeps
  `VolumeMetadataItem` in `blockstorage.openstack.krateo.io`; the upgrade is clean, and the kind does not move.
- An installation that is already stuck at `ResourceGroup is immutable` is not repaired by the upgrade.
- To go back to 0.1.x, delete the `VolumeMetadataItem` objects first.

## 0.2.0: `VolumeMetadataItem`, one metadata key per CR (#12)

- **Why:** a platform copies its tags (cost centre, owner, environment) onto volumes that other people also label.
  The volume's own metadata map would replace every key on update, so it cannot leave other keys alone.
- **What:** a new kind on Cinder's per-key endpoints (`PUT`/`GET`/`DELETE /volumes/{volume_id}/metadata/{key}`); a
  requestTransform builds `{"meta": {key: value}}`, a responseTransform flattens the answer for the drift compare.
  The key accepts letters, digits and `-_:.`, never `.` or `..` (a URL path segment an HTTP client would resolve,
  found in review). A minor bump: a new kind, `Volume` is unchanged.
- **Measured:** against a stateful stand-in at oasgen-provider 1.18.0 (`hack/tag-standin`) and on a real
  OpenStack (openstack-neutron-operator-kog `hack/tag-proof`).

## 2026-11-25: pre-releases

- **Why:** run B must install an untagged commit through the normal CompositionDefinition path, and release-oci cannot:
  its preflight and index gate refuse any version that is not plain `X.Y.Z`.
- **What:** `prerelease.yaml` (dispatch only) pushes `X.Y.Z-main.g<sha7>` or `-dev.g<sha7>` to GHCR and attaches the
  stamped CompositionDefinition and examples as a run artifact. `hack/release-version.sh` defines both shapes;
  `hack/release-preflight` now refuses a pre-release version. Adapted from rook-ceph-blueprint `2f4ce94`.
- **Gate:** `hack/validate-prerelease-channel.py`: no path to the index, a release or a tag; permissions exactly
  `contents: read` + `packages: write`; each check proven on a mutated copy.

## 2026-11-25: first version (0.1.0, unreleased)

- **Why:** krateo-openstack-blueprint #308 (Ceph storage) passed its first live run: cinder and glance
  store in Ceph on GKE. Its acceptance needs volumes created through KOG controllers, and Diego decided to
  build a cinder KOG. Run B will create a bootable Volume from an image, boot a nova-kog Instance from it
  and attach a second Volume.
- **What:** one kind, `Volume`, with create, get and delete over Cinder v3 `/volumes`. The OpenAPI subset
  was read from cinder stable/2026.1 and the api-ref. The auth-bridge script is glance-kog's, unchanged.
- **Decisions:** project-less URLs; service type `block-storage`; no update verb; no findby; Ready means
  "exists". Each is in [overview](overview.md) with its source.
- **Gates:** the create response must carry every status path a get or delete reads
  (`hack/validate-create-returns-get-id.py`, new); block-style YAML (`hack/check-yaml-block-style.py`,
  new); glance-kog's status-field and findby gates; a render through oasgen-render 0.80.0 and 0.93.0.
- **Not yet done:** any run on a cluster.
