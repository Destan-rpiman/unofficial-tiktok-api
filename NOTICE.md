# Source and attribution

This project is an independent extraction of the direct-message HTTP/media
implementation developed from public TikTok web assets and the MIT-licensed
ReLttk client. It is not affiliated with TikTok.

Upstream reference:
https://github.com/Linkmail16/ReLttk-TikTok-Client-Bot/tree/cc8d1419d2b35d8fc96c051eb9d0b769e9437a25

The upstream MIT license and copyright notice for Linkmail are retained in
LICENSE. The original bot application, plugins, configuration, browser sessions,
message database and credentials are not distributed here. Existing web protocol
facts were used to implement bounded text/photo/voice helpers and offline tests.

Public TikTok JavaScript is cited as protocol evidence in PROTOCOL.md; its bundles
are not copied into this repository. The public photo CDN `mint-token` constant
and protocol signing constants in source are first-party web-client constants,
not a user's session cookie or upload credential. Upload credentials are obtained
at runtime and are not bundled.
