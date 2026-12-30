# TOYO Maker — replaceable publish provider contract

**Status:** client boundary and local mock implemented and tested. No live Yoto
adapter, OAuth service or TOYO backend is implemented or claimed.

The browser UI talks only to a small asynchronous provider object. The shipped
`MockYotoProvider` implements it with invented accounts and local state. TOYO
can supply an adapter at the network boundary without changing the review,
confirmation, retry or recovery logic in `PublishController`.

## Interface used by the UI

| Method | Input | Success result | Notes |
|---|---|---|---|
| `getSession()` | — | `{provider, mode, simulated, connected, accounts:[{id,label,description}], notice}` | Read-only connected status. Static bundle never receives long-lived tokens. |
| `preparePublish(review, idempotencyKey)` | Immutable reviewed record + stable key | `{publishId, idempotencyKey, accountId, reviewDigest, status, uploads:[{trackId,status}], playlistId?}` | Idempotent on the key. `status` is `prepared` or `created`; upload status is `pending`, `complete` or `expired`. A key reused for a different account/review must return a conflict. |
| `uploadTrack(idempotencyKey, trackId, {onProgress})` | Key, reviewed track id, progress callback | `{trackId,status:'complete',uploadId}` | Completed tracks are never sent again. Expired capability yields `ProviderError('capability_expired', retryable)`. |
| `refreshUpload(idempotencyKey, trackId)` | Key, track id | Renewed upload descriptor/status | Only the missing track is refreshed. |
| `commitPublish(idempotencyKey)` | Key only | `{status:'created',playlistId,...}` | Must be idempotent: repeating it returns the same playlist. If response is lost after creation, throw a retryable `ProviderError` with `unknown:true` (`response_lost`). |
| `reconcile(idempotencyKey)` | Key only | `{status:'created',playlistId}` or `{status:'not_found',...}` | Looks up whether the already-attempted key created a playlist. Never creates a second one. |

Errors are `ProviderError(code, message, {retryable, unknown, trackId})`.
Plain-language `message` is shown with a concrete recovery action.

## Reviewed record (what confirmation binds)

`normaliseReview` and `reviewDigest` in
`web/maker/js/providers/contract.js` canonicalise and SHA-256 this data:

```json
{
  "draftId": "audio-…",
  "draftRevision": "verified output hashes…",
  "accountId": "invented-lantern",
  "title": "The Lantern Club",
  "author": "Original Synthetic Fixtures",
  "artwork": {
    "coverName": "the-lantern-club-cover-720x1141.jpg",
    "coverSha256": "…",
    "label": "720×1141 JPG · …",
    "iconsDigest": "SHA-256 of the selected browser-made icon set, or empty",
    "iconsCount": 24
  },
  "tracks": [
    {"id":"track-001","number":1,"title":"…","duration":600,"size":9601214,"sha256":"…"}
  ],
  "cards": [{"index":1,"trackIds":["track-001"]}]
}
```

The member must select a destination account and tick confirmation for this
digest. Changing title, artwork reference/hash, the exported chapter-icon
set digest/count, any track hash/order or card
grouping invalidates confirmation. Changing the destination account also
revokes confirmation and clears any pending upload session for the old
account; a new attempt gets a new key. Completed media never crosses accounts.

The digest is a binding/fingerprint mechanism, not a digital signature or an
authentication substitute. Production authorization is still TOYO’s server
session + least-privilege short-lived capability.

## Client state machine in `PublishController`

```text
no attempt
  → preparing      preparePublish(key, review)
  → uploading      per track in reviewed order; skip complete; refresh expired
  → committing     all tracks complete; commitPublish(key)
  → created        success (playlistId) OR
  → unknown        response lost; reconcile with SAME key
                       ├─ created → success
                       └─ unavailable / not confirmed yet → recoverable; retry reconciles again
```

- `idempotencyKey` is generated once for a reviewed account/draft attempt and
  stays through failures/reloads. It is not regenerated on Retry.
- Concurrent Publish calls while a flight is active share that one in-flight
  promise; the button is also disabled while busy.
- After success, confirmation clears. Reconfirming the identical review and
  calling publish again with the still-present attempt returns the same mock
  playlist; no second record is created. A deliberate “fresh attempt” mints a
  new key.
- State and the idempotency key persist in browser storage so a reload can
  continue reconciliation. The local mock gets upload completion from its own
  stored state.
- Retry after a recoverable upload error does not call `preparePublish` again
  and does not reupload tracks marked complete.
- An unrecognised server result must be treated as unknown, not as safe to
  create afresh.

## Local mock scenarios

The UI exposes these switches under the purple **SIMULATED PROVIDER** notice:

