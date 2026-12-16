# Rift Ledger Companion

A personal, local Windows dashboard for multiple League of Legends accounts. No pip packages, admin privileges, drivers, game-memory access or login automation. Python 3.10+ is required. Run the read-only LCU integration on PBE first and register/update your product with Riot's developer portal before using it on main accounts. No guarantee of Vanguard compatibility or continuing LCU support.

## Quick start

1. Clone this repository, enter `rift_ledger_companion`, and double-click **Start-Rift-Ledger.bat**. It opens the localhost dashboard; leave the console running.
2. In your private Rift Ledger site, click **Export for desktop** and confirm the export. This file has your entire roster, cached data, notes, API key and saved login details. Import it via **Import website setup** in the companion, then delete the JSON from Downloads. Do not commit it or share it.
3. Live ranks and match stats refresh in the background with the configured Riot API key. Change it in API settings only if rejected or expired. The last successful data remains in SQLite. A development API key expires after 24 hours.
4. Open League normally and log in to the account you want to capture. Click **Sync logged-in collection**. It checks the active Riot ID/PUUID against your roster and stores the owned skins and confirmed owned chromas; it never logs you in or switches accounts. The companion also tries once to import a newly seen account's collection when the client is idle.
5. In the roster, inspect Irelia skins, or click **View all** to filter the full collection by champion/skin/chroma. Repeat step 4 once for each account and later only when its collection changes. If a lockfile cannot be located, enter the full League installation lockfile path under Collection settings.

For a standalone setup without the site export, add accounts manually, then save a key in API settings and add individual login credentials via Login → Edit login.

## What is tracked

- Account comparison, SEA-first filters, search (including skin names and notes), sorting, Solo/Duo and Flex rank, games/wins/losses/WR, recent form, recent KDA/CS, champion breakdown, 20-game detail, rank history and per-match observed LP.
- Current-account client polling every ~20 seconds while the process runs; public API polling of all supported accounts in background with rate-limit spacing. Actual interval depends on roster, API availability and response time. PBE is local-only.
- LP is **observed**, not Riot's hidden MMR or guaranteed next-game gains: when two consecutive snapshots and a newly identified single completed ranked game agree, save their LP difference. Multi-game gaps, resets, provisional or ambiguous changes are not guessed. Older match LP is not backfilled. Dodges, decay and external adjustments may affect observed deltas. Manual LP logging is available.
- Owned skins are accepted only with explicit ownership, not mere availability, rentals or base skins. Chroma endpoints are optional/unsupported; unknown ownership is flagged. Partial collection responses preserve earlier known entries. Skin art uses Riot Data Dragon; some new or variant artwork may be unavailable.
- All four themes and account notes, one-click copy credentials, separate gallery with Irelia summary.
- All prior successful snapshots and collections are cached independently of connections. The desktop database is independent from the hosted site after import.

## Local storage and trust boundaries

Records live in `%LOCALAPPDATA%\RiftLedger\ledger.sqlite3`. The API key and account logins are stored separately via Windows user-bound DPAPI. The server binds only to 127.0.0.1, with a random launcher token and same-origin session cookie. No passwords, tokens, user roster, notes or exported JSON are in this repository. The local lockfile token stays in process memory and is used only for read-only loopback HTTPS requests. Local client TLS uses a self-signed certificate; TLS verification is relaxed only for explicit localhost, never for public Riot requests. No remote uploads or cloud sync. Restart via the batch file after closing the console.

## Development / testing

```powershell
py -3 -m unittest -v
py -3 app.py
```

Automated tests cover the LP attribution, account identity, inventory parsing, local lockfile boundary and SQLite import. Actual Windows DPAPI and live League responses must be tested on Windows with an active League client. The local client API is unsupported and may change; failures leave saved data available.

References:
- https://developer.riotgames.com/docs/lol
- https://developer.riotgames.com/apis
- https://www.riotgames.com/en/news/vanguard-faq
- https://lcu.kebs.dev/

Rift Ledger Companion is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing League of Legends. League of Legends and Riot Games are trademarks or registered trademarks of Riot Games, Inc.
