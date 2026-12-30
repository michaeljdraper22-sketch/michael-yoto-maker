# Lantern export and read-only card API

MYM can hand a prepared card to Lantern as a 7z archive in the layout already
consumed by Lantern's Yackorder importer. It is a local
export: nothing is uploaded to Yoto, no OAuth token is read, and nothing is
sent to a third party.

The format follows the public Yackorder archive builder and verifier in
[`yack-order/library/downloader`](https://github.com/yack-order/library/tree/main/downloader)
(`runner.py`, `restoration.py`, `archive_inspector.py`). The Discord sample was
not present in this workspace, so the implementation targets that canonical
layout rather than a legacy extractor variant.

## In the app

1. Prepare a card under **My Cards** until it is ready or published.
2. Open the card and choose the **Files** tab.
3. Find **Share with Lantern**, pick an archive category, then press
   **Download .7z** beside the card part you want.

A multi-card job has one export row per card. Each archive contains only that
card part, and its title matches MYM's publish title (`… — Card 2 of 3` for
multiple cards). The category is remembered on the job the next time an
archive is requested.

## Filename and card IDs

The download filename is:

```text
<category> - <safe title>[<cardId>] (<YYYY-MM-DD UTC>).7z
```

`<category>` is one of `stories` (default), `activities`, `sfx`, and `music`.
The date is the archive build date in UTC. Characters Windows does not allow in
filenames are stripped from the safe title; the original title remains in the
JSON.

- A card that was published on Yoto keeps its real five-character `cardId`
  (for example `8Ekr2`).
- A local/unpublished card gets a persistent `mym` + five random letters or
  digits (for example `mymAb3d9`). It is stored under `job.lantern.ids`, not in
  the card's `cardId`, so publishing can never mistake it for an existing Yoto
  card.
- The generated id is stable across downloads. A caller can choose an id for an
  unpublished card with `?cardId=abcde`; it must be 5–12 ASCII letters/digits
  and is persisted. Passing a different id for an already-published card is
  rejected.

## Archive layout

Extracting a single-card archive gives one root folder named after the card:

```text
The Lantern Test/
  audio_files/
    1 - Chapter One.mp3
    2 - Chapter Two.mp3
  images/
    cover.png
    icon-1.png
    icon-2.png
  playlist.json
  restoration-map.json
  manifest.json
  card.txt
  tracks.txt
```

Audio numbering is padded to the digit count of the track count (so 2 tracks
use `1`, `2`; 12 tracks use `01` … `12`). Icons use the same number.

### JSON and text records

- **`playlist.json`** is a flat Yoto-style card record: `cardId`, `title`,
  `createdAt`/`updatedAt`, `metadata` (`category`, `author`/`authors`,
  `description`, `languages`, `cover`, `media` duration/bytes) and `content`
  (`chapters` with ordered `key`, `title`, `duration`, `fileSize`, display
  icon and track objects). MP3 tracks are `format: "mp3"`, `type: "audio"`.
  `trackUrl` and other remote/signed URLs are deliberately omitted.
- **`manifest.json`** has `version: 1`, `cardId`, and a `files` map covering
  every other file in the archive with `bytes` and `sha256`.
- **`restoration-map.json`** has `schemaVersion: 1`, playlist `playlist.json`,
  verified audio positions (`chapterIndex`, `trackIndex`, `chapterKey`,
  `trackKey`, path/bytes/SHA-256) and verified cover/icon pointers with the
  same file facts. It maps chapter display icons and track display icons when
  both are present.
- **`card.txt` / `tracks.txt`** repeat the human-readable metadata fields
  (`Title::`, `Author::`, `CardID::`, `Category::`, `TrackNumber::`, etc.).
- **`audio_files/`** contains byte-identical copies of MYM's prepared MP3s.
  **`images/cover.png`** is converted from MYM's JPEG cover; a present 16×16
  icon is normalised to RGBA PNG. Missing artwork is omitted rather than
  replaced with a fabricated image.

## API

The local service at `http://127.0.0.1:8766` exposes a read-only API. Loopback
requests need no phone key; LAN clients use the app's existing phone-key
gate/cookie. All responses are JSON except the `.7z` download. No wildcard CORS
header is added: a desktop/backend Lantern process can call it directly, while a
Lantern browser UI on another origin should proxy through its own local server.

### `GET /api/lantern`

Capabilities, format version, categories, id rule, and endpoint paths.

### `GET /api/lantern/cards`

Lists every prepared card that has tracks. Stable ids are assigned on first
listing. Each row looks like:

```json
{
  "jobId": "the-lantern-test",
  "cardIndex": 1,
  "cardId": "mymAb3d9",
  "title": "The Lantern Test",
  "author": "Ada Example",
  "category": "stories",
  "trackCount": 2,
  "duration": 135,
  "bytes": 123456,
  "published": false,
  "localId": true,
  "archiveUrl": "/api/lantern/cards/the-lantern-test/1/archive.7z"
}
```

### `GET /api/lantern/cards/{jobId}/{cardIndex}`

The same summary for one card. `cardIndex` starts at 1.

### `GET /api/lantern/cards/{jobId}/{cardIndex}/archive.7z`

Builds the archive on demand and streams it as
`Content-Disposition: attachment` with the canonical filename (UTF-8 encoded).
Optional query parameters:

