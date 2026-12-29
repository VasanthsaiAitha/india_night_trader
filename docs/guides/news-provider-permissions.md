# News provider permission matrix

The code-owned matrix is mirrored into the news SQLite database. All rows have `live_collection_allowed=False`. This records the project review dated December 29, 2026.

| Provider | Scheduled collection and archival status | To enable |
| --- | --- | --- |
| Economic Times Markets | Unverified | Written authorization for recurring retrieval and excerpt retention from Times Internet |
| Mint Markets | Unverified | Written authorization for automated access, local storage and caching |
| CNBC-TV18 Markets | Unverified | Written authorization from Network18 for collection and storage |
| RBI Press Releases | Unverified | Confirm that bounded, transformed excerpts may be archived under the RSS and reproduction terms |
| SEBI | Permission required. No registered feed | Obtain written authorization before integration |
| PIB | Feed and scheduled archival unverified | Confirm an English feed and reuse terms |
| Company investor relations | Per-issuer authorization required | Obtain permission before any automated collection |
| Free news APIs | No registered provider | Verify API, storage and archival terms before integration |

The dashboard shows the review evidence and next action. Prior successful manual feed checks establish connectivity only. See [code-owned records](../../backend/news/permissions.py).
