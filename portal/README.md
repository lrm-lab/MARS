# MARS Web

The signed-in owner of a writable user space can create private notes. An ambiguous save retries the identical request ID. Group publication stays a separate preview and confirmation. The hosted API has no browser endpoints for editing, deleting or restoring private versions, or reading the full body of a specific publication. The portal never substitutes a local record or mutable group detail.

This is the static workspace UI. Build with Node 24 and Bun 1.4.5 from this directory.

```sh
bun install --frozen-lockfile --ignore-scripts
npm run build
# Set LEDGER_PLAYWRIGHT to a local Playwright installation with Chromium, as in CI.
npm test
```

The hosted image redirects the root to `/app/`. Ordinary sign-in returns there. For a group page or join link with canonical workspace and space UUIDs, the portal supplies an internal `return_to` path to the MARS login endpoint. The server binds it to the one-time five-minute flow. A callback in another tab works if the same browser still has the flow cookie. A new sign-in replaces that cookie. Other invitations still use the original tab. A legacy `#workspace=…&member=…&kind=…&role=…` link suggests a user or ordinary Agent only. The owner must choose a group and confirm. App read grants remain separate. New `#/join/…` links let a person ask for owner approval.

For group links, the server derives CoForge's optional `workspace_hint` from the validated workspace UUID. It keeps the group and route in MARS. A remembered eligible workspace can open directly. If CoForge returns a different workspace, or the group is missing from the signed-in account's spaces, the retry link uses `retry_to` instead of `return_to`. It accepts the same routes and sets `prompt=select_account` to show the authorization page even for a single remembered workspace. Sign out there to use another account. Only the returned identity and current grants determine access.

Chromium tests exercise the built assets with simulated API responses. A second test runs Python 3 and the hosted handler on loopback with two synthetic identities and a temporary SQLite catalog. It enables published-only device grants in that fixture. They cover 390 and 1440 px, keyboard and touch, both themes, old invitations, account changes, late replies and deep links. Set MARS_SHOTS to an existing directory to save screenshots.

## Personal Web entry

After the build, start the existing local ledger server and open /app/local.html?space=default#/overview. The local-only dist-local directory is served through the same browser checks as /. The hosted dist directory contains no local build. The classic page continues to work even if neither build exists.

The local entry reuses the working overview, topics, conversations, library, Q&A, context, import and backup renderers in web/app.js. It maintains the original Chinese labels. Return to the classic page with the same Space and selection using the sidebar. Optional LocalMemories.tsx and LocalGraph.tsx default exports receive LocalProps from local-api.ts. When absent the original memory and graph renderers remain available. Use request for Space-bound queries and api for writes. Supply the active space for writes requiring a space. A route change invalidates the former panel's responses.

From the repository root run MARS_LOCAL_WEB=1 node tests/web_smoke.mjs and MARS_LOCAL_WEB=1 node tests/deep_web.mjs after the build with the same Playwright configuration as above. The tests use temporary data and a simulated model. Do not point this local entry at a hosted API.

Open `/app/local.html?space=default#/graph` for the local knowledge graph. Select a node with the keyboard or list, follow the evidence, and close the dialog to retain the filter and map position. The date uses local end of day. Event time includes later judgments. Recorded time excludes subsequently edited records. Historical filters hide decision controls on that timeline. Topic synthesis, groups, evolution, review and drafts reuse the original forms. The hosted portal has no native graph access.

Run `node graph.test.mjs` in this directory after building. It compares both entries on one temporary ledger and exercises project separation, late entries, repeated confirmations, conflict preview and undo, paging, evidence navigation and loss of access.

Open `/app/local.html?space=default#/memories` for long-term memory. Use the original form to create and edit, and compare a previous version against the current one. Adopting a version opens the editor and requires Save. It copies title, body, kind and tags, retaining the current source, event time and pin. Previous versions from another space are omitted. This entry supports confirmed deletion, not archiving. Local edit, pin and delete compare the original space and modification timestamp inside the write transaction. Existing clients can omit the two preconditions.

Run `node records.test.mjs` after building to exercise both pages with one data directory, including concurrent edits, stale deletion, source links and switching records. Use the sidebar to return to the classic entry.

## Integration

