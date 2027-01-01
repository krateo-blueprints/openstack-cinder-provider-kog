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
