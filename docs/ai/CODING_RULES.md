# Coding rules

- Follow existing Python and React/TypeScript conventions. Use names that identify the domain operation and preserve public API shapes. Keep request and UI orchestration at their boundaries.
- Catch errors at the layer that can classify or recover from them. Log redacted diagnostics without exposing credentials, identifiers or broker payloads.
- Preserve integer paise in PAPER and decimal-safe amount handling in supervised execution. Preserve existing rounding and charge calculations.
- Use aware timestamps. Convert to IST for market dates and operational cutoffs, and preserve UTC for persisted timestamps where the schema uses it.
- Use pathlib and preserve path resolution and migration compatibility. Keep SQLite writes atomic and use temporary databases for tests.
- Follow [trading safeguards](../../AGENTS.md) and keep model inputs and outputs outside order authorization.
