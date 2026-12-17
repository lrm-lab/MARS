# Extended private tools for a dedicated staging trial

Use the [private trial](private-trial.md) prerequisites, synthetic fixtures and teardown.
In a separately approved window add `-f private-tools.yaml` after `-f private-trial.yaml`.
Only the hosted MARS process gets `MARS_PRIVATE_TOOLS=enabled`. A missing base trial,
wrong origin or unsupported value stops startup. Verify 12 actions on this candidate,
six with just the base overlay and three without either overlay. Expiration denies
calls even while the manifest remains cached. Recreate after removing both overlays.

## Dedicated writer tests

Keep the original blind question test separate. These are explicit diagnostics.
Use the signed writer, its own fresh space and the synthetic group owned by the
same test user. Check denial with a reader-only Agent and after either grant
is removed. Never send real conversations or file contents. The extended overlay
permits explicit historical access to this binding, including withdrawn facts.
Leave it off when such audit access has not been approved.

1. Use `private.remember` for three different facts. Use `private.read` with
   each returned ID. Compare with `private.working` (up to eight current facts,
   pinned first, most recent first within each set). Browser notes, projects
   and other bindings must stay absent.
2. Call `private.synthesize` with a new idempotency key and a JSON object
   containing a title and 3–12 sources of the form `{"id":"<uuid>","version":1}`.
   It persists a private extractive topic with numbered excerpts of up to 460
   characters each. No model or source transcript is accessed. Pass the topic
   ID to `private.read`. After changing a fact, expect 409 for the stale topic
   and 404 for a withdrawn source. Create a fresh topic from current versions.
   Topics do not participate in normal recall or publication.
3. Correct a fact. Check the previous phrase disappears from current recall.
   Only on explicit audit requests use `private.history` with q and optional
   offset, then `private.read` with id and version. Inspect state and head_state.
   Withdrawal removes the current fact and leaves audit history.
4. Call `private.publication` with the private fact ID. Keep its private
   version and shared revision separate. To prepare a proposal, call
   `private.propose` with the fields below. Target and audience come from
   the binding and current group. Only a count of grants is returned.

   | Action | Fields in addition to id, action, expected_version (private), revision (shared, initially 0) |
   | --- | --- |
   | publish | title, body |
   | correct | title, body, reason |
   | withdraw | reason |

   The result contains the current publication status and an unsent proposal.
   Pass the complete proposal envelope unchanged to the signed-in publisher's
   publications API for preview and again with the returned top-level confirmation.
   Its proof binds the original operation, content, private source/version,
   destination revision, audience and expiry. Changes require a fresh proposal.
   Do not unwrap it as a new manual conclusion. A restart invalidates the proof.
   No publication changes at this step. No member list or confirmation is returned.
   The original publisher must review the conclusion and audience in the portal,
   obtain a fresh preview and explicitly confirm. Use the authenticated publications
   API for withdrawal after a prior private withdrawal as described in the base
   trial. Check the actual shared revision by calling `private.publication`
   again, then verify reader access with `memory.search` and `memory.read`.
   Changing roster or content after the browser preview requires a fresh preview.

Do not record tokens, confirmation values or raw query strings in access logs.
Keep test evidence restricted. Remove both grants and check old IDs after teardown.
