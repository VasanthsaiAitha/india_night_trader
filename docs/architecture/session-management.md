# Kotak session management

The centralized backend owns one authenticated Kotak client for dashboard broker reads and the external paper quote worker. Dashboard sign-in reads permanent credential fields from the local `.env` and receives one current TOTP via a same-origin loopback POST. The token, session ID, base URL and TOTP are excluded from responses, logs and persisted session health. The SDK session credentials remain in process memory.

`KotakSession` serializes access and takes an exclusive SQLite lock in a separate local file for the journal. A standalone terminal command authenticates separately. The supervised terminal's `session` command reuses its client across commands. Disconnect the dashboard connection before opening a terminal broker session for a supervised write.

## Health and recovery

- The managed HTTP transport binds to IPv4, disables request retries and disables redirects. Check Kotak's observed address against the local policy on connection and during live mutation preflight. The dashboard paper quote worker also checks the address.
- Health includes state, last successful request, optional expiry from the broker token, and reconciliation warnings. Status reflects the last observed response. An available expiry claim is a local stop signal.
- If a broker response rejects the session, discard the client and mark reconciliation required. New placement and modification stay paused until a fresh login and successful sync. Cancellation remains subject to the terminal's existing safeguards. In-flight or unclear orders must be reconciled.
- The backend survives tab closure. A process restart releases the session lock and discards credentials. Paper settings and execution evidence persist, but workers and broker sign-in must be restarted explicitly.
- Live verification covered one dashboard login followed by two broker refreshes. Expiry, recovery and concurrent authentication behavior are mock-tested.

See [Kotak authentication](../guides/kotak-authentication.md) and [broker session guidance](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/troubleshooting.md).
