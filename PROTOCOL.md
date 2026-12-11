# Protocol evidence and verification boundaries

Inspected 2026-12-11. This is an unofficial, changing web protocol.

First-party public asset base:
https://sf16-website-login.neutral.tiktokcdn-eu.com/obj/tiktok_web_login_static_eu/tiktok/webapp/main/react-v18/webapp-desktop/static/js/async/

Append the following filenames to that base. Assets are referenced, not redistributed:

- `41466.c15504c7.js`: web IM SDK endpoint mapping, request/send pipeline,
  `GetUploadConfig` command 2059, MultimediaPlugin upload/card construction,
  photo `decryptMedia` cipher handling and input-status command 411.
- `5202.85cbc98e.js`: generated protobuf schema. MessageBody content_pb field 20,
  repeated media_info_list field 24; MessageContent picture_card field 4,
  sticker_card field 7, audio_card field 14. Photo message type 1802,
  sticker type 1805, voice type 1813.
- `85075.98cd21a0.js`: message type/content selection.
- `60516.209e821e.js`: sticker rendering and legacy type 5 JSON URL extraction.
- `25486.8d13a717.js`: BytedUpload ImageX/VOD apply, transfer and commit.

## Text and photo

Text uses the authenticated private-chat send endpoint with a generated client
message ID and requires a matching server acknowledgement. Recipient lookup is
limited to participants of existing, authenticated one-to-one chats.

Photos use upload config 2059, ImageX apply, CRC32 transfer and commit with
`cipher_v2`. The returned encrypted image URI/key enters PictureCard and
send_media_list; PNG/JPEG dimensions are checked locally. No fabricated image
URL, plaintext-photo fallback or caption wire format is used. Text and photo
sending were validated on a development account; no account/session data is
shipped as a fixture.

Photo receive follows the public SDK's AES-256-GCM format: 12-byte IV, ciphertext,
16-byte tag. Download helpers restrict destination hosts and public IP addresses,
pin DNS resolution, verify TLS, disable redirects/proxy inheritance and do not
forward session cookies. The public SDK's photo CDN constant and scoped account
hash are used only on those hosts. Incoming real-media decoding has not yet been
validated against a newly received media attachment.

## Native voice (experimental)

The SDK selects audio STS from upload config type 3, but VOD host/space from
video config type 2. The path is ApplyUploadInner → multipart init/CRC32
transfer/finish → CommitUploadInner → AudioCard 1813 using committed Vid and
server duration/codec. Duration metadata is milliseconds on the message wire.
No waveform or encrypted-audio algorithm is guessed. The entire send path is
covered by offline mocked tests but not live account upload/playback evidence.

Receive materialization supports resolved, unencrypted MediaInfo type 3 URLs,
preserves duration in milliseconds, and returns a private local audio file.
Encrypted audio raises `Encrypted audio receive cipher is unverified` before
network access or file creation. The SDK's `decryptMedia` explicitly requires
a PictureCard or CommonCard image payload; its AES-GCM implementation does not
establish an audio cipher, container layout, key derivation or audio DRM flow.

## Stickers

Receive supports StickerCard → BaseImage, preserving signed URLs, plus legacy
type 5 JSON URL lists. Native global sticker search and arbitrary-ID sticker
sending remain unsupported because their full creation/search wire path has
not been established. Observed-catalog search is explicitly labeled local.

Unencrypted modern and legacy sticker images can be materialized through the
same bounded downloader; GIF/WebP bytes are preserved without flattening frames.
StickerCard.sticker field 1 is a BaseImage with image_id=1, url_list=2,
resolution=5 and decrypt_key=6. That shared schema proves where the key lives,
but not the cipher: the actual sticker renderer loads its signed URL directly,
while `decryptMedia` only reads PictureCard/CommonCard. Encrypted stickers
therefore raise `Encrypted sticker receive cipher is unverified` before I/O,
including when MediaInfo repeats the sticker ID. No photo cipher is guessed.

The missing send stages are an arbitrary sticker ID's resource/query mapping,
required scene/business metadata, a source-backed complete request construction,
and matching server acceptance/recipient rendering. Generic send protobuf support
and the 1805 enum do not establish these stages. `send_sticker` continues to
raise `STICKER_SEND_UNSUPPORTED` before I/O.

Bounded public-source recheck on 2026-12-11 fetched the following assets again;
their SHA-256 hashes matched the research copies. Character offsets refer to
these exact minified revisions:

| Asset | SHA-256 | Evidence |
| --- | --- | --- |
| `41466.c15504c7.js` | `8a4bb1fc6ed9e20cfc30c19dd9ce6e9deba3da7fb96366e0eaaa0889f9b04fc6` | `decryptMedia` at 219198 gates on PictureCard/CommonCard; no complete sticker send or audio decrypt path found in inspected chunks. |
| `5202.85cbc98e.js` | `2e0970976916e3d6fc557de46c3823f14f5e5121a0563cfe1a6730da5af7b913` | BaseImage at 624569; StickerCard at 670829, including req_base=200 and sticker_biz_type=11. |
| `60516.209e821e.js` | `7d99db2e4c11b0120a89a724d6ab3402e599e9317376c2cd8cd97daec1e25ed9` | Sticker renderer around 7534 reads BaseImage.url_list and resolution directly; legacy JSON URL list also supported. |

Independent MIT ReLttk revision `cc8d1419d2b35d8fc96c051eb9d0b769e9437a25`
corroborates received sticker fields in `client.py`; `plugins/stickerdl.py`
downloads an already-received sticker. Neither establishes native sticker send
or encrypted audio receive. Repository metadata rechecked 2026-12-11 reports
not archived, last push 2026-11-08. This bounded investigation found no adequate
existing implementation of those missing stages. Offline tests cover both
explicit cipher errors, duplicated sticker IDs, raw/named protobufs, unchanged
animation bytes, and absence of download/decryption calls on unsupported media.
No account state, private media or live sends were used for this recheck.

## Realtime

This standalone release does not include a live message watcher. A stale captured
Frontier handshake returned HTTP 400 during development. A wake notification
alone would also require authoritative inbox/history catch-up; no instant or
lossless receive guarantee is claimed here.

Independent implementation references:

- MIT ReLttk client:
  https://github.com/Linkmail16/ReLttk-TikTok-Client-Bot/tree/cc8d1419d2b35d8fc96c051eb9d0b769e9437a25
- Generic Volcengine upload semantics (Apache-2.0; no code vendored):
  https://github.com/volcengine/volc-sdk-python/tree/fab11017f59125222276b657c6efa5f0b1d93a61
  Its public upload operations do not themselves prove TikTok's Inner upload
  flow or native AudioCard delivery.
