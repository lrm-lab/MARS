# MARS Web

The signed-in owner of a writable user space can create private notes. An ambiguous save retries the identical request ID. Group publication stays a separate preview and confirmation. The hosted API has no browser endpoints for editing, deleting or restoring private versions, or reading the full body of a specific publication. The portal never substitutes a local record or mutable group detail.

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
