# MARS Web

This is the static workspace UI. Build with Node 24 and Bun 1.4.5 from this directory.

```sh
bun install --frozen-lockfile --ignore-scripts
npm run build
# Set LEDGER_PLAYWRIGHT to a local Playwright installation with Chromium, as in CI.
npm test
```

Chromium tests serve the built assets, the existing hosted page and simulated API responses on a single intercepted origin. They cover 390 and 1440 px, keyboard and touch, both themes, old invitations, account changes, late replies and deep links. Set MARS_SHOTS to an existing directory to save screenshots.

## Integration

Mount the contents of dist at /app/ on the existing MARS origin when releasing this frontend. Do not redirect the entire site to the SPA. The current service image does not include this build. Keep /, /coforge/ routes and the public App manifest on the existing service. The sign-in link opens in a new tab. The callback still returns to / and the classic invitation prefill remains there. Return to the original tab to recheck the session on the current deep link, or press Reload if the browser kept both tabs visible. A real sign-in and this return path on staging still need verification after the static mount.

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
