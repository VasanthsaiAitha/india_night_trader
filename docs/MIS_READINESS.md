# December 10 NSE pilot readiness

December 9 pre-open assessment. **FAIL — live entry blocked.** The current dashboard serves broker reads. Reload the updated backend before any supervised session. These results distinguish historical production observations from offline tests. No order was submitted during this assessment.

| Requirement | Result | Evidence |
|---|---|---|
| Windows launcher and application | PASS | Previously launched with start-dashboard.cmd. Reused running instance. Frontend and backend returned HTTP 200. |
| Dashboard authentication and reuse | PASS | Previous production login supported 3,882 successful API requests. |
| Current authentication | PASS | Fresh dashboard login and repeated inventory reads succeeded. |
| Automatic sync | PASS | Live refreshes about 21 seconds apart. Timed mock polls at 20.1 and 40.1 seconds. |
| YESBANK matched trade inventory | PASS | One purchase and one sale offset. The delivery sale explains the negative daily row. |
| Final broker clearance | PASS | December 10 IST refresh showed zero YESBANK holdings and zero CNC position. |
| Actual CNC charges | UNVERIFIED | Contract notes and ledger outstanding. |
| Current cash | UNVERIFIED | Two Limits refreshes failed response validation. Displayed cash and net are stale. |
| Funding gate | FAIL | Require a valid current Limits response and full cash coverage. |
| Account MIS eligibility | UNVERIFIED | Obtain broker confirmation for the account and segment. |
| Instrument MIS eligibility | UNVERIFIED | Check current permissible list, restrictions, tick, band and margin. |
| Applicable square-off deadline | UNVERIFIED | Conflicting Kotak guidance. Use 15:05 IST as the outer limit, earlier if required. |
| Reviewed policy for December 10 | FAIL | Existing policy covers December 9. Review the new day and eligibility before arming. |
| Full-notional cash, budget, one share, covered exit | PASS | Mock tests exercise insufficient funds, budget and missing long position. |
| Separate confirmation, expiry and duplicate prevention | PASS | Mock API and browser tests include replay and timeout protection. |
| Emergency stop and recovery | PASS | Offline tests cover halt, cancellation, session expiry and reconciliation. Direct broker recovery remains operator-managed. |
| Cutoff monitoring | PASS | Mock-tested entry stop 14:30, exit warning 14:45, urgent escalation 15:00, placement and modification block 15:05 IST. |
| Fresh quote, margin, costs and buy preview | UNVERIFIED | Require open market and all gates above. |
| Actual MIS buy and sell fills | UNVERIFIED | Require separate exact dashboard approvals and matching trade-book records. |
| Final zero MIS exposure | UNVERIFIED | Verify zero open orders and positions after both fills. |
| Actual MIS charges and net P&L | UNVERIFIED | Match notes and ledger through Statement reconciliation. |

80 Python and 11 Edge tests passed. Keep PAPER default and LIVE_AUTO disabled. The scheduled opening check grants no trading authority. Stay present for both approvals and exit monitoring. See the [runbook](guides/supervised-mis.md).

## December 10 IST Limits retry — FAIL

The authenticated dashboard returned local HTTP 409 before monetary parsing. The SDK result must be a dictionary with stat OK (case insensitive) and stCode 200. Upstream HTTP status and the failed predicate remain unknown. Block MIS until fresh verification succeeds. Historical deposits are never carried forward by verified_cash, which has no ledger date check and depends on fresh broker fields. Never use cached balances or infer settlement fees from Net. Match the contract note and ledger separately.

For one diagnostic backend run set NIGHT_LIMITS_TRACE=1 before startup and refresh funds. Inspect ignored output/live-test/limits_debug.json locally, checking its timestamp. It retains JSON structure, selected numeric fields and status codes, masking other values. Non-JSON bodies are withheld. Disable tracing after diagnosis. Never commit the capture.

### Authenticated retry, December 10 at 02:47 IST

**FAIL.** Kotak Limits returned HTTP 424 and stCode 300015. Both transport and SDK returned only stat, stCode and errMsg. The diagnostic masked both text values. The dashboard mapped the failure to HTTP 409. The required stCode 200 check failed before parsing balances. No parser correction is justified. The broker's underlying dependency failure remains unresolved.

All six funding fields were absent. No current cash amount can be verified. The calculation uses the supplied snapshot without carrying deposits forward or checking its business date. Require a successful current-day refresh after rollover. Settlement and charges require independent ledger evidence. Retry before MIS and escalate persistent 424 responses to Kotak with timestamp and code.

### Broker recovery and PAPER screening

Restart the backend to load these changes. MIS remains blocked pending fresh account checks and eligibility. Session health describes the last SDK request per method, not trade authorization. Selected transient reads retry twice after one and two seconds. Reads are spaced by 200 ms per session. Rate limits defer the affected read until Retry-After or a default minute. Never replay uncertain writes. Check orders and trades in Kotak before recovery.

The monitor revisits funds about once a minute after successful book sync. Failed, disconnected, previous India day or two-minute-old balances are unavailable. Buys still require fresh funds and margin. For open exposure monitor exits separately and use Kotak directly if the dashboard cannot recover. PAPER can continue with valid independent quotes.

Run python paper_screen.py SNAPSHOT.json on a ready adapter file for a PAPER shortlist. Defaults require a two-sided quote within 30 seconds, spread up to 50 bps and one share below INR 25 within INR 200 before fees. No orders. Exchange-wide discovery and dashboard integration remain planned.

Recovery revision: 87 Python tests passed and the dashboard production build passed. Browser tests were not rerun. Live recovery and broker quota compliance remain unverified.

### December 10 IST · Automatic PAPER selection

[Discovery workflow and limitations](architecture/discovery.md) supersede the earlier snapshot-only milestone. The setup dashboard now scans rotating NSE batches and saves a fixed PAPER shortlist. Continuous background reselection remains planned. Live read-only check found 2,435 filtered instruments among 10,142 rows. All ten sampled quotes failed freshness outside market hours. No trade. Market-hours selection remains unverified. 91 Python tests and 12 Edge tests passed, and the dashboard built successfully. MIS remains independently gated.

### December 10 IST opening integration check

All 12 Edge regressions passed. Dashboard restart, authenticated session reuse, automatic reconciliation and Limits recovery observed. Verified cash did not support entry. MIS skipped, eligibility unverified, no recorded MIS exposure. Broker writes disabled. Automatic PAPER selection retained two of 30 sampled instruments. The external watcher started with INR 200 simulated capital. Completion, fills and final costs await the closing report. Next verify funding and eligibility independently before supervised MIS.
