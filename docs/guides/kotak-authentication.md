# Kotak authentication and static IPv4

In Kotak Neo, configure the Trade API application and register TOTP. Confirm account eligibility for NSE cash delivery independently of a successful quote, portfolio or login request. For live writes, verify the account and instrument, appropriate delivery authority, current trade date and window, price band and tick. See the [supervised runbook](../architecture/live-execution.md).

Keep permanent values in a root `.env` excluded from Git. Key names are `NEO_CONSUMER_KEY`, `NEO_MOBILE_NUMBER`, `NEO_UCC`, and `NEO_MPIN`. The dashboard requires those values locally, and the terminal can prompt for missing fields. Use plain `KEY=value` lines. Enter the current authenticator code only in a masked local terminal or the local sign-in form. Keep codes, keys, MPIN, session tokens, IDs and private data out of shared logs, chat and screenshots. Reset any exposed application token through Kotak.

`live_market_data.py` uses the configured `NEO_CONSUMER_KEY` for read-only market-data calls during prospective live PAPER validation. It does not create an authenticated trading session, request a TOTP or call order endpoints; broker data permissions still apply. See [strategy validation](../testing/strategy-validation.md).

## IPv4 check

Kotak's order APIs require a whitelisted static IPv4 and a trading session created from the same address. Confirm with your network provider that the address is static. Check the current outbound address locally:

```powershell
curl.exe -4 --fail --silent --show-error https://api.ipify.org/
```

Compare it to **More â†’ Trade API â†’ Add IP** in Kotak and configure it locally in the reviewed policy. The managed app additionally asks Kotak for the address seen on the authenticated session. Successful market-data or portfolio reads do not by themselves confirm order permission.

During live verification, Windows used IPv6 for the SDK connection on a dual-stack network even though a separate IPv4 lookup matched the whitelist. Kotak returned success with IPv6 and the app rejected the mismatch. The managed transport now binds to IPv4 before authentication and for subsequent requests. If the IPv4 changes, fix the network or whitelist, discard the session and sign in again. Keep the broker restrictions in place. [Kotak static IP reference](https://www.kotakneo.com/platform/kotak-neo-trade-api/static-ip-details/)

For intraday access confirm account-specific NSE MIS permission, instrument eligibility and the current cutoff with Kotak. Record the reviews only after verification. See [supervised MIS](supervised-mis.md).