The hosted image serves dist at /app/ in hosted mode. Registration mode returns 503 here. Unknown asset and API paths keep their own error statuses. Keep /, /coforge/ routes and the public App manifest on the existing service. For a group or join link, MARS sends the validated workspace UUID as `workspace_hint` and keeps the group route on the server. CoForge controls eligibility, selection and consent. A mismatch shows the target UUID. Use **Choose workspace or switch account** to reopen the authorization page, even with one remembered workspace. The portal checks the current workspace before listing spaces, then checks group access before fetching records.

Use /app/#/w/:workspace/:space/memory, /access or /clients as the last segment. A hash refresh requests /app/ from the server. Identity comes from /coforge/session. Deep links select only spaces in the current user's list. The workspace and member headers are preconditions checked by the service. They cannot confer access.

Memory.tsx receives PanelProps from api.ts. Management.tsx also receives page. Use request for same-origin /coforge/ calls and include workspace, subject and space in query keys. Panel changes abort outstanding requests. A hidden tab unmounts its panel, including any unsaved input, and checks the session again on return. The memory panel searches private records or published conclusions within the selected space. Shared details use the published excerpt and provenance from the same search result. If the version changes, search again. Never fill missing publication text from ordinary mutable entries. Private owners write a separate conclusion and review recipients before publication. A roster change requires another preview and explicit confirmation.

## Managing access

Group owners can review human applications and separately revoke member, ordinary Agent and App reader grants. A request link selects a group ID and workspace, never an identity or permission. The applicant must sign in, check the target and submit. Approval is bound to the exact application. This requires the applications API in #20. Default team sources stay off without verified ownership.

The Clients tab lists the current user's own connections. Each new Pi or Codex grant requests only published conclusions in the selected shared group, using #16 with its explicit server opt-in. If unavailable there is no fallback to broader access. Store the one-time value before switching tabs. Hidden or unmounted panels discard it. Revoking one device uses its grant ID. Legacy grants keep their original access.

Run node management.test.mjs from this directory after building, or use npm test to include navigation, legacy invitations and search. These Chromium tests use simulated API results.

### Team source adapter

The portal defaults to native team memory. A saved preference never authorizes access, changes a private preference or proves that the host has applied the choice. The deployed browser login currently has no Agent session adapter. Without one the control stays unavailable.

A trusted server adapter on `browser_login.team_sources` provides four operations.

- `candidates(issuer, workspace, owner)` lists candidate Agent IDs and labels from server-held sessions. Labels are for display only.
- `live_userinfo(binding)` reads fresh information for the bound Agent, including its human owner. Each list, read, preview and confirmation verifies ownership. A stale identity snapshot cannot authorize a switch.
- `restart_required(binding, source, space)` returns the host's decision before confirmation. An unknown decision prevents saving.
- `receipt(binding, revision)` supplies authenticated team status. Only a matching receipt can confirm activation.

The group must be available to both the human and the ordinary Agent. App reader grants alone do not qualify. Selecting a source never triggers automatic recall. Keep using explicit Space queries for published content when the full audience cannot be verified. Runtime readers must recheck authorization for each query.

After building the portal, run `python3 tests/team_source_smoke.py` and `python3 tests/team_source_browser.py` from the repository root. Set LEDGER_PLAYWRIGHT to the installed Playwright module path. These tests use synthetic identities, temporary SQLite databases and loopback HTTP.

## Personal overview

Open the overview in a hosted user space you own at `/app/#/w/{workspace}/{space}/overview`.
It uses the owner-only `personal-overview` endpoint. The shared overview uses the
separate group projection. Only current memories have a hosted personal count.
The three unavailable collections and missing connector activity are shown
separately from an empty collection. Follow a source to filter the list or
open a record to check its current ID and version. Device grants show authorization only.

The local workbench at `/app/local.html?space=default#/overview` keeps all four
collection links. Source counts are conversations in this space. Last activity is the latest
connector report or successful conversation import across the local database.
It cannot establish whether a device is online. Both workbenches use `order=recent` by default.
Pinned order is an explicit choice. Searches and existing collection views
keep their original order. Build with the matching server support for
`personal-overview` and local `search?order=recent`. Run `npm test` from this
directory after building. It includes `overview.test.mjs`, which uses a
temporary local database and synthetic records.