| Parameter | Meaning |
|---|---|
| `category=stories\|activities\|sfx\|music` | Select and remember the job's archive category. |
| `cardId=abcde` | Choose/remember an id for an unpublished card. Ignored only when it equals the published id; a different id for a published card returns 400. |

Example:

```powershell
Invoke-RestMethod http://127.0.0.1:8766/api/lantern/cards |
  Select-Object -ExpandProperty cards

curl.exe -OJ "http://127.0.0.1:8766/api/lantern/cards/the-lantern-test/1/archive.7z?category=stories"
```

`HEAD` works on the archive route and returns its size without a body. `POST`
and other write methods return `405`.

Error responses use `{"error": "..."}`:

- `400` — unknown category, invalid `cardId`, or an id override for a published
  card.
- `404` — unknown job/card, or a non-matching route.
- `409` — prepared media is missing or invalid; resume/finish the card first.
- `422` — a cover/icon cannot be decoded, or the job has no tracks to package.

## Letting Lantern reach it from another PC

The API above listens on the MYM PC. Sending archives through chat/cloud storage
is still the simplest hand-off. For Lantern to pull live from MYM over the
internet, run a small token-protected **Lantern bridge** and put a temporary
Cloudflare Tunnel in front of the bridge.

> **Do not point a tunnel at MYM's normal port (8766).** Tunnel agents connect
> from localhost, which would bypass MYM's LAN phone gate and expose the full
> app. The bridge below exposes only the read-only Lantern routes.

### 1. Install `cloudflared` (once)

On Windows:

```powershell
winget install --id Cloudflare.cloudflared -e
```

On macOS/Linux, install `cloudflared` from Cloudflare's package instructions.
No Cloudflare account, domain, or backend service is needed for the quick
tunnel used here.

### 2. Start MYM as usual

In one terminal, from the repository root:

```powershell
python server.py
```

### 3. Start the bridge

In a second terminal, from the repository root, let the bridge start a
temporary public Cloudflare tunnel for you:

```powershell
python lantern_bridge.py --tunnel
```

On Windows you can double-click **`start_lantern_bridge.bat`** instead; it runs
that same command. It needs `cloudflared` from step 1 on PATH.

The bridge prints the local API address (`http://127.0.0.1:8799/api/lantern`),
a private token, and then a temporary public address such as
`https://random-words-1234.trycloudflare.com`. Send JAS that base URL and the
bridge token separately (for example, URL in one message and token in another).

With no environment override, the token is saved for reuse in
`%USERPROFILE%\.yoto-maker\lantern-bridge.json` (or the equivalent
`~/.yoto-maker/lantern-bridge.json`). Use `--new-token` to rotate it.

The bridge only allows `GET`, `HEAD`, and `OPTIONS` under `/api/lantern*`, plus
an unauthenticated `/healthz`. Every Lantern request must send:

```http
Authorization: Bearer <the printed token>
```

It forwards to `http://127.0.0.1:8766` by default and refuses everything else
(`/api/config`, jobs, Yoto credentials, uploads, the UI) with `404`.

If you prefer to run the tunnel yourself, omit `--tunnel` above and in a third
terminal run:

```powershell
cloudflared tunnel --url http://127.0.0.1:8799
```

### 4. What JAS needs

He can call the API directly from his app or browser frontend — no backend or
proxy is needed on his side:

```js
const base = "https://random-words-1234.trycloudflare.com";
const token = "<the bridge token>";
const res = await fetch(base + "/api/lantern/cards", {
  headers: { Authorization: "Bearer " + token },
});
const { cards } = await res.json();
```

The bridge handles browser CORS preflight, including downloads fetched with an
`Authorization` header. It forwards `Content-Disposition`, so the canonical
`.7z` filename is still supplied by MYM.

### Limits of the quick tunnel

- All three processes (MYM, bridge, `cloudflared`) must stay running, the PC
  must stay awake, and the quick-tunnel URL changes when `cloudflared`
  restarts.
- For a persistent address, use a **named Cloudflare Tunnel** with your own
  domain pointing at `http://127.0.0.1:8799`, or host a separate relay. Keep the
  bridge token requirement in either case.
- Anyone with the URL and token can list and download your prepared cards
  while the bridge is running. Treat the token like a password, share only the
  two Lantern endpoints, and rotate it with `python lantern_bridge.py --new-token`.
- Stop the bridge/tunnel when you are finished sharing.

## Deliberate boundaries

- The core API is read-only and local. It does not accept imports, modify cards,
  publish to Yoto, start jobs, or expose settings/tokens.
- Each request builds and verifies a fresh archive, then removes its temporary
  staging directory after sending. No archive is stored permanently.
- Only already-prepared MP3 cards are exportable. Raw chapter downloads or a
  job that is still preparing are not exported as a half-archive.
- The archive uses `mym` local ids for new cards, so Lantern should treat them
  as local ids (its existing `lnt…` convention is analogous).

## Verification

`python tests/test_lantern_export.py` covers archive naming, multi-card
handling, category validation, missing-media errors, icon positional mapping,
manifest/restoration-map checksums, id stability and HTTP download/error paths.
The Yackorder checksum/manifest rules are rechecked from the extracted archive
in each relevant test. `python tests/test_lantern_bridge.py` covers bearer-token
enforcement, CORS preflight, refusal of non-Lantern routes, upstream-down
errors, and an archive downloaded end-to-end through the bridge.
