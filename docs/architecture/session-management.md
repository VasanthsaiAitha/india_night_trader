# Kotak session management

The centralized backend owns one authenticated Kotak client for dashboard reads, supervised actions and the external paper quote worker. Dashboard sign-in reads permanent credential fields from the local `.env` and receives one current TOTP via a same-origin loopback POST. The token, session ID, base URL and TOTP are excluded from responses, logs and persisted session health. The SDK session credentials remain in process memory.

`KotakSession` serializes access and takes an exclusive SQLite lock in a separate local file for the journal. A standalone terminal command authenticates separately. The supervised terminal's `session` command reuses its client across commands. Disconnect the dashboard connection before opening a terminal broker session for a supervised write.

## Health and recovery

- The managed HTTP transport binds to IPv4, disables request retries and disables redirects. Check Kotak's observed address against the local policy on connection and during live mutation preflight. The dashboard paper quote worker also checks the address.
- Health includes state, last successful request, optional expiry from the broker token, and reconciliation warnings. Status reflects the last observed response. An available expiry claim is a local stop signal.
- If a broker response rejects the session, discard the client and mark reconciliation required. New placement and modification stay paused until a fresh login and successful sync. Cancellation remains subject to the same broker and journal safeguards. In-flight or unclear orders must be reconciled.
- The backend survives tab closure. A process restart releases the session lock and discards credentials. Paper settings and execution evidence persist, but workers and broker sign-in must be restarted explicitly.
- Live verification covered one dashboard login followed by two broker refreshes. The December 9 dashboard session reused one login for automatic reads through expiry. Recovery and concurrent authentication are mock-tested.

See [Kotak authentication](../guides/kotak-authentication.md) and [broker session guidance](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/troubleshooting.md).

The dashboard serializes previews, confirmations, refreshes and session changes. A new preview replaces the previous one. Disconnect, sign-in, changed policy or budget, expiry, a wrong answer or a consumed review requires a fresh preview. Background synchronization continues while the backend owns the session.

### December 10 PAPER interruption

Kotak client-IP lookup intermittently returned the upstream dependency classification. Session reuse does not pin an outbound connection. Login, polling and real execution IP checks remain unchanged. Historical HTTP attempts were unavailable. The running dashboard omitted receipt times needed after disconnect. A publisher fix and redacted failure/recovery attempt logging in ignored output/broker-health.jsonl require a backend restart and fresh login. Six targeted tests passed. Verify actual engine recovery after activation. Report accepted coverage separately from fills. Zero accepted data means performance is unavailable. Do not infer missed trades or replay stale quotes.
