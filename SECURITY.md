# Security and private data

This unofficial client reads a cookie export that grants access to your TikTok
account. Use only your own account and permitted conversations.

- Export only TikTok cookies with Firefox Cookie-Editor. Never commit an export,
  `.env`, HAR capture, browser profile, private media, chat history or receipt.
- The terminal waits for the selected local JSON and requires an explicit
  Connect action before contacting TikTok. It does not read your Firefox
  profile, clipboard, passwords or other browser tabs.
- Runtime exceptions are replaced with fixed terminal messages; cookie values,
  signed media URLs, account IDs and raw server bodies are not rendered by the
  terminal's operation handlers. Incoming message text is shown as plain text,
  with terminal control characters removed. Private text is still private:
  do not publish real screenshots or enable developer logs with a real session.
- Send operations require confirmation and are never automatically retried.
  An uncertain result locks further sends until you check the conversation in
  Firefox and explicitly reconnect. Keep `.state/` to preserve CLI replay guards.
- POSIX file modes are not Windows access-control lists. On Windows use an
  NTFS directory accessible only to your user. On POSIX new runtime artifacts
  use private modes. Local reads reject symlinks/reparse points and bound size.
  This is not a sandbox against a malicious process with your user privileges.
- Locking clears the terminal view and drops the client reference. It does not
  revoke cookies, delete your export or guarantee cryptographic memory erasure.
  Remove your export and log out of TikTok when finished on an untrusted device.
- `.gitignore` is defense in depth, not a secret scanner. Stage explicit source
  paths, review the staged tree and scan before publishing. Only the documented
  dummy values in tests and `cookies.example.json` should be shared.

If a session is exposed, revoke it in TikTok immediately. Do not post a real
export in a public issue. Report security issues without credentials or private
messages; if no private reporting channel is available, open a minimal issue
requesting one without including exploit details or private data.
