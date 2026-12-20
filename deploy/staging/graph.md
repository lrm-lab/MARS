# Published graph trial

The default App and portal have no graph entry. To enable this read-only trial in
a separate approved hosted staging window, append `-f graph.yaml` to the current
Compose file set. Set `MARS_GRAPH_GROUPS` to a comma-separated list of approved
synthetic shared group UUIDs (1–16, no spaces). Keep the exact staging origin,
issuer, client and database overlays. Do not change the CoForge host or enable
model processing. Recreate without the overlay to remove the action and portal
page, and verify the original manifest. No new storage or credentials.

## Verification

1. The owner publishes a conclusion in a test group. Use the same schedule data
   as the personal graph test, e.g. 客户评审会的时间是周三。 Include a second
   record with an explicit relation such as `Atlas -> reviews -> Orion`.
   Keep a distinct private original and an unrelated draft in the same group.
2. Give a separate browser user read access and grant a test Agent App reader
   independently. In the portal choose Knowledge graph, search for an entity or
   relation, open an entity, then follow a publication to its ID, revision and
   text. Confirm the other group and private original are absent. Unlisted groups
   have no graph tab. Verify keyboard navigation, mobile sizing and both themes.
3. Invoke `graph.query` with space, optional q and optional offset. Follow
   `next_offset` for more results. Each page includes up to eight matching
   facts, relationships or unstructured publications. A node with collection
   publication carries a shared ID. Edges point to the corresponding entry.
   Pass its sources item (space, id, revision) to `memory.read` to verify the
   current conclusion. A correction invalidates the old citation (409).
4. Check a different group with no grant (403), withdrawal (no current graph
   node, original read 404), then remove the Agent grant while a publication is
   active (both graph and direct read 403). Revoking the human member separately
   must clear the portal detail on refresh, focus or its next periodic check.

Nodes come only from the current publication join. The portal and Agent share
the same literal search, explicit relations and direct claim parser used by the
local knowledge code. Unstructured conclusions can have no extracted edges.
No model is called. This view excludes private IDs, archived versions, native
team mirrors and unconfirmed group notes. Offset pages reflect current data.
Repeat the search after writes. Graph results do not assert that competing
claims have been resolved.

## Group publication timeline

The portal and the signed `graph.query` action use the same time filters in
graph-enabled groups. The existing read grant is sufficient. No storage change
is required. Without an axis the original update order and source fields remain
unchanged. Refresh the App manifest and check that both optional parameters
are listed before using them.

For example, pass `--param space="$GROUP" --param axis=event`
and `--param until=2026-01-06T00:30:00+08:00` to the action. Keep the same
filters when following `next_offset`. A cutoff requires an axis. With either
axis each source also has `event_time` (null when unconfirmed), `recorded_at`
and `effective_at`. Pass only its `space`, `id` and `revision` to `memory.read`.

- A person who owns the private source and can publish to the group may enter
  an optional event time in the browser's local time zone. Check the offset in
  the preview before confirming. The server normalizes it to UTC and binds it
  to the publication, revision and audience. Each new version needs its own
  confirmation. Omitting the time clears it, including on repeat publication
  and correction. Existing undated publications remain unconfirmed.
- Both graph readers accept axis=event or axis=recorded and optional until
  (an inclusive ISO instant with offset). The browser converts local end of
  day to UTC. Event order uses only the confirmed instant. Undated records
  sort last and drop out with a date filter. Recording order uses the group's
  first publication time. A recording cutoff excludes versions created or
  edited after that instant. Both views use only the current live publication.
  Neither reconstructs an older body. Withdrawal removes the record from both.
- Time filtering precedes evidence pagination. The timeline lists each source
  once per page, so a publication with many relations can span pages. Open its
  ID and revision to recheck the current shared text. The portal discards stale
  detail on refresh, focus or the next 30-second check. The first record in a
  different workspace, private messages and the publisher's version history
  are never fallback sources.

Run python3 tests/hosted_graph_browser.py after building the portal. The
synthetic writer enters 00:30 on January 6 in Shanghai. It falls on January 5
in Los Angeles. Check correction and withdrawal in place and repeat with a
revoked reader. The signed login suite also covers same-title paging, the old
revision conflict, publication confirmation and separate App access.
