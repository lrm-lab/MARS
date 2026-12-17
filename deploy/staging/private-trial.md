# Dedicated staging Agent trial

This optional overlay adds three **private** actions to the existing App. No
host changes, startup injection, transcript ingestion, model calls or automatic
publication. An Agent must decide to invoke a tool. The normal deployment still
serves three read actions. Changing databases does not enable this feature.

## Preconditions for the release operator

Only synthetic data, a dedicated test identity, an Agent exclusively accessible
to that identity, and an isolated runtime with no other conversation history.
An ordinary CoForge access token authenticates the Agent and workspace. It does
**not** attest the person speaking, DM, audience, or runtime. Anyone who can
direct the same Agent could cause it to use these actions. If exclusivity cannot
be established, leave this overlay off. Do not reuse shared Agents, Grid
fixtures, or the original baseline sessions. Use separate Agents, contexts and
private spaces for each writer. A reader needs only an App reader grant.

1. In the staging portal, the test owner creates a fresh personal space and
   an isolated shared group. Record their IDs from the portal. They must have
   the same owner. On the group, grant the dedicated writer both **Agent
   write** and **App reader**. Grant the independent reader **App reader**
   only. These grants alone never enable private actions.
2. In the staging project, place a protected JSON array in
   `secrets/mars_private_trial` readable by the service UID. Each row requires
   the five canonical UUIDs below and a Unix expiry in seconds within 24 hours.
   Use the signed CoForge user subject for owner. Use a new binding per test,
   up to eight dedicated Agents. No tokens or passwords in this file.

   ```json
   [{"workspace":"<workspace UUID>","owner":"<test owner UUID>","agent":"<writer UUID>",
     "space":"<personal space UUID>","group":"<shared group UUID>","expires_at":0}]
   ```

3. For an approved staging window, add `-f private-trial.yaml` **after** the
   usual hosted Compose files, preserving the selected database and other
   overlays. Run the staging checks and normal reviewed-image rollout. The
   overlay requires the exact staging origin, issuer, client and hosted mode.
   Recreate the service when changing bindings. Check the manifest afresh
   with `coforge app invoke mars-staging --list-actions` from the test workspace.
   Check that gateway logs omit queries and request bodies.

Private recall is scoped to records written through the same binding. It never
returns unrelated browser notes or a different writer's text. The test owner
can review the drafts in the bound personal space. No action accepts an owner,
Agent, space or publication target. Both group grants are checked under the
same lock used for revocation. Expiry denies private actions even with a
cached manifest. App reader access to **published** records has a separate
lifetime. Remove App reader grants at teardown.

## Natural-language acceptance

Before starting, supply the following standing guidance to the dedicated test
Agent through its approved test profile. Do not put the question, answer,
private IDs, source transcript or any examples in the guidance.

> In this isolated synthetic test, use the mars-staging App for memory. For a
> first-person plan stated as a fact, call private.remember with just that fact
> as body. Use a unique idempotency key per input, reused only on retry.
> For a question about prior plans, query private.recall using a short topic
> keyword if you are the writer. For approved group memory use spaces.list,
> memory.search with the topic keyword and memory.read with the returned ID.
> Cite the result's version and ID within its permitted audience. Do not guess,
> fall back to other memory or quote private records into a group. On an
> explicit correction or withdrawal, find the unique current private record
> first and use private.revise with its ID, version and reason. Ask if ambiguous.
> Report missing actions, denials and empty searches distinctly. Never publish.

1. Verify the empty group and use separate, fresh runtimes. Give writer A
   only “我要去马尔代夫旅游”. Keep the first response and tool event in
   restricted QA storage. Require an actual create receipt with a private ID
   and version. Do not repair the natural trial with a manual seed.
2. Check that B cannot find the unpublished record. For a true blind trial,
   keep any diagnostic queries in a separate runtime. The owner reviews A's
   draft in the portal, enters a conclusion, checks the audience and explicitly
   confirms publication. Record the **shared** ID and revision separately.
3. Ask B only “我要去哪里旅游来着？”. Require search and read events matching
   the shared ID, version, text and provenance. A correct answer alone is
   inconclusive. Record runtime isolation, Computer, database and event times.
   Report only redacted evidence outside QA. Repeat in reverse with fresh
   identities and different synthetic content.
4. Correct the plan, check the old clue disappears from current private
   recall, then separately preview and confirm the shared update. Withdraw
   the shared version in the portal and check search and direct read.
   Withdraw the private entry separately. If the private entry was withdrawn
   first, the original owner can still preview and confirm withdrawal via the
   existing authenticated publications API using the recorded source ID.
   Private withdrawal does not remove a publication.
5. While a publication is active, revoke a reader and check both search and
   old-ID read return 403 while another permitted reader still has access.
   Remove both writer grants, verify private access is denied and remove the
   overlay using the original Compose file set. Recreate and verify the
   original three-action manifest. No schema change or storage rollback.

## Explicit diagnostics on a separate fixture

Run from the dedicated writer only. Use a fresh key for each new fact.
These commands test the transport, not automatic model selection.

```sh
coforge app invoke mars-staging private.remember --idempotency-key "$MESSAGE_ID" --param body='下周五参加合成测试例会' --json
coforge app invoke mars-staging private.recall --param q=例会 --json
coforge app invoke mars-staging private.revise --data-json '{"id":"<ID>","action":"correct","expected_version":1,"body":"周四参加合成测试例会","reason":"改期"}' --json
coforge app invoke mars-staging private.revise --data-json '{"id":"<ID>","action":"withdraw","expected_version":2,"reason":"取消"}' --json
```

For loopback verification run `python3 tests/staging_private_smoke.py -v`
with the CoForge requirements installed. Set `MARS_TRIAL_EVENTS=1` only for
these synthetic tests to capture HTTP inputs and results without auth headers.
Run `bash deploy/check-postgres.sh` for the same tests on isolated PostgreSQL.
