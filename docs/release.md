---
type: Runbook
title: openstack-cinder-provider-kog — release
description: How a release ships — one plain X.Y.Z tag runs the shared release-oci 2.1.0, which pushes the chart with its CompositionDefinition to GHCR and indexes the same bytes in the krateo-blueprints helm index, blueprints channel.
resource: oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog
tags:
  - release
  - oci
  - ghcr
  - chart
timestamp: 2026-11-25T00:00:00Z
---

# Release

One plain `X.Y.Z` tag (no `v`) on `main` releases the chart. `release-oci.yaml` and `release-notes.yaml`
trigger on it.

## Before the tag

1. Bump `examples/composition/composition.yaml` to `composition.krateo.io/v<X>-<Y>-<Z>`. Nothing stamps
   examples, and `hack/release-preflight` refuses the release when the example names another version.
2. Merge. The commit must have a successful `lint.yaml` run: the release refuses it otherwise
   (PUBLISHING.md rule 10).
3. Rehearse: dispatch `release-oci.yaml` on `main` with `chart_version` set and `dry_run` checked (the
   default). A dispatch without a version is refused, because its ref is a branch.

## What the tag does

1. **preflight** (this repository): the commit passed lint; `chart/Chart.yaml` has `version` and
   `appVersion` set to `CHART_VERSION`; the CompositionDefinition installs `CHART_VERSION`.
2. **release-oci 2.1.0** (krateo-platformops/.github, pinned by SHA):
   - runs the shared release preflight: a plain `X.Y.Z` (rule 13) and `hack/release-preflight <version>`;
   - checks `CHARTS_PUBLISH_TOKEN` for presence and shape;
   - stamps `CHART_VERSION`, copies `compositiondefinition.yaml` from the repository root into the chart
     and verifies it installs `oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog` at
     this version (`ship-cd.sh`);
   - runs the index content gate for channel `blueprints`;
   - pushes to GHCR, pulls the chart back and indexes those bytes through publish-chart.
3. **release-notes** writes the release body.

## The channel

`blueprints`. The package carries `values.schema.json` and a CompositionDefinition, and the index gate
puts such a chart there (PUBLISHING.md rule 2). Checked locally on 2026-11-25 with a copy of the
index gate (`.github/actions/index-gate/gate.sh` at krateo-blueprints/charts main, its GNU-tar member
pattern adapted to BSD tar): a stamped 0.1.0 package with the CompositionDefinition inside passes for
`blueprints` and is refused for `operators`.

## After the tag

- The CompositionDefinition to register is the one inside the released chart:
  `helm pull oci://ghcr.io/krateo-blueprints/charts/openstack-cinder-provider-kog --version X.Y.Z --untar`.
- There is no separate release asset for it.

## Pre-releases

A live test (krateo-openstack-blueprint #308 run B) installs a commit before it is tagged. `prerelease.yaml`
publishes one, to GHCR only, through the same shared `release-oci` as a release, with `index_channel: none`. It is
ported from krateo-blueprints/openstack-nova-operator-kog's `prerelease.yaml` (itself adapted from this repository's
earlier one and krateo-blueprints/rook-ceph-blueprint at `2f4ce94`).

Run it. A dispatch is a dry run unless `dry_run` is set to `false`:

```console
$ gh workflow run prerelease.yaml -R krateo-blueprints/openstack-cinder-provider-kog -f ref=main -f dry_run=false
$ gh run download <run id> -R krateo-blueprints/openstack-cinder-provider-kog -n prerelease-<version> -D ./prerelease
$ kubectl apply -f ./prerelease/compositiondefinition-openstack-cinder-provider-kog.yaml
$ kubectl apply -f ./prerelease/examples/composition.yaml
```

What it does, in three jobs (`derive`, `publish`, `stage`):

- **Version:** `X.Y.Z-main.g<sha7>` for a commit on `main`, `X.Y.Z-dev.g<sha7>` for any other commit
  (`hack/release-version.sh derive`). `X.Y.Z` is the version `examples/composition` serves, or the `base` input. It
  must be newer than every release tag. Whether the commit is on `main` is measured against `origin/main`; a missing
  `origin/main` is refused. A ref that predates the channel (no `hack/release-version.sh`) is refused with a message.