| Scenario | Mock behaviour | Verified client recovery |
|---|---|---|
| Everything works | All three sample tracks upload; one playlist created | Success with idempotency key/playlist id |
| Upload capability expires | First capability expires once | Refresh track 1, then upload all needed tracks; same key |
| Second track fails | Track 1 complete; track 2 fails once | Retry sends only tracks 2/3; one playlist |
| Connection drops mid-upload | Recoverable error on track 2 | Reload controller state, retry; completed track reused |
| Response lost after playlist creation | Record becomes created, then `response_lost` thrown once | Reconcile by key returns that playlist; commit count stays one |
| Provider temporarily unavailable | Every provider call throws retryable error | No key change; retry succeeds when scenario returns to normal |

Additional tests cover unknown outcome when reconciliation itself is first
unavailable: the attempt stays `unknown`, and the next retry reconciles again
without committing a second time. Account switching and changed review content
are covered as described above.

## Recommended TOYO-owned live network boundary

The live transport is not supplied, but the mock’s method names map cleanly to
a TOYO Worker boundary. TOYO should own the routes, authentication/session
checks, rate limits, D1/R2 persistence, OAuth and secrets.

| Suggested same-origin route | Maps to | Important server checks |
|---|---|---|
| `GET /api/toyo-maker/session` | `getSession` | Authenticate member; return connected status/account labels only. No refresh/long-lived token to browser. |
| `POST /api/toyo-maker/publishes` | `preparePublish` | Validate session, reviewed account ownership, body bounds and idempotency key. Persist `(member,key) → review digest/publish record`. Return conflict if key reused with different digest/account. |
| `POST /api/toyo-maker/publishes/{key}/uploads/{trackId}` | `uploadTrack` | Reauthorize short-lived capability bound to member/key/account/track/hash; accept only expected content length/hash; update per-track state. Whether bytes come direct from browser or through a TOYO relay is TOYO’s approved design. |
| `POST /api/toyo-maker/publishes/{key}/uploads/{trackId}/refresh` | `refreshUpload` | Renew only expired capability for that same member/key/track. |
| `POST /api/toyo-maker/publishes/{key}/commit` | `commitPublish` | Confirm every upload is complete; create Yoto playlist/card using idempotency/deduplication; record provider id before responding. Lost response must leave the record findable. |
| `GET /api/toyo-maker/publishes/{key}` | `reconcile` | Look up existing record by member + key. Return created/its provider id or not-found. Never create. |

The browser fetch adapter can translate these routes into the interface above;
it is intentionally not shipped as a pretend-working live client before TOYO
defines the actual auth/routes and runs upload tests.

### Security and browser limits TOYO must resolve

1. **No long-lived Yoto tokens in JavaScript, static assets, source maps,
   browser storage, logs or GitHub Actions.** Use an HttpOnly same-origin
   session and/or short-lived, audience-scoped capability for upload. Keep
   refresh tokens server-side in TOYO’s protected store.
2. **CSRF/origin and capability scope:** same-origin/cookie protections,
   explicit allowed origins/mount, per-member/key/account/track binding,
   expiry, replay rules, content-type/length limits, quotas and audit.
3. **Direct browser upload is unproven.** Early in TOYO’s live phase it should
   test direct upload against the real destination with its own test account.
   If refused, TOYO decides whether to provide a streaming relay under its own
   budget. The mock does not prove Yoto’s CORS, auth or upload acceptance.
4. **Public Actions stay out of the path:** they may build/test/package this
   client, never carry these uploads, recordings or member credentials.
5. **Artwork binding:** compare the saved cover proof hash/label with the
   reviewed record. Live server should reject stale draft/artwork revision
   after reconfirm; current mock stores the snapshot and digest.
6. **Yoto API changes:** verify current endpoints, scopes, size/format limits
   and idempotency/reconciliation capabilities against TOYO’s test account;
   none are asserted as live here.

## Evidence map

- Implementation: `web/maker/js/providers/contract.js`, `mock-yoto.js`,
  `publish-controller.js`, `publish-ui.js`.
- Offline tests: `tests/test_toyo_publish.mjs` (14 state-machine/provider
  tests), `tests/test_toyo_library.mjs` (6 read-only library tests).
- Browser smoke: `tests/test_toyo_browser_smoke.py` exercises confirmation,
  lost-response reconciliation and recoverable second-track retry through the
  actual UI. It uses invented data and static loopback only.
- What is not proven: any TOYO/Yoto OAuth, API call, live playlist, live
  capacity/rate/retry behaviour or real account security. Those require TOYO’s
  owned implementation and credentials.
