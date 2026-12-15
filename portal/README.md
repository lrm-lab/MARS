# MARS Web

This is the static workspace UI. Build with Node 24 and Bun 1.4.5 from this directory.

```sh
bun install --frozen-lockfile --ignore-scripts
npm run build
# Set LEDGER_PLAYWRIGHT to a local Playwright installation with Chromium, as in CI.
npm test
```

Chromium tests serve the built assets, the existing hosted page and simulated API responses on a single intercepted origin. They cover 390 and 1440 px, keyboard and touch, both themes, old invitations, account changes, late replies and deep links. Set MARS_SHOTS to an existing directory to save screenshots.

## Personal Web entry

After the build, start the existing local ledger server and open /app/local.html?space=default#/overview. The local-only dist-local directory is served through the same browser checks as /. The hosted dist directory contains no local build. The classic page continues to work even if neither build exists.

The local entry reuses the working overview, topics, conversations, library, Q&A, context, import and backup renderers in web/app.js. It maintains the original Chinese labels. Return to the classic page with the same Space and selection using the sidebar. Optional LocalMemories.tsx and LocalGraph.tsx default exports receive LocalProps from local-api.ts. When absent the original memory and graph renderers remain available. Use request for Space-bound queries and api for writes. Supply the active space for writes requiring a space. A route change invalidates the former panel's responses.

From the repository root run MARS_LOCAL_WEB=1 node tests/web_smoke.mjs and MARS_LOCAL_WEB=1 node tests/deep_web.mjs after the build with the same Playwright configuration as above. The tests use temporary data and a simulated model. Do not point this local entry at a hosted API.

Open `/app/local.html?space=default#/graph` for the local knowledge graph. Select a node with the keyboard or list, follow the evidence, and close the dialog to retain the filter and map position. The date uses local end of day. Event time includes later judgments. Recorded time excludes subsequently edited records. Historical filters hide decision controls on that timeline. Topic synthesis, groups, evolution, review and drafts reuse the original forms. The hosted portal has no native graph access.

Run `node graph.test.mjs` in this directory after building. It compares both entries on one temporary ledger and exercises project separation, late entries, repeated confirmations, conflict preview and undo, paging, evidence navigation and loss of access.

Open `/app/local.html?space=default#/memories` for long-term memory. Use the original form to create and edit, and compare a previous version against the current one. Adopting a version opens the editor and requires Save. It copies title, body, kind and tags, retaining the current source, event time and pin. Previous versions from another space are omitted. This entry supports confirmed deletion, not archiving. Local edit, pin and delete compare the original space and modification timestamp inside the write transaction. Existing clients can omit the two preconditions.

Run `node records.test.mjs` after building to exercise both pages with one data directory, including concurrent edits, stale deletion, source links and switching records. Use the sidebar to return to the classic entry.

## Integration

Mount the contents of dist at /app/ on the existing MARS origin when releasing this frontend. Do not redirect the entire site to the SPA. The current service image does not include this build. Keep /, /coforge/ routes and the public App manifest on the existing service. The sign-in link opens in a new tab. The callback still returns to / and the classic invitation prefill remains there. Return to the original tab to recheck the session on the current deep link, or press Reload if the browser kept both tabs visible. A real sign-in and this return path on staging still need verification after the static mount.

Use /app/#/w/:workspace/:space/memory, /access or /clients as the last segment. A hash refresh requests /app/ from the server. Identity comes from /coforge/session. Deep links select only spaces in the current user's list. The workspace and member headers are preconditions checked by the service. They cannot confer access.

Memory.tsx receives PanelProps from api.ts. Management.tsx also receives page. Use request for same-origin /coforge/ calls and include workspace, subject and space in query keys. Panel changes abort outstanding requests. A hidden tab unmounts its panel, including any unsaved input, and checks the session again on return. The initial memory list and classic management links keep the shell usable while the full panels are developed.