- **One resolution of the ref.** `derive` checks out the `ref` input (a commit, branch or tag) and resolves it once,
  to a full 40-hex SHA. That SHA names the version (`g<sha7>`), is passed to `release-oci` as its `ref` input, and is
  what `stage` checks out. `release-oci` accepts only a full SHA there, so it never re-resolves a moving name, and
  `stage` refuses to attach anything unless `release-oci`'s `resolved_sha` output equals that SHA.
- **Lint first, on every commit:** the commit must have a successful `lint.yaml` run, for a `-main` and a `-dev`
  version alike. `lint.yaml` runs on push to `main` and on pull requests, so both have one; there is no exemption.
- **Pushes:** through the shared `release-oci`, pinned at the same commit as `release-oci.yaml` and called with the
  same inputs (`oci_repo: oci://ghcr.io/krateo-blueprints/charts`, no `chart_root`), plus `index_channel: none`,
  `ref` and an explicit `chart_version`. So the package is what a release of that commit would be: `CHART_VERSION`
  stamped, the root `compositiondefinition.yaml` shipped inside (`ship-cd.sh`), the image gate, the stamp check on the
  package and the registry read-back. That is the repository's one push path. `dry_run` is passed as the literal
  `true` or `false`, **never `auto`**: `auto` publishes only on a push of a tag, so `auto` would rehearse every real
  pre-release and publish nothing, with a green run.
- **`hack/release-preflight`:** `release-oci` runs it with the pre-release version. It accepts a version of the
  pre-release shape only when the shared step exports `ALLOW_PRERELEASE=true`, which it does exactly for
  `index_channel: none`, and then does not compare the examples (they name the release the pre-release precedes; the
  artifact restamps them). With `ALLOW_PRERELEASE` unset or anything but `true`, and for every plain version, it runs
  the release checks unchanged. If the shared step stops exporting it, pre-releases are refused, never releases
  loosened.
- **Run artifact `prerelease-<version>`:** `PRERELEASE.txt` naming the commit and the run; the stamped
  `compositiondefinition-<chart name>.yaml` (a copy of the root `compositiondefinition.yaml`, `CHART_VERSION`
  stamped, then refused if any `CHART_VERSION`, `SOURCE_REF` or `APP_VERSION` survives; the source is never edited);
  `examples/composition` restamped to `composition.krateo.io/v<version, dots as dashes>`, refused if any other
  `composition.krateo.io` apiVersion is left; and `examples/bootable-volume` as it is. The chart name is read from
  `chart/Chart.yaml`. The workflow checks that the CompositionDefinition's version serves exactly the examples'
  apiVersion.

A **dry run** (`release-oci` in `dry-run` mode) skips the GHCR push and nothing else: derive, the ref and lint
checks, `release-oci`'s image gate, preflight and packaging, staging and the attach all run. Its artifact is named
`dryrun-<version>`, and its `PRERELEASE.txt` line 1 is `DRY RUN <version>. NOT PUBLISHED, NOT A RELEASE, NOT IN THE
MARKETPLACE.` with a `chart: NOT PUSHED (dry run), nothing to install` line, so a consumer that matches the
pre-release form exactly rejects it.

What it cannot do:

- **No index:** its one reusable-workflow call is `release-oci` with `index_channel: none`, which skips the collect
  and publish-index jobs, and it passes no secret and holds no `CHARTS_PUBLISH_TOKEN`. The index content gate also
  refuses any version that is not plain `X.Y.Z` (PUBLISHING.md rule 13).
- **No release, no tag:** its permissions are exactly `contents: read` and `packages: write`, and its checkouts keep
  no credential.
- **Not picked by accident:** helm resolves a chart without `--version` to the newest version that is not a
  pre-release, so a pre-release installs only by its exact version.
- **Never released:** a tag runs `release-oci.yaml`, with `index_channel: blueprints`, so the shared release preflight
  refuses a version that is not plain `X.Y.Z` and `hack/release-preflight` refuses it for its shape.

`hack/validate-prerelease-channel.py` checks all of this in `lint.yaml`, runs each script it checks, and proves each
check fires on a mutated copy of `prerelease.yaml` or `hack/release-preflight`.

This workflow no longer calls the chart-push action itself, so repository standard R5 (a failure from charts 1.15.0:
no chart-push, release-preflight or publish-chart call beside `release-oci`) holds.
