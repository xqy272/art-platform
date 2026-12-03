---
name: local-art-workbench
description: Produce, revise, review and export 2D game art through the local art workbench MCP or CLI using persistent projects and editable asset versions. Use for making game assets with this platform; excludes modifying the platform source or generating whole games.
---

# Local art workbench

Use the running platform's production methods and persistent work IDs. Its browser,
CLI and MCP share the same project, candidates, adoption and delivery records.
Read the actual method catalog rather than assuming that a configured model
supports reference editing, video, alpha or a particular source format.

Call art_workspace with detail=summary and art_projects first. Use the chosen project or create one
with art_project; read art_snapshot to locate its adopted versions, open work and
references. Preserve the user's existing workflow and service choices.

For a new asset, identify its game use, display scale, style/identity references,
output type and editable source needs. Resolve only the missing information that
would change production. Call art_methods, choose a verified suitable method and
use art_submit directly. Use local deterministic methods when they fit, including
importing a known source. Do not route an external Agent's tool request through
another internal Agent by default.

Pass project_id to art_methods to include only that project's published cases.
Use art_method_stage with a query for short scoped summaries; then request an
exact pack_id/version and prepare/execute/review/revise phase. Keep the returned
package hash with your production input. Executor versions and guidance package
versions are separate. Never upgrade existing work by changing a global default.
The CLI equivalents are methods --project-id and method-stage.

For revisions, submit the exact base version and the required part, action,
direction, frame interval or mask supported by the method. Keep other units and
hard-preserved pixels unchanged. A newly opened preview does not change the
modification base. If the selected tool cannot honor the reference or preserve
region, retain the original and explain the available editing route.

Track the returned work ID with art_work. Distinguish queued/running, existing
results, failures and remote acceptance still being reconciled. Before steering
read plan_rev, then send art_control with action=steer and seen_plan_rev. To stop
persistent production use action=stop; cancelling an MCP request only stops
waiting for that request. Do not submit a replacement remote request for an
unknown acceptance state.

Every write uses one command_key and the observed workspace_epoch. Preserve both
with the command body when retrying an uncertain response. If the workspace
changes, stop replay and read its state. Inspect proposal_hash and specific
generation scope before art_approve; only set user_confirmed=true when the user
has authorized that actual proposal within its service and budget. Do not infer
approval from a broad creative request.

Review fixed candidates at the intended game scale and background. For animation,
inspect actual timing, events, anchors, identity and the unchanged actions. For
pixel assets check grid, palette and sampling; for effects check alpha/blend and
each phase; for tiles/UI inspect adjacency, margins and states. Read art_version
with detail=summary first; request detail=full only when actual frame hashes,
timing records or editable source links are needed. A generated image or API
success alone does not establish production or engine usability.

Use art_review (CLI review) to persist a verdict and exact version/scope without
changing adoption. Report whether your observation is technical inspection,
visual review or actual engine consumption. The built-in Agent's waiting turns
and model choices do not apply to direct external art_submit calls; the shared
work order and provider approval/budget contracts do.

Adopt only the version the user chose, with art_adopt and the snapshot's observed
expected_rev. On conflict compare current adoption to the candidate before
resubmitting. New candidates do not automatically replace adopted work.
art_export freezes a specific version without changing adoption; preserve its
download URL and content hash. Explain actual limitations and leave unverified
engine/format support marked as such.
