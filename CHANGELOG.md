# Changelog

All notable changes to this project are documented here.

This project follows [Semantic Versioning](https://semver.org/): MAJOR for
breaking changes, MINOR for backwards-compatible features, PATCH for
backwards-compatible bug fixes. The single source of truth for the current
version is `pyproject.toml` (mirrored into `package.json` and the
`<meta name="baklog-version">` tag in `index.html` for bug-bundle metadata).

## Release discipline

1. Land changes under `[Unreleased]` as they happen. Categorize under Added /
   Changed / Fixed / Removed.
2. When cutting a release: bump `pyproject.toml` + `package.json`, rename the
   `[Unreleased]` block to `[X.Y.Z] - YYYY-MM-DD`, open a fresh
   `[Unreleased]` heading above it.
3. Tag the commit: `git tag -a vX.Y.Z -m "BAKLOG vX.Y.Z"` then
   `git push origin vX.Y.Z`. The tag is the install-reproducibility contract;
   without it, "which version do you have?" is unanswerable for a second
   contributor.
4. **Before tagging (Windows):** run `.\scripts\release_preflight.ps1 -TagVersion vX.Y.Z`
   (pytest, Inno ISCC compile, full `build_windows.ps1` with bundle/import/connect
   smokes). Launch `release\BAKLOG\BAKLOG Tray.exe` for a quick manual smoke
   (version badge, sign-in, one Connect if relevant). CI `python-windows` must
   also compile `baklog.iss`. Tag push rebuilds on GitHub Actions; local
   artifacts are for testing only.
5. **Gates (tagging only):** working tree must be clean and GitHub CI must be green on the release commit on `main` before tagging, not before merge. Never tag WIP or a red/pending CI commit.
6. **Version numbers:** from 1.0 on, use plain SemVer with no zero padding:
   `1.0.0`, then `1.0.1`, `1.0.2`, `1.1.0`. The `0.9.0X` history stays as published.
   The CHANGELOG `[X.Y.Z]` section becomes the GitHub Release body, so it must
   exist and be user-facing before tagging (`scripts/release_notes.py`).
7. **Broken public installer:** do not bump version for a bad build alone. Fix
   on `main`, keep `pyproject.toml` on the same version, run
   `.\scripts\replace_release_tag.ps1 -Version X.Y.Z -Force` to replace the tag
   and re-publish assets at the same version.

## [Unreleased]

### Fixed

- Dashboard Backlog hours by store and Top genres now show every name and value label without skipping or overlapping

## [0.9.38] - 2026-12-27

### Added

- PlayStation library rows show a PS+ pill when a title is from PlayStation Plus rather than purchased, and a lock icon when that Plus license is inactive

### Changed

- The Steam % column is now Steam/MC. Dashboard cards, charts, and averages use the same Steam or Metacritic scores, and hovering over a review score shows where it comes from

### Fixed

- Free-claims refreshes keep each game's original discovery date, expiry, and corrected title

## [0.9.37] - 2026-12-26

### Changed

- The "Stale sync" chip, badge, and filter are now called "Missing from last sync", so they are not confused with stores that are due for a refresh
- Steal deals and cleanup suggestions ignore Steam scores from fewer than 50 reviews
- Unscored games sort to the end of the Steam % and Score columns instead of ranking as 0

### Added

- Auto-hide PeacockTV, Media Player, and 4 YoRHa as library noise. PlayStation also auto-hides the NFL and NBA apps, PSN skin titles, and Deluxe Upgrade add-ons. Epic auto-hides Map Pack
- Clear button next to "Missing from last sync" removes every game the latest store sync did not return; Remove on a single flagged row does the same. Undo is available, and a game comes back on its own if the store lists it again
- Pro scheduled refresh also updates connected wishlists, including store prices
- Pro tray deal alerts can notify on PlayStation, Xbox, and Nintendo wishlist price drops
- Switch info: Nintendo games and wishlist items get genres, release dates, publisher and box art from the US Nintendo eShop, including Switch exclusives with no Steam match
- Nintendo store links open the game's eShop page
- Non-Steam wishlists get Steam review scores the same way library rows do
- Steam review scores refresh when they are more than 30 days old, for Steam and non-Steam games and wishlists alike
- When a game has no Steam score, or Steam has fewer than 50 reviews, Metacritic can stand in for sorting, filters, picks, and deals (shown with an MC marker; toggle in Display). The minimum-rating filter and steal deals compare the number shown in the row
- Wishlist shows each store's own sale, plus the ITAD best price when ITAD is connected. Store discounts appear even without ITAD, including steals, top deal, picks, and the dashboard
- Wishlist max-price and price sort use the cheaper of the store price and the ITAD price
- Shift+click a Fetcher health wishlist chip to refresh every title, including current prices
- Shift+click the Steam % cell of a non-Steam game to set a Steam app id or store link, or none, when the automatic match is wrong. Clear the box to go back to the automatic match; the change applies on the next Steam reviews refresh

### Fixed

- Library file requests are restricted to the active profile's folder
- Failed or delayed Steam refreshes keep newer game details, and wishlists keep genres and release dates across syncs
- Changing a Steam match keeps game details, ProtonDB data, and covers tied to the correct match
- Cloud restore keeps local Steam details that the cloud copy does not include
- Wishlist prices that a store did not return are marked unverified, hidden from sales, and retried later
- Nintendo details found for one game also apply to other copies of that game, and stalled Nintendo wishlist requests time out
- Dashboard review averages use Steam reviews, and picks update when the Metacritic fallback setting changes
- Fetcher health shows when Steam review scores are due for a refresh
- Corrected the spelling of Ishizuchi in a free-claims listing
- Clearing and restoring games during a library refresh keeps your changes, including for GOG, Amazon, and itch.io
- Hiding or clearing a game now shows another owned copy from a different store, and bulk Clear includes missing duplicate copies
- Undo only reverses the removals or restores from that action
- Disconnecting the EA App stops its running refresh, and an earlier refresh cannot overwrite a newly connected EA account
- Epic and GOG non-game items stay filtered, and restored copies remain visible after restarting
- The header menu stays open when the window layout is rechecked
- Trophy and achievement popups stay open while keyboard focus is inside them
- Correcting or clearing a Steam match removes the previous match's metadata, ProtonDB data, and covers, including for games saved by older versions
- Steam review enrichment stops without changing matches when personal data cannot be read
- GOG wishlist covers use the saved Steam match, and the wishlist reloads after Steam review and co-op enrichment
- Cloud restore applies cleared Steam metadata; the cloud viewer shows release dates on the correct day and scores and sorts games like the desktop app
- Steam details refresh gradually, updating release dates and Early Access changes; unreleased games are checked daily
- Nintendo wishlist sync keeps the previous wishlist when a page fails, and incremental syncs repair old Nintendo genres and store links
- Store syncs and enrichment running at the same time keep each other's changes
- Humble library sync gets past the first page again
- Incomplete Humble library syncs keep existing games without marking them as missing from the last sync
- HLTB lookups work again after HowLongToBeat started blocking browser-like clients
- HLTB lookups retry later when HowLongToBeat is unavailable, instead of saving those games as having no match
- Free games are treated as zero-price games when sorting and filtering by price
- Combined wishlist rows show sales from other stores and choose the lowest-priced active sale; historical-low badges appear only when the displayed price qualifies
- Wishlist prices use the configured display currency without ITAD, and show the store's original currency when conversion is unavailable
- Store-filtered library and wishlist row counts use the selected store's games as the total
- Connecting or disconnecting ITAD immediately refreshes wishlist prices, and dashboard and picks update when displayed prices or deal badges change
- A failed store chip or red status pill opens the fetcher log unless the store needs reconnect or is not connected, in which case it still opens Connections. Opening the log leaves Retry failed available until a successful run
- Opening Connections from a failed chip or the red status pill dismisses only that fetcher's failure, keeping other failures from the same store available for Retry failed
- Shift+click a failed chip to force-refresh it or retry missed titles when that fetcher supports it
- Restoring an auto-hidden library row keeps it visible after the next library refresh. Store-only noise such as Epic Map Pack or PlayStation NFL hides that store's row only
- Trophy and achievement popups now close when you move away from them, switch tabs, click elsewhere, or press Escape, and the Deep sync button is easier to reach
- Escape closes the library More actions menu and the profile menu
- The profile menu no longer reopens already open after closing the header menu on narrow screens
- Dashboard library total updates right away after adding a custom game, without a refresh
- Dashboard wishlist deal totals and the "Showing N of Y" row count no longer lag behind after adding or filtering games
- Nintendo games no longer show the purchase date as the release date
- Nintendo wishlist genres no longer list storefront labels such as "Nintendo Switch"
- Nintendo wishlist store links no longer land on a missing page
- Disconnecting the EA app while an EA refresh is running now removes the saved EA sign-in for good, instead of the refresh saving it again
- The Pro cloud viewer now shows Steam review scores from synced catalogs
- Cached Steam library rows pick up Metacritic and developer fields from stored store pages
- Hidden gems use combined playtime across stores, so a game played elsewhere is not marked unplayed
- Newly bought Steam games, and Steam wishlist games that had no score yet, now get a review score on the next sync
- GOG wishlist games now pick up their Steam match and score correctly
- Changing or clearing a game's Steam match also removes the Metacritic score, genres, and co-op tags that came from the old match
- Turning the Metacritic fallback on or off updates picks, deals, and the dashboard right away, not just the table
- A Steam wishlist sale at 100% off now shows $0 instead of keeping the previous paid price after a refresh
- Wishlist deal cards and the dashboard update when a store sale price changes, even if the discount percent stays the same
- Dashboard wishlist deal cards show after store prices load when ITAD is disconnected
- Disconnecting ITAD drops cached ITAD deal prices from wishlist cards
- Grouped store prices such as yen amounts compare correctly against ITAD
- Pro scheduled refresh skips disconnected stores and waits longer after failed or empty refreshes
- Currency conversion and deal alerts read grouped prices and decimal commas, and previously converted wishlist prices are corrected
- Steam wishlist price refreshes fetch many games per request, so large wishlists finish sooner
- Xbox and PlayStation wishlists show games that became free as 100% off
- Full wishlist refreshes keep the previous price when an individual price request fails
- ITAD removes ended deals and saved prices in a different currency
- Deal alerts notify once per game across ITAD and store prices, and skip ended sales or games removed from the wishlist
- Saving library changes can be retried if the server stops responding, and an empty save no longer erases existing notes
- Undoing a removal during a library refresh keeps the restored game
- Steam match changes and resets are retried after a failed save, and resets from another browser are kept
- Hidden-game changes made in another browser stay in effect after restarting
- Refresh waits for browser-only data to be uploaded and does not start after cancellation or during a profile switch
- Clearing and restoring many games at once is faster
- Free game claims recognize owned Steam games when another store's copy is displayed
- EA refreshes no longer stall while library changes are saved, and disconnecting EA does not cancel a refresh started after reconnecting

## [0.9.36] - 2026-12-01

### Changed

- EA App Connect uses the signed-in EA Desktop app on this PC instead of a browser window (Windows)


## [0.9.35] - 2026-11-26

### Fixed

- EA Connect fails sooner when the deals page stays silent with a session cookie but no GraphQL traffic

## [0.9.34] - 2026-11-26

### Fixed

- EA Connect fails sooner when the deals page keeps returning unauthenticated session errors
- Fetcher chips stay clickable when another store is already running, and show why the queue is full

## [0.9.33] - 2026-11-26

### Fixed

- Wishlist Deals pick tab only shows on the Wishlist view
- ITAD deal chip recovers after sign-in when prices were wiped at boot

## [0.9.32] - 2026-11-26

### Fixed

- GOG spotlight titles use matched Steam capsules when available (no soft GOG padding banners)

## [0.9.31] - 2026-11-26

### Fixed

- Spotlight cover art is never cropped (always contain); wide GOG banners show as full cards and prefer Steam capsules when enrich upgrades

## [0.9.30] - 2026-11-26

### Fixed

- GOG portrait covers (Fallout 3, Alone in the Dark, and similar) use the real vertical Galaxy art instead of a landscape padding crop
- Portrait spotlight blur fades on the left like soft landscape covers; floating box art keeps hard edges

## [0.9.29] - 2026-11-26

### Fixed

- Tall portrait spotlight covers show the full capsule (centered card) instead of a zoomed center crop; soft left/right edges blend into the blur

## [0.9.28] - 2026-11-26

### Fixed

- Tall portrait spotlight titles stay fully visible while the cover floats; portrait and square covers keep a soft blurred backdrop on Midnight

## [0.9.27] - 2026-11-26

### Fixed

- Portrait spotlight covers show full title art again (full-bleed contain; square and soft landscape cards unchanged)

## [0.9.26] - 2026-11-25

### Fixed

- Soft landscape spotlight covers (low-res store art) sit centered in the card instead of tucked to the right

## [0.9.25] - 2026-11-25

### Fixed

- Dashboard spotlight: portrait cover titles no longer clip on float; square covers stay large; soft landscape art shows as a wide cover card with top/bottom breathing room

## [0.9.24] - 2026-11-25

### Fixed

- Library count +1 animation no longer sticks after the roll finishes and blocks later counter or chart updates
- Landing page: dual scrollbars and hard hero-mesh clip edges cleaned up; magic scrub centers on tall viewports

### Changed

- Landing CTAs flattened and accent chrome simplified; hero mesh uses a softer sweep

## [0.9.23] - 2026-11-25

### Added

- Pro bonus palettes in the profile menu: Storybook, Sapphire, and Emerald (six free themes stay free)
- After the first Steam library pull succeeds, a one-time prompt can start enrichment (reviews, tags, covers, ProtonDB, HowLongToBeat)
- Fetcher health shows countable progress on long syncs and a soft stall notice when output goes quiet

### Fixed

- Humble library sync works with Humble's redesigned site and is much faster on large libraries
- After you accept the first Steam enrich offer, a refused start shows a notice and retries once instead of failing silently
- Profile switch waits out in-flight refresh more reliably and can retry once if runs are still stopping
- When a fetcher stalls, Fetcher health offers close-browser retry
- Spotlight: nav buttons fill the pill on hover, portrait covers no longer clip titles, unsafe sponsor HTML is blocked
- Windows Settings → Apps version stays in sync after an in-app update
- GOG pagination, ITAD HTTP errors, and PSN wishlist timeouts are more resilient
- Starting a new Connect closes the previous Connect stream instead of stacking them
- Claim dialogs trap focus for keyboard/screen-reader use

### Changed

- Landing and FAQ: packaged beta requires account sign-in; privacy copy notes opt-in Pro cloud sync; Humble wishlist pause called out on the store wall
- baklog.app splash and magic-scrub sections use sharper product shots and a shorter how-it-works retell

## [0.9.22] - 2026-11-18

### Fixed

- Humble Connect after Humble's site/auth redesign: stays signed in, waits for a real login cookie (including newer `ory_session_…` cookies), stops login-page flash/reload loops, and cold-checks the profile before auto-fetch
- Humble library sync path updated for the redesigned site (Cloudflare wait, session keep); library refresh can still fail on some machines - dig-in continues
- Humble wishlist: redesign-aware capture; empty wishlist no longer marks login expired; WL Humble chip stays visible but paused while Humble has wishlist offline
- Free/ITAD auto-refresh cooldowns stamp when a run starts and back off briefly after a failed/cancelled auto run
- Library/wishlist tables no longer jump to the top after refresh, remove, or bulk edit; status alerts use corner toasts instead of full-width banners
- Spotlight: smoother fades, fewer mid-swap flashes, title click opens the right game, autoplay stays on unless you Pause
- Wishlist hide/note no longer affects the owned-library copy of the same title (and the reverse)
- After sign-in, Pro background store refresh uses your account library instead of a leftover empty Default profile
- Store chips and session-expired banners open the matching Connections card; failed chips stay red until a real reconnect or successful refresh
- GOG/Steam wishlist failures no longer replace titles with placeholder ids; overlapping library reloads are less likely to flash empty
- EA Connect returns sooner with clearer progress; headed Connect is less noisy about "Server unreachable"
- Steals "view all" matches the Steals card rules; unsafe spotlight/claim/deal/update links are ignored
- Uninstall wipe-data reports failure if cleanup did not finish; portable wipe leaves app binaries in place
- PSN fetch shows progress sooner; itch retries once on temporary 429/5xx; store HTTP errors no longer dump raw HTML into logs
- Privacy pages document Pro Cloud sync, analytics cookies, optional bug-report contact fields, and Clear cloud library

### Changed

- Pro Cloud sync / mirror viewer polish, Clear cloud library, Import Replace vs Merge
- Opt-in deal alerts (wishlist price drops + free games) with tray snooze
- Buy Pro in-app (Polar); Windows code-signing / publisher name
- ITAD prices across connected wishlists, not only Steam
- Landing copy: deal and watchlist alerts described as live (opt-in)

## [0.9.21] - 2026-11-18

### Fixed

- Humble Connect waits for a real saved login cookie before finishing, so library refresh can use the session after the window closes

## [0.9.20] - 2026-11-18

### Fixed

- Humble library refresh waits out Cloudflare and keeps the Connect session (same approach as Epic)
- Humble Connect only marks ready after a cold profile re-check so auto-fetch does not open a dead login page

## [0.9.19] - 2026-11-17

### Fixed

- Humble library refresh no longer dies when the browser navigate reply hangs

## [0.9.18] - 2026-11-17

### Fixed

- Humble stays signed in after Connect so library refresh can use the saved session

## [0.9.17] - 2026-11-17

### Fixed

- An empty Humble wishlist no longer marks your Humble login as expired
- The paused WL Humble chip stays out of Run stale / Retry failed
- Humble wishlist capture is safer when the list comes back (wishlist-only DOM scrape, keep rows if price lookup is partial)

## [0.9.16] - 2026-11-17

### Fixed

- Humble library sync works again after Humble's site redesign (session check + library list, with a DOM fallback)
- Humble wishlist sync is updated for the redesigned store; while Humble has wishlist offline the fetcher exits cleanly without signing you out of Humble
- WL Humble chip stays visible but disabled (with a short pause note) and is skipped by auto-fetch / Run stale until Humble restores wishlist

## [0.9.15] - 2026-11-17

### Fixed

- Free and ITAD auto-refresh stamp their interval when a run actually starts, then use a short retry delay after a failed or cancelled auto run instead of waiting the full interval or hammering every poll
- Manual Free/ITAD chip failures no longer rewrite the auto-refresh cooldown

## [0.9.14] - 2026-11-17

### Fixed

- Removing or bulk-editing games no longer snaps the library, wishlist, or itch table back to the top
- ITAD “Prices refreshed” and similar status alerts show as corner toasts instead of full-width banners that push the page down
- Update, boot, and Connections browser warnings join the same corner stack so they no longer overlap status toasts

## [0.9.13] - 2026-11-16

### Fixed

- Clicking a spotlight title while it is transitioning opens that game in Library, not the previous slide

## [0.9.12] - 2026-11-15

### Fixed

- Dashboard spotlight fades smoothly through to the background between titles

## [0.9.11] - 2026-11-14

### Fixed

- Failed GOG or Steam wishlist refreshes no longer replace real titles with placeholder GOG or Steam id names.
- Library and wishlist reloads are less likely to flash empty or clobber each other when refreshes overlap.
- Spotlight swaps hold the fade until the next slide is ready; store, claim, deal, and update links ignore unsafe URLs.
- Uninstall wipe data reports failure if cleanup did not finish; portable wipe leaves the app binaries in place.

## [0.9.1] - 2026-11-13

### Fixed

- Spotlight keeps autoplaying by default (Pause is user-only), and fades between cover, logo, sale, and portrait slides wait for art fit so the swap does not flash mid-motion.

## [0.9.09] - 2026-11-13

### Fixed

- Hiding a wishlist title (or adding a wishlist note) no longer hides or edits the same title in your owned library, and the reverse.
- Spotlight slides fade between cards more smoothly, including when the system prefers reduced motion.
- After you sign in, Pro background store refresh uses your account library instead of a leftover empty Default profile.

## [0.9.08] - 2026-11-08

### Fixed

- Steals "view all" uses the same high-rating + deep-cut rules as the Steals card (no unrated 50%+ fillers).
- Connect is less likely to flash red store chips or leave stale network errors in bug-report bundles.
- Failed store chips stay red until a real reconnect or a successful refresh; the header fetcher pill matches the chips.
- Spotlight jumps into the library land on the right row more reliably on the first click.
- EA Connect returns sooner after sign-in instead of a long silent wait on the deals page.

## [0.9.07] - 2026-11-07

### Fixed

- Library table no longer jumps to the top after a store refresh finishes.
- PlayStation Network fetch shows progress sooner instead of sitting quiet for a long stretch.
- Expired or failed store chips and the session-expired banner open the matching Connections card (including lower rail stores) instead of the first entry.
- Connections cards show a last-fetch error when a refresh fails while the store still reads Connected (for example Xbox rate limits).
- Store HTTP errors no longer dump raw HTML into the fetcher log; itch retries once on temporary 429/5xx responses.
- EA Connect reports clearer progress while the deals page finishes confirming the session.
- Headed Connect is less likely to spam "Server unreachable" toasts, and clearing an old browser profile no longer blocks the local server on the Connect start request.
- Privacy pages document Pro Cloud sync, GA4 cookies, optional bug-report contact fields, and Clear cloud library (sync-off keeps existing cloud files).

## [0.9.06] - 2026-11-06

### Fixed

- Nintendo wishlist Connect no longer reports ready on an empty guest wishlist
  before you sign in (GraphQL wishlist proof required).
- Free-claim title matching ignores leftover "Steam Key" and free-on-EGS wording
  so cross-store duplicates merge more reliably.
- itch bundle claim copy clarifies that Ctrl+click claim still needs a donation
  when the listing requires one.
- A Polar Pro subscription that is past due (payment retry) keeps Pro access
  until Polar marks it unpaid or revoked.

### Changed

- Landing and Pro feed copy describe deal and watchlist alerts as live (opt-in),
  not coming soon.

## [0.9.05] - 2026-10-28

### Fixed

- Linux store fetch keeps the desktop display env for child processes, so Amazon
  (Prime Gaming) Dashboard refresh after Connect no longer fails with a missing
  `$DISPLAY` / X server error. If BAKLOG was started without a graphical session,
  the error now asks you to launch from the desktop instead of crashing Chrome.
- Steam review scores for non-Steam libraries (GOG and others) work again after
  Steam retired the old store review URL.
- GOG Connect raises the sign-in window more reliably on the first click.

## [0.9.04] - 2026-10-26

### Fixed

- Linux Connect no longer fails when system Chrome is a shell wrapper under the
  frozen app (browser launch could exit immediately with a bash readline error).
- Amazon Web Connect waits through 2FA instead of jumping to My Collection right
  after the password step.
- Linux Start script waits for the server before opening the dashboard (avoids a
  blank early tab).
- In-app updates on Linux/macOS use the same temp folder as the apply script
  (`$TMPDIR` or `/tmp`), so Install & restart no longer fails when Windows-style
  TEMP vars differ.
- Managed Connect browser downloads on Linux keep helper binaries executable.
- Snap-only Chrome is no longer preferred over a downloaded Connect browser
  (set `BAKLOG_ALLOW_SNAP_CHROME=1` to force Snap/Flatpak).
- A Polar Pro purchase that was later refunded or revoked is no longer re-applied
  by the daily entitlement check when an earlier unmatched checkout row was still
  open.
- Pro deal alerts keep working when the tray runs for more than a day without
  opening the dashboard (and after a server restart) until you sign out.

## [0.9.03] - 2026-10-13

### Added

- Connections **Clear cloud library** deletes synced catalog and personal files from your account cloud storage (with confirm). Local files and store credentials stay on this PC.
- Import from cloud mirror offers **Replace** or **Merge**: merge keeps local-only games and statuses while cloud wins on overlapping keys.
- Pro: optional **Deal alerts** (off by default, turn on in Connections). BAKLOG refreshes wishlist prices and the free games feed in the background, and the tray tells you when a wishlist game drops in price or a new free game appears. **Snooze alerts today** in the tray menu mutes them until tomorrow.

### Changed

- You can buy BAKLOG Pro from the Pro tab in the app. Pro switches on for the account you're signed in with.
- The Pro tab stays visible on Pro accounts and shows your plan: when your free Pro ends, or a link to manage your subscription.
- The Windows app and installer are code-signed, so SmartScreen shows the publisher name instead of "Unknown publisher".
- ITAD prices now cover every connected wishlist (GOG, Epic, PlayStation, Ubisoft, Xbox, Nintendo, Humble), not only Steam. Very large wishlists fill in over a few runs.

### Fixed

- Activating a Pro license key in the desktop app no longer fails with an "Access denied" error.
- Buying Pro before creating a BAKLOG account now turns Pro on automatically when you create an account with the same email.
- Beta testers who buy Pro keep it after the free beta period ends, and get their unused beta time added after their subscription ends.

## [0.9.02] - 2026-09-11

### Changed

- Pro **Cloud sync** is live (opt-in): risk confirm before enable, Sync now uploads catalogs and personal statuses, browse at baklog.app/mirror, Import overwrites the active local profile. Credentials stay on your PC. Turning sync off stops uploads; existing cloud files remain until you delete them in account storage.
- Hosted cloud library metric columns (status, playtime, scores, dates) are vertically centered in the row while the title stays top-aligned.
- Hosted cloud library keeps every metric column on tablet via horizontal scroll instead of hiding Price / Metacritic / Released.
- Hosted cloud library phone cards show all metrics in a wrapping stats band under the title (Status through Last played).
- Hosted cloud library rows show covers (store CDNs) plus playtime, HLTB, Steam %, Metacritic, deal price when synced, release, and last played - closer to the desktop library table without uploading image files.
- Hosted cloud library About this view explains read-only sync vs desktop Import, that store credentials stay on your PC, and when more than one cloud profile is uploaded it notes that the table is merged.
- Import from cloud mirror can choose which cloud profile folder to pull into the current local profile.
- Hosted cloud library (`/mirror`) is usable on phone and tablet: app breakpoint ladder, touch-sized controls, and card rows on narrow viewports.
- Hosted cloud library (`/mirror`) header uses the same brand lockup as the desktop app (logo, wordmark, Cloud chip) at a denser size so it does not read oversized without the app nav beside it; Refresh and Sign out stay in the header.
- Free claims feed refreshed (Epic Alone With You, GOG State of Mind, and related giveaways).
- Library watch no longer ships with a default Pico Park watch; only watches you arm stay armed.
- Pro tab label is Back BAKLOG; Pro page hero is a flat brand strip; sample sponsor games are out of the shipped feed.
- Sponsored deal cards only show review scores and prices the feed actually supplies.

### Fixed

- Free claims download will not replace a newer local feed with an older baklog.app copy (for example right after Publish, before the site updates). Re-fetching the same hosted feed no longer fails after a successful write.
- Hosted cloud library (`/mirror`) remembers cover URLs that already failed so virtual scroll does not re-request dead itch CDN images on every scroll.
- Hosted cloud library cover fallback no longer uses inline `onerror` (blocked by CSP); dead CDN art still shows the letter placeholder.
- Hosted cloud library always keeps a letter placeholder under covers, so dead itch/Steam art never leaves an empty hole.
- Hosted cloud library covers fall back to the Steam header art when the portrait library capsule is missing (for example Afterfall InSanity Extended Edition).
- Hosted cloud library covers load again (CSP allows HTTPS store CDN images on `/mirror`).
- Hosted cloud library scrolls large catalogs with virtual rows so the page does not freeze when thousands of games load.
- Cloud mirror page no longer hits "Too many requests" when loading a full library (higher limits for `/api/mirror` and `/api/auth-config`).
- Ubisoft wishlist Connect retries once on a transient browser navigation error before failing.
- Add-game dialog footer uses the shared modal actions layout so body copy cannot overlap buttons on short viewports.

## [0.9.01] - 2026-09-01

### Added

- Packaged Linux zip (`BAKLOG-linux64.zip`) on GitHub Releases (server + Start script; no tray yet). Prefer a desktop or GUI session - Connect needs a headed browser.

### Changed

- baklog.app is open beta: signup confirmation includes the GitHub Releases download link.
- Free claims feed refreshed (stale approved-only ids dropped).
- Docs and in-app tips describe open beta downloads for Windows, macOS, and Linux.
- Auto-enrich new games stays off by default (opt in from Fetcher health).

### Fixed

- In-app updates on Windows refresh the version shown in Settings → Apps for Setup installs.
- Dashboard and picks jumps to a library row re-check the target after scroll so the wrong game is not left under the sticky header on phone and mid-width layouts.
- Source and packaged runs no longer share one browser error history when both use the same localhost origin; each runtime keeps its own log.
- HowLongToBeat lookup works again after an API change; the confirm dialog shows an ETA on large runs, Shift+click retries cached misses, and long runs save progress as they go.
- Library count +1 popup sits on the middle line on phone, mid-width, and desktop layouts.
- HLTB confirm and other dialogs no longer overlap action buttons on short viewports.
- Epic library fetch no longer crashes packaged builds when playtime data is empty after a sync.

## [0.9.00] - 2026-08-18

### Added

- If Chrome or Edge is missing, Connect downloads a pinned browser once into the data folder. System browsers and `BAKLOG_CHROME_PATH` still win; `BAKLOG_NO_CHROMIUM_DOWNLOAD=1` disables the fallback.
- Discord invite in the app menu and on baklog.app.

### Fixed

- Deal UI stays off until ITAD is connected (price column, deal radar, Picks Deals tab).
- Hidden and duplicate wishlist rows stay off deal radar, dashboard counts, and insight/marquee deal lines.
- Recently added keeps a genuine haul of games instead of wiping same-second batches in an existing library.
- Battle.net and PSN Connect write local logs when the sign-in window closes immediately.
- Phone and tablet layout for library cards, dashboard, and the header menu.
- Pre-header alert banners line up with the app header.

### Changed

- In-app updates are check-then-click only. No background download.
- Main tabs collapse to a menu on smaller screens. Fetcher health on phone is a full-screen sheet.
- Marketing site adds structured data and crawl rules. Analytics run on baklog.app only, not in the desktop app.

## [0.8.47] - 2026-08-02

### Changed

- Hide in-house Pro upgrade banners (dashboard/wishlist/library/itch stripes and spotlight house slides) behind `HOUSE_PRO_BANNERS_ENABLED` until the Pro funnel is ready for stranger beta. Paid placement paths are unchanged.
- README screenshot gallery uses Dashboard / Library / Wishlist / Connections shots from a generated fictional profile; hosted `#demo` copy no longer claims it mirrors the full app.
- Connections zero-state lead covers Epic, GOG, and Prime Gaming alongside Steam so free-start matches the landing narrative.
- Connected-but-empty dashboard hint points at fetcher chips instead of telling people to start a library fetch by hand (`autoFetchOnConnect` is the default).
- Hosted free-claims feed gets explicit CDN cache headers (`s-maxage=600`, stale-while-revalidate=3600).
- Refresh curated / landing free-claims feeds; dismiss null-end lingerers and prune stale null `ends_at` on carry-forward.

### Fixed

- Co-op tags chip no longer sticks at "N new" when Steam `appdetails` returns `success:false` (write `coop_online` / `coop_local` false; network exceptions still leave fields unset for retry).
- Free-claims publish no longer promotes mobile+EGS ITAD titles to unlinkable `epic_mobile` rows without `claim_urls` (keep `epic` + `claim_url`); fetch warning names dropped ids.
- Auto-hide exact title `fab-listing-live` as library noise like other non-game listings.
- Vitest house-creative suites opt into `setHouseProBannersForTest(true)` so CI stays green while production keeps house Pro banners off.

### Added

- Demo screenshot capture tooling (`scripts/generate-demo-profile.mjs`, `scripts/capture-screenshots.ps1` / `.mjs`) with a row-count contamination guard against real local libraries.
- `scripts/check_claims_feed_age.ps1` to warn when the free-claims feed is older than N days.

## [0.8.46] - 2026-08-01

### Fixed

- Dashboard no longer shows leftover Library/Wishlist/itch #summary chips after navigate (including cached dashboard returns).
- Library/Wishlist/itch status chips (e.g. Backlog) wrap in the same row as store/stat chips instead of a forced extra row.
- Connect URL/host checks use hostname allowlists (Battle.net/Epic) instead of substring/`endswith` host matching (CodeQL).
- Release gates rule: commit/push/merge first; clean tree + green CI only before tag.

## [0.8.45] - 2026-08-01

### Fixed

- Reviews and Co-op tags no longer hit the global 30-minute kill on large libraries (`maxRunSeconds: 0`, same as HLTB).
- Reviews/Tags flush catalog JSON mid-store so cancel or timeout keeps progress already written.
- Auto-enrich runs Reviews before Tags (Tags needs the appid map); empty-map Tags skips with exit 0 instead of sticky failed.
- Auto-enrich is true opt-in: missing/`undefined` pref no longer enables the checkbox or queues enrichers.
- Fetcher Cancel no longer sticks after short enrichers finish: ignore non-cancellable chip states, force-refresh idle `/api/runs` snaps, and reattach enrich-lane runs in `syncFromServer`.

### Changed

- Reviews storesearch delay 1.0s → 0.4s; appreviews throttle 1.5s → 0.75s (appdetails for Tags/Covers stays at 1.5s).

## [0.8.44] - 2026-07-31

### Fixed

- Red fetcher status pill / failed chip click always clears sticky failed state (including already-connected and non-auth failures), so the UI cannot stay bricked on a red pill; dual-source reconnect (`amazon_web` / `gog_galaxy` / `itch_local`) now clears the matching library chip too.
- Fetcher chips no longer spin forever after a missed SSE `done`: reconcile closes zombie EventSource streams when `/api/runs` history already finished, applies post-fetch reload, and stream-drop handling covers enrich lanes plus failed/cancelled outcomes.
- Connections "Cancel sign-in" control has spacing above the button under the connect log.

## [0.8.43] - 2026-07-31

### Fixed

- Epic Connect Cloudflare managed challenge on `/id/api/email/exists`: passively sniff the XHR body for `__cf_chl_tk`, open that URL in a background tab so CF's orchestrator can run (Epic was dumping challenge HTML into the form error as text, so the script never executed). Skip heavy STEALTH_INIT for Epic to reduce Bot Management noise; keep the system-browser OAuth escape hatch in the wait hint.

## [0.8.42] - 2026-07-31

### Fixed

- Epic Connect: revert 0.8.41 Epic fingerprint/DOM-polling/CF-classification changes that triggered Cloudflare managed challenges on `/id/api/email/exists` (restore `--disable-extensions`, stop per-tick `content()` scraping on the login page, page-mode-only CF detection). Epic library Reconnect now preserves the browser profile so `cf_clearance` survives retries; Disconnect still wipes clean.

## [0.8.41] - 2026-07-31

### Fixed

- Xbox / Nintendo wishlist Connect no longer flash-closes from orphaned fetcher Chrome: bounded profile close joins then force-releases holders; launch retry kills only pre-existing PIDs (not the new window); cancel API + UI when Connect stalls.
- Nintendo wishlist Connect no longer false-completes on an empty guest GraphQL wishlist; requires customer auth proof and logs polls to `connect-nintendo_wishlist.log`.
- Epic / Epic wishlist Connect: detect Cloudflare managed challenge HTML (`_cf_chl_opt` / Enable JavaScript and cookies), keep polling with a clear wait hint, and launch Epic Connect without `--disable-extensions` to reduce Bot Management flags.

## [0.8.40] - 2026-07-31

### Fixed

- Battle.net Connect no longer false-completes from a stale Chrome profile: sniffer matches `games-and-subs` only (not any `/api/`), in-page 401 ignores sniffer/external cookies and keeps the login window open, Connect always clears the Battle.net browser profile on start, and a post-connect `probe_browser_session` vetoes `mark_connected` when the saved cookie still gets 401.

## [0.8.39] - 2026-07-31

### Fixed

- Battle.net Connect hang on the Games page in frozen builds: `extract_battlenet_session` imported `battlenet_client` (and thus `browser_cookie3`) before sniffer/in-page success paths, so a missing frozen dependency returned `None` forever and never wrote `connect-battlenet.log`. Sniffer and in-page probe now run first; `browser_cookie3` is lazy-imported only inside `from_browser()`; Connect completes when the Games SPA proves the session; connect logging always tees under the data dir.

## [0.8.38] - 2026-07-31

### Fixed

- In-app Install & restart on Windows: root cause of the 0.8.36→0.8.37 apply failure. Launching the apply helper with `DETACHED_PROCESS` made `powershell.exe` exit immediately with rc=0 (no console host), so nothing was applied while the server still shut down and `applying.lock` blocked the tray watchdog. Drop `DETACHED_PROCESS`, use `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`, kill tray/server with a self-excluding process walk (never `taskkill /T` on ourselves), always write `apply-result.json` / clear the lock / relaunch the tray on failure, use .NET zip extraction, and require an `apply-started.json` handshake before shutting the server down. Apply progress goes to `%TEMP%\BAKLOG-update\apply.log`; lock TTL shortened to 120s with heartbeats.
- Battle.net Connect diagnostics: per-message rate-limited logging teed to `<data>/connect-battlenet.log` (visible under Tray launches), drop forbidden Origin/Referer from the in-page probe, broaden the network sniffer to any `account.battle.net/api` 200, and fall back to `Network.getCookies` with explicit urls when the CDP cookie dump is empty.
- Bug bundles / `/api/diagnostics`: include update phase, apply result, applying-lock age, and apply log tail so the next stuck-update report is conclusive.

## [0.8.37] - 2026-07-31

### Fixed

- Battle.net Connect: when the Games SPA already loads `games-and-subs` successfully, complete Connect from that network 200 (sniffer) instead of hanging on a failing external/in-page probe; re-select the live Games tab each poll; add Origin/Referer to the in-page probe; rate-limited stderr diagnostics for probe status/URL/cookies.

## [0.8.36] - 2026-07-31

### Fixed

- In-app Install & restart on Windows/macOS: stop the tray server watchdog from respawning BAKLOG while files are being replaced (`applying.lock`), launch the apply helper detached from the server process tree, and tree-kill tray/server before copying. Fixes the stuck "Installing update and restarting…" state where the UI never came back on a new build. (Re-released same version.)
- Battle.net Connect: verify the library session with an in-page `games-and-subs` fetch (real browser cookies + Origin) so arriving on the Games page completes Connect/Reconnect instead of hanging while an external probe keeps getting 401. URL-decode `XSRF-TOKEN` when probing from Python.
- In-app update: suppress and prune expected `/api/update/status` and `/api/update/apply-result` network errors across Install & restart (sessionStorage survives the relaunch; boot clears the flag). Stops sticky "Server unreachable" entries from dominating bug bundles after a successful update.
- Vitest forks pass `--no-experimental-webstorage` so Node 25 no longer shadows happy-dom `localStorage` (update-dismiss tests).

## [0.8.35] - 2026-07-28

### Fixed

- Headed Connect on Windows: Chrome/Edge launcher exit code 0 no longer aborts before CDP attaches (Battle.net and other browser sign-ins were closing immediately with "Browser exited immediately (code 0)"). Wait for `/json/version`, and on exit 0 with no CDP release the profile lock and retry once.
- Sticky **Install & restart** banner after a successful in-app update: ready packages that are already installed (or older) are discarded on boot, apply scripts clear the ready package after success, and a successful `apply-result` is acknowledged once with a short toast instead of re-showing the ready banner.
- Vitest sync-pair extractor accepts double-quoted `AD_LOCATIONS` in `admin/admin.js`; claims workspace stale-filter test matches the intentional default-All visibility of stale rows.
- Header brand badge shows Beta plus `vX.Y.Z` from `/api/config` (same source as the kebab version line).
- Tablet header wrap: order/`flex-basis` now target `.app-header-nav-wrap` so tabs drop to a full-width second row; phone nav fade uses `var(--bg)`.

## [0.8.34] - 2026-07-22

### Fixed

- Bump Pillow minimum version to `>=12.3.0` to resolve 7 Dependabot vulnerabilities (5 high, 2 moderate) in `requirements.txt` and `pyproject.toml`.
- Bump setuptools to `>=83.0.0` to resolve Dependabot alert (medium).
- `npm audit fix` to resolve brace-expansion (high) and js-yaml (high) transitive deps.
- Frozen build parity: `pyproject.toml` copied to bundle root for frozen version detection; bundle layout, data dir migration, fetcher dispatch, and import verification are all gated via `frozen_bundle_smoke.py`.
- Frozen `_import_smoke` subprocess console windows suppressed via `CREATE_NO_WINDOW`.
- Ruff lint warnings resolved in `scripts/` and `tools/` (E501, E701, F401, F841, I001).
- Lint errors in `server.py`, `dev_frozen_parity.py`, `server_internal_routes.py`.
- Updated curated free claims data (add/remove expired entries, update dismissed).

## [0.8.33] - 2026-07-14

### Fixed

- Steam storesearch/reviews CORS: proxy requests through local server using real browser User-Agent.
- Nintendo fetch auth failure: reconnect window was closing immediately after stale cookies; `abort_if_browser_closed` guards added to 6 connect extractors.
- Battle.net connect window closing immediately on stale cookies.
- Headless Chrome close blocks fetcher exit in `fetch_humble.py`, `fetch_humble_wishlist.py`, `fetch_nintendo.py`, `fetch_nintendo_wishlist.py`, `fetch_psn_wishlist.py`, `fetch_ubisoft.py` — switched to daemon threads.
- `fetch_amazon_web` lazy import prefix missing (`clients.` → `clients.amazon_web_client`).
- `fetch_free_claims` missing `enrich` lane in `/api/runs/cancel` validation.
- Sanitize blurb double-escape reverted in `claim-card.js` (entity decoding restored).
- Redact sensitive tokens in fetcher progress logging; 30 CodeQL alerts resolved.
- `insertAdjacentHTML` replaces `innerHTML` in update-check and trophy-popover.
- Mock pro-view.js in itch-tab-visibility test to prevent async leak after teardown.
- Test fixes surfaced by CI (two pre-existing failures, monkeypatch kwargs).

### Changed

- Dependabot dependency bumps (pip & npm) for security advisories.

## [0.8.32] - 2026-07-14

### Added

- Frozen bundle smoke tests: bundle layout, data dir migration, fetcher dispatch, and import verification.
- `pyproject.toml` copied to bundle root for frozen version detection.

### Fixed

- Frozen bundle root path serves app HTML instead of directory listing via `translate_path` resolving from `static_root()` for PyInstaller builds.
- CDP browser launch captures Chrome stderr on failure for diagnostics (Battlenet/Amazon_web connect).

## [0.8.30] - 2026-06-27

### Fixed

- Inno Setup install crash: `{app}` expanded in `InitializeWizard` before the install path exists (runtime error at line 82). Finish-page copy now fills on `CurPageChanged` when `{app}` is valid.

## [0.8.29] - 2026-06-27

### Fixed

- Inno Setup uninstall flow: replace invalid `CreateInputOptionPage(uwUninstall)` with MsgBox prompts (Inno has no uninstall wizard pages).

## [0.8.28] - 2026-06-27

### Fixed

- Inno Setup compile error on `CreateOutputMsgPage` (invalid extra parameters blocked v0.8.27 Windows release).

## [0.8.27] - 2026-06-27

### Added

- macOS release pipeline: `packaging/build_macos.sh`, CI `build-macos` job uploads `BAKLOG-macos.zip` + `.sha256` on tag.
- Unsigned-beta trust notes in diagnostics/update-check (`unsigned_beta`, `trust_note`) and guide docs (SmartScreen, Gatekeeper, ARP drift).
- `sign_in_active` on `/api/update-check` so the update banner hides **Update now** while a store sign-in window is open.
- In-app update recovery: apply scripts write `apply-result.json`, restore from backup on copy failure, and retain the newest `BAKLOG-backup-*` only.
- Ready-state persistence (`ready.json`) survives server/tray restart; **Discard download** clears verified packages from disk.
- `GET /api/update/apply-result`, `POST /api/update/discard-ready`; post-apply UI polling with tray restart recovery copy.
- Zip bundle ships **Uninstall BAKLOG.bat** for portable cleanup; Inno uninstall/finish copy is portable-aware when `portable.txt` exists.
- Apply blocked while a store sign-in window is open; update-check exposes `fetchers_in_flight` for proactive UI hints.

### Changed

- Personal doc load/save extracted to `shared/server_personal.py`; `server.py` line budget headroom restored.
- `apply_update.sh` no longer depends on system `python3` for path resolution.
- `js/fetcher/runner/index.js` added to module-size CI budget (2200 lines, ratchet down after splits).
- Public copy aligned to canonical **no telemetry by default** wording (README, SECURITY, Pro promo trust points, guide FAQ, landing trust section).
- **Run** / **RunManager** extracted from `server.py` into `shared/run_manager.py`; server line budget ratcheted to 3000.
- Connections left-rail grouping and status pills moved to `js/connections-rail.js`.
- Dev vs frozen footgun mitigated: document `PORT=8766` with separate `BAKLOG_DATA_DIR`; dev banner warns about shared localhost storage.
- Streaming download progress in `fetch_url_to_file`; tray notifies when a verified update is ready to install.
- Diagnostics and update-check expose `install_source`, `arp_version`, and `arp_version_mismatch` (Windows Setup vs zip apply visibility).
- Update install confirm footnote when Add/Remove Programs may lag behind in-app zip updates.
- Uninstall wizard choice: keep library data or remove everything (including `%LOCALAPPDATA%\BAKLOG-Data`, OS keyring master key, and login autostart).
- Header **Dev server** chip when `python server.py` is active; warns when persisted errors mix dev and installed sessions on shared localhost storage.
- `resolved_data_dir_for_uninstall()` so portable installs wipe co-located data beside `BAKLOG.exe`.
- `/api/config` `runtime_label` (`dev` / `installed` / `portable`) for UI runtime detection; `frozen` kept for compatibility.
- Tray menu **Open data folder** opens the active profile data directory in Explorer.
- Installer finish page shows library vs app paths; full uninstall nudges Connections **Export bundle** before wipe.
- `packaging/build_macos.sh` full PyInstaller build + CI attach on tag.

### Fixed

- Installer shortcuts and Add/Remove Programs icon: `BAKLOG.ico` now installed at `{app}\BAKLOG.ico` (was missing from the bundle root).
- Supersampled installer wizard images and multi-size `.ico` assets for smoother branding on HiDPI displays.
- Uninstall cleanup stops running BAKLOG processes before wiping data; tray uninstall flags require the frozen exe (dev `tray_app.py` cannot wipe install data).
- `/api/config` exposes `data_dir_path` for dev sessions (redacted), not only frozen builds.

## [0.8.26] - 2026-06-26

### Added

- Pro-gated **Run stale** button in Fetcher health (queues every stale store back-to-back).
- Guide **Known issues (beta)** section for stranger-wave expectations.

### Changed

- FAQ, README, landing, and in-app `PRO_PROMO`: queued bulk refresh is **live on Pro** (not coming soon).
- `EVENT_AUDIT.md`: EVT-03 agent-log blocks marked resolved.

### Fixed

- Profile **rename** requires PIN when the profile is PIN-locked (matches delete).
- Persisted **queue wait timeout** errors pruned after a healthy `/api/runs` sync.

## [0.8.25] - 2026-06-26

### Fixed

- Sign-in "Could not verify your session on the server" on frozen upgrades: install-dir auth `.env` now wins over stale `BAKLOG-Data` keys; data-dir auth file is overwritten on migration when bundled keys differ.
- ES256 Supabase access tokens: JWKS warmup at server boot, client retry with cache reset on transient HTTPS failures.
- Auth gate no longer fails sign-in after a successful session probe when comp-Pro refresh is best-effort only; longer probe backoff.
- Comp-Pro invitees on builds without `service_role`: server returns `plan=pro` without forcing `refreshSession` unless Supabase metadata was actually updated.

### Added

- `scripts/debug_auth_env.py` for local auth env / JWKS / JWT-secret alignment checks (no secrets printed).

## [0.8.24] - 2026-06-26

### Fixed

- Auth gate retries `/api/auth/session` briefly before showing a false "could not verify" error on first sign-in.

### Changed

- Installer branding uses the canonical rounded app icon (gradient mark, proper alpha in `.ico`); desktop and Start Menu shortcuts use `BAKLOG.ico`; tray and frozen exes embed the same icon.

## [0.8.23] - 2026-06-26

### Fixed

- Frozen upgrades: sync bundled auth `.env` from the install folder into `BAKLOG-Data` when auth keys are missing (fixes sign-in "Could not verify your session on the server" after reinstall).
- PyInstaller builds set certifi CA bundle for Supabase JWKS verification.

## [0.8.22] - 2026-06-26

### Added

- Hosted auth pages on baklog.app (`/auth/confirmed`, `/auth/reset`) plus `api/auth-config` for password reset.
- Resend confirmation email button on the auth gate when sign-in fails with unconfirmed email.
- Supabase email template files under `landing/supabase-email-templates/`.
- Pre-release `release_smoke` pytest marker: live Steam store contract + batch client regression (`tests/test_release_smoke.py`); runs in `release.yml` and `test-all.ps1 -Full`.

### Changed

- Sign-up and password-reset redirects default to baklog.app (confirm from phone or any device).
- Tagged releases build and ship `BAKLOG-Setup.exe` (Inno Setup on CI) alongside the portable zip.
- Windows installer branding: BAKLOG icon, wizard images, and updated welcome copy (`packaging/generate_installer_assets.py`).

### Fixed

- Steam library fetch: store `/api/appdetails` returns HTTP 400 for comma-separated appids; `get_app_details_batch` now fetches one appid per request.
- Inno Setup script: `{localappdata}` constant for `BAKLOG-Data` path (was invalid `{userlocalappdata}`).

## [0.8.21] - 2026-06-25

### Added

- Custom ordered lists in Picks (up to three user-named library tabs, drag reorder, bulk Add to list).
- Library noise transparency: **Filtered N non-games** summary chip, noise-only hidden panel view, **Not a game?** false-positive report.
- Automated tests for noise summary chip, chip-to-panel wiring, custom-lists integration, and fetcher noise-tag migrations.

### Changed

- Fetchers tag more non-game rows with `noise` instead of dropping them (GOG non-game `mediaType`, Nintendo vouchers/subs, Epic addon-only catalog, itch non-videogame classifications).
- Guide: document the Filtered non-games chip under library noise.

### Fixed

- Deal-hero card omits HLTB stat when main story hours are zero or missing.
- Nintendo `edition_title_join_key` for receipt-to-catalog title joins.
- Fetcher library-noise rule consolidation (`shared/library_noise.py` sync pair).

## [0.8.20] - 2026-06-25

### Added

- Post-build frozen bundle smoke gate (`scripts/frozen_bundle_smoke.py`): layout,
  bundled auth `.env`, data-dir migration, `/api/config`, and fetcher dispatch.
- Release workflow fail-fast check for `BAKLOG_SUPABASE_URL` / `BAKLOG_SUPABASE_ANON_KEY`
  before PyInstaller runs.
- Maintainer `provision_pro_user` CLI for comp-Pro beta ops.
- Header full-screen toggle (TV icon) between fetcher log and profile menu.
- `scripts/release_preflight.ps1` local gate before tagging (version sync, GH secrets, test-all -Full, optional frozen build).

### Changed

- Affiliate disclosures: Green Man Gaming (Impact) enrollment noted in
  `landing/index.html`, `PRIVACY.md`, and `js/affiliate.js` (sponsor creatives
  still pending).
- Release workflow runs frontend build + dist-integrity + bundle-size checks before PyInstaller.
- `packaging/build_windows.ps1` logs whether auth env vars are set (no values) before writing bundled `.env`.

## [0.8.19] - 2026-06-25

### Added

- Self-service Supabase signup plus forgot/reset password on the auth gate.
- Comp-Pro on login for invitee emails listed in `packaging/pro_invitees.txt`
  (requires `SUPABASE_SERVICE_ROLE_KEY` on the server that handles sign-in).

### Changed

- Frozen installs store library data under `%LOCALAPPDATA%\BAKLOG-Data` on
  Windows (resumable migration from a co-located install; `portable.txt` keeps
  single-folder mode). `BAKLOG_DATA_DIR` override still migrates from the legacy
  install dir on first boot.
- Shared connect loop and smoother headed sign-in for browser-backed stores.
- Dependabot dependency bumps (GitHub Actions, pip, npm) and server helper
  extractions (`shared/server_auth_session.py`, `shared/server_epic_oauth.py`,
  and related modules).

### Fixed

- EA Connect: GraphQL hook pipeline, profile isolation during connect, and
  `initial_url` on `launch_persistent_profile` (regression from the EA connect
  merge).
- Library count combat-text: sequential `+1` popups, linear hero roll,
  tick-synced popups on small acquisition deltas, and mega-hero handoff when
  `fireLibraryCountFlash` owns the burst.
- Profile dismiss/switch isolation and related localStorage scoping.
- CI stability after dependency merges (Vitest, ruff, server line budget,
  Linux pytest flakes).

## [0.8.18] - 2026-06-15

### Fixed

- Legacy `.env` migration now strips only the imported store-credential lines and
  preserves operational config (`BAKLOG_SUPABASE_*`, `BAKLOG_ADMIN`, Polar org id,
  etc.), deleting `.env` only when nothing but credentials and comments remain.
  Previously the whole file was deleted after import, which could wipe a
  self-hoster's settings.

### Added

- `.github/CODEOWNERS` and an opt-in `.pre-commit-config.yaml` (ruff lint plus
  basic file hooks).

### Changed

- Release workflow now runs the Python and JS test suites before building, so a
  tag can never publish from a commit whose tests fail, and attaches a signed
  SPDX SBOM (in addition to the existing build-provenance attestation).

## [0.8.17] - 2026-06-15

### Added

- Tag-triggered immutable release workflow (`.github/workflows/release.yml`):
  pushing a `vX.Y.Z` tag builds the Windows bundle on a clean runner, verifies
  the tag matches `pyproject.toml`, attaches a SHA-256 and a signed
  build-provenance attestation, and publishes the GitHub Release.
- Contributor scaffolding: `CONTRIBUTING.md`, pull-request and issue templates,
  weekly Dependabot (pip / npm / github-actions), and an `.editorconfig`.

### Changed

- Reorganized the root Python modules into `clients/`, `fetchers/`, and
  `enrichers/` packages with package-qualified imports. No behavior change;
  verified end to end against a frozen build (all 27 fetchers dispatch).
- Refreshed the free-claims feeds and pruned expired approved giveaways.

### Security

- Legacy `.env` credentials are now deleted after import instead of being
  renamed to `.env.imported`, so no plaintext secrets are left on disk.

## [0.8.15] - 2026-06-14

### Added

- **Report bug** button in the header (next to Pro) for one-tap bug-bundle capture.
- Beta blind-spot hardening: warn when the frozen exe runs from a temp/zip-extract
  folder (`running_from_temp` in `/api/config` + boot banner); self-heal stale
  Windows login-autostart registry entries on boot; opt-in `GET /api/update-check`
  and kebab **Check for updates**; scrubbed `GET /api/diagnostics` + kebab **Copy
  diagnostics**; `STEAM_PRIVATE_PROFILE_HINT` when Steam returns 0 games with
  valid credentials (private Game details).

### Changed

- **Fetcher auto-refresh defaults off** — ITAD auto-refresh, claims auto-refresh, and
  auto-enrich new games now ship disabled in `js/prefs.js`; opt in from the fetcher
  health panel.
- **Marketing live-state reconciliation (Jun 2026)** — landing, deck, one-pagers,
  content-kit, and README aligned to code-grounded canonical copy: paid tier live
  ($5/mo · $50/yr via Polar); 300+ stats canonical; cloud sync, queued bulk
  refresh, deal/watchlist alerts, and premium palettes marked coming; credit-pack
  story removed; em dashes stripped from one-pagers and landing.
- Marketing: open-source (MIT) claim threaded through landing page (hero, trust,
  FAQ, footer, structured data) and README; canonical GitHub repo URL added to
  `shared/community.json`.
- **Audit remediation (2026-06-09)** — static path guards moved to
  `shared/server_static.py` (decode + casefold + realpath containment); app shell
  `/` resolves `index.html` on Python 3.13+; cover URLs routed through escaped
  `safeCoverAttrUrl` / `safeCoverCssUrl`; secrets master-key fallback hardened
  (DPAPI/keychain, narrow except); Amazon raw-claims scrub third-party codes;
  CDP `--remote-allow-origins` scoped; Epic OAuth callback always requires
  server-minted state; landing `report.js` / `subscribe.js` rate limits + body
  caps; API body limits and log redaction gaps closed; `findGameByKey` indexed;
  localStorage quota guards; pre-push leak-scan hook; README/PRIVACY hosted-surface
  copy reconciled.

### Fixed

- **Dashboard marquee stuck at two chips after hard reload** — boot’s second
  `scheduleDashboardRender` could cache-hit a sparse marquee built under stale
  `metricsDisabled` and re-poison metric keys from filtered chips. Mega-artifact
  fingerprint now includes `metricsDisabled`, cache stores pre-filter
  `marqueeMetricKeys`, and a corruption guard heals implausibly bloated disabled
  sets (`js/dashboard.js`, `js/metrics-rendered.js`).
- **App shell 404 with Supabase auth** — `GET /` returned 404 because Python
  3.13 `translate_path` no longer maps directory requests to `index.html`.
- **Flaky `cancel-in-flight` queue test** — suppressed run ids persisted in
  `sessionStorage` leaked across tests (`vi.resetModules()` re-hydrated them at
  module init), so `runBlocksQueueSlot()` could drop a still-active run and flake
  `isQueueFull()`. Tests now clear storage in `beforeEach`.
- **Vitest unhandled rejection** — `cancel-in-flight.test.js` now stubs
  `EventSource` for fetcher SSE subscribe paths.

## [0.8.0-beta.1] - 2026-06-11

First private Windows beta build candidate (`packaging/build_windows.ps1`).

### Fixed

- **Update-check repo slug** — `GET /api/update-check` now queries
  `Ogrods/BAKLOG` releases (was `Ogrods/steam-backlog`, which always 404'd).
  URL is derived from `shared/community.json` `github_repo`.
- **Pre-ship audit quick-wins** — mutating API routes normalize through
  `_api_path()`; `/api/diagnostics` refresh log tail redacted; per-request
  `load_dotenv` removed from `_handle_fetchers`; dead `PERSONAL_DIR`/`PERSONAL_FILE`
  globals removed.
- **`fetch_itad.py` auth contract** — invalid/revoked key mid-run →
  `mark_invalid("itad")` + exit 4 (not traceback + exit 1).
- **Epic Connections status** — checks `epic_session` secrets blob before
  `session.json` heuristic.
- **JS hygiene** — unused imports trimmed; null guards on kebab menu and
  bootstrap prefs DOM writes.
- **Tests** — `fetch_nintendo_wishlist.py` in auth-exit regression list;
  `library-universe` tests seed `itch_local` connected for itch gating.

## [0.7.0] - 2026-06-08

### Added

- **Beta ship hardening** — PyInstaller `BAKLOG.exe` is the recommended tester bundle: auto-opens the browser on start, pauses the console on fatal errors (frozen builds), ships `BETA-README.txt` + `Start BAKLOG.bat`, and emits a SHA-256 checksum for the release zip (`packaging/build_windows.ps1`).
- **`GET /api/config` runtime fields** — `version`, `frozen`, and `chromium_available` for bug bundles and Connections preflight.
- **Packaging drift test** — `tests/test_packaging_manifest.py` asserts every `fetchers/manifest.json` script appears in `packaging/baklog.spec` `hiddenimports`.

### Changed

- **Portable build script** — `scripts/build_installer.ps1` prefers `git archive` (tracked files only) and fails the build if `secrets.bin`, CDP session profiles, or `games_*.json` leak into output.
- **Connections preflight** — amber banner when Chrome/Edge is missing (`connBrowserWarn` + `chromium_available` from config).
- **Empty-library boot banner** — points testers to Connections instead of `fetch_games.py`.

### Fixed

- **PyInstaller fetcher imports** — `fetch_free_claims` and all five enrichers added to `hiddenimports` (auto-enrich no longer crashes frozen builds).
- **Private tracker leak** — `tracker.html` removed from `baklog.spec` and denied by `server.py` static gate.
- **Debug agent-log POSTs** — removed leftover `#region agent log` blocks from `js/fetcher-health.js` and `js/claimable.js`.
- **Frozen port reclaim** — `pid_is_python_server` now also matches a stuck `BAKLOG.exe` (not just `python`), so a second launch can reclaim an orphaned frozen instance on port 8765 (`shared/dev_server_pids.py`).
- **Read-only data dir** — `server.py` fails fast with a clear "move to a writable location / set `BAKLOG_DATA_DIR`" message instead of silent write failures when a frozen build runs from a read-only folder.
- **`fetch_games` test** — `fetch_games.py` imports `sys` so `test_fetch_games_network.py` can patch `argv` (was `AttributeError: module 'fetch_games' has no attribute 'sys'`).

### Changed

- **Deep sync gated behind paid tier** — removed the unapproved daily free-allowance/credits meter (`js/achievement-meter.js` deleted). The trophy popover **Deep sync** button (PSN/Xbox full achievement/trophy re-pull) now renders only when `isPro()` is true; free tier keeps cached completion % only. Landing FAQ, tier-compare table, and README aligned to "cached % only" vs "full re-pull".
- **Claim source badge reads "ITAD"** — the per-claim "via …" attribution badge for IsThereAnyDeal-sourced giveaways now shows the short **ITAD** label (`CLAIM_SOURCE_META.itad` in `js/claimable.js`), matching the abbreviation used elsewhere in the UI. The hover tooltip and source link are unchanged.
- **Auto-refresh stores older than 24h now defaults on** — the Connections pref `autoFetchStale24h` ships enabled (`js/prefs.js`); new installs quietly refresh one stale store per ~30 min while the app is open, and the toggle in `index.html` is checked by default. Still user-disablable. README and landing copy updated to match.
- **Bulk "Run stale" button hidden** — the fetcher-health bulk queue sweep conflicts with the no-queue free-tier philosophy, so the button is no longer rendered (`staleButtonHtml` is empty in `js/fetcher-health.js`). `runAllStale()` and its click handler stay intact (dormant) for a one-line re-enable. On-demand bulk refresh is repositioned as a planned paid-tier perk; landing page gains a "Paid tier (planned)" premium box and the FAQ lists the run-stale queue sweep. Single-store 24h auto-refresh stays free.

### Fixed

- **Agent debug instrumentation purged** — removed leftover Cursor debug-mode `fetch()` POSTs to dead local ingest ports (`127.0.0.1:7320`, `:7802`) and the `debug-3a594f.log` writer in `server.py` from `js/claimable.js`, `js/sponsored-deals.js`, `js/dashboard.js`, `js/dashboard-charts.js`, `js/dashboard-cards.js`, and `js/library-load.js`. These were firing on normal dashboard loads and spamming `ERR_CONNECTION_REFUSED`.
- **`/api/runs/cancel` profile scope** — when Supabase auth is on, cancel-all / force-reset now scopes to the signed-in user's profile via `_bind_request_user()` instead of the local `profiles/index.json` active id (which broke per-user isolation tests and could cancel another account's runs).
- **Pytest env isolation** — `tests/conftest.py` clears `BAKLOG_LOCAL_PROFILES`, `BAKLOG_PROFILE`, and `BAKLOG_PLAN` from dev `.env` so CI/local runs match the default-profile assumptions in auth and enricher tests.

### Added

- **Plan / entitlement (moat-preserving ads)** — `shared/entitlement.py` resolves `free` vs `pro` (env override → signed Supabase JWT claim → local `license.json` honor-system file). `GET /api/config` exposes `plan`; `js/auth-gate.js` `isPro()` gates the sponsored deal slot (`getEligibleSponsoredDeal` returns null for pro). Paid tier removes ads without reversing the local-first privacy moat; hosted feed coupling + Ed25519 offline license deferred.

### Fixed

- **Blacklist: Epic entitlement slugs** — internal Epic slugs that leak in as titles (single token, no spaces, joined by an underscore — e.g. `Fortnite_StWContent`, `Fortnite_Studio`) are dropped by the hardcoded _blacklist_ (`isJunkEntry` in `js/game-core.js`, mirrored by `_is_entitlement_slug` in `fetch_epic.py`). Real titles use spaces (`Aerial_Knight's Never Yield`) so they are unaffected. Terminology note: the **blacklist** is hardcoded non-games that are never shown; the **hidden list** is user-editable games restorable from the Hidden games panel (seeded by `js/hidden-defaults.js`). New filtering should pick a bucket — see the README "Blacklist vs hidden list" table.
- **`.gitignore` store JSON globs** — `games_*.json` and `games_wishlist_*.json` replace per-file enumeration so Humble, EA, and Nintendo-wishlist catalog files (and future stores) cannot be committed accidentally.
- **`gameId()` EA drift** — `js/game-core.js` now includes the `ea_id` fallback (aligned with `normalizeGame()` and the table-query worker).
- **Landing CSP** — waitlist handler moved to `landing/main.js`; JSON-LD externalized to `landing/structured-data.json`; Google Fonts load via `id="google-fonts"` (no inline script). Demo spotlight nav uses sibling buttons (no nested interactive controls).
- **Subscribe email sanitization** — `landing/api/subscribe.js` strips control characters before Resend `reply_to`.
- **`/api/runs/cancel?force=1` routing** — `server.py` matches the path without query string so force-reset works when auth is on.

### Changed

- **Marketing copy consistency** — landing page, content kit, investor deck, one-pager, README, and waitlist email aligned to shipped auto-fetch behavior (on-connect default on; 24h stale refresh default off; no background/cloud sync claims). Magic-moment numbers standardized to 0 → 2,000+ in ~90 seconds; fetcher panel described as 25 chips (12+8 stores + ITAD + enrichers).
- **Connections status pills (3 states)** — scrapped the client-side "Connecting…" animation. Pills now show only **Connected**, **Unverified**, or **Not connected** from server truth (`displayStatus()`); `expired` still drives Reconnect chip/banner but displays as "Not connected" on the card. Post-connect speed uses Epic callback `BroadcastChannel` + a 30s time-boxed fast poll (no fake in-flight state).

### Fixed

- **Virtual table scroll white flashes** — dark `html` / `#tableShell` / `.games-table` backgrounds so `contain: paint` repaints never expose the white canvas; virtual overscan raised from 10 to 20 rows to reduce blank gaps on fast flicks.
- **Connections rail crash** — fixed leftover `eff` reference in `buildRailItemHtml` after the three-state status refactor (`ReferenceError: eff is not defined` broke the Connections tab).
- **Connections status refresh errors** — failed `/api/auth/status` no longer wipes the provider list when cached data exists; messages distinguish sign-in required (401), server errors, and offline instead of always blaming `server.py`.
- **Audit hardening** — deduplicated Supabase bearer→profile binding (`_bind_request_user`); `cancel_all` / `force_reset` scoped to the signed-in profile when auth is on; [SECURITY.md](SECURITY.md) documents optional invite-only login.

### Added

- **Epic browser sign-in (redirect OAuth)** — `POST /api/auth/epic/oauth-url` returns an Epic login URL whose `redirectUrl` points back to the local `/oauth/epic/callback` with a single-use, profile-bound `state`; the callback exchanges the `authorizationCode` and connects Epic to the signed-in profile. Available as "Sign in with your browser instead" in the Epic Connections fallback drawer; the Playwright auto-capture flow remains the default.
- **Supabase invite-only sign-in** — optional account gate: full-screen login overlay, `GET /api/config`, JWT verification on `/api/*`, and one isolated `profiles/<user-id>/` data tree per invited user. Configure `BAKLOG_SUPABASE_URL` and `BAKLOG_SUPABASE_ANON_KEY` in `.env`. Local dev without Supabase: `BAKLOG_AUTH_DISABLED=1` in `.env`.
- **GOG Galaxy + itch butler local scan** — dual-source library fetchers mirror the Amazon launcher/web pattern. `gog_galaxy_client.py` reads `galaxy-2.0.db`; `itch_local_client.py` reads `butler.db`. `fetch_gog.py` / `fetch_itch.py` use `--source auto` (local first), union-merge per-source slices with drift guards, and shared filtering via `gog_filters.py` / `itch_game.py`. Fetcher-health treats a connected local sibling (`gog_galaxy`, `itch_local`) as satisfying GOG/itch credentials so reconnect chips and missing-key warnings do not fire when only the launcher DB is present.
- **Runaway-process / test-hang guard** — the dev server caps every fetcher run at `MAX_RUN_SECONDS` (override via `BAKLOG_MAX_RUN_SECONDS`) and kills past the cap with a clear log line; `popen_fetcher` launches under a Windows job object so the whole child tree dies with the parent; `RunManager.join_threads()` drains workers on shutdown (`shared/subprocess_guard.py`). Test side: `pytest-timeout` (60s, faulthandler 70s) plus a `tests/conftest.py` thread/subprocess leak detector that dumps stacks instead of letting CI hang.
- **`python -m auth expire <provider>`** — dev/test helper that marks a Connections provider Session expired (`mark_invalid`) so the dashboard Reconnect chip is reproducible without waiting for a real auth failure. `python -m auth expire --list` prints valid provider keys.
- **Library watch** — after a Steam purchase, BAKLOG can watch for a title to appear in `games_steam.json` (Steam’s API often lags the client). `js/library-watch.js` arms watches in profile-scoped `localStorage`, shows a waiting banner with “Run Steam fetch”, polls every 5 minutes while the tab is open, and alerts when the game lands (in-app banner + optional desktop notification). Pico Park is armed by default on boot.
- **Steam Store API retry** — `steam_client.py` retries transient connection errors and HTTP 429/5xx on app-details and review calls with backoff.
- **Epic wishlist via saved browser profile** — dropped `EPIC_STORE_COOKIE` Python replay (Cloudflare-bound). `fetch_epic_wishlist.py` reuses `cache/auth/profiles/epic_wishlist` headlessly, captures storefront GraphQL, writes `games_wishlist_epic.json`. Auth connect returns a profile marker; `--dump` saves `cache/epic/wishlist_dump.*`.
- **Humble in Steam enrichers** — `enrich_steam_reviews.py` and `enrich_cross_store_images.py` now process `games_humble.json`; reviews enricher uses `humble_steam_app_id` when present.
- **Humble Bundle library + wishlist** — new `humble` Connections provider (CDP browser profile at `cache/auth/profiles/humble`, one login for both fetchers). `fetch_humble.py` walks `/api/v1/user/order` + per-order detail, games-only by default (`--include-nongames` escape hatch), writes `games_humble.json`. `fetch_humble_wishlist.py` loads `humblebundle.com/store/wishlist`, parses `__NEXT_DATA__` + captured wishlist XHR, writes `games_wishlist_humble.json`. Manifest keys `humble` + `wishlistHumble`; `--dump` saves `cache/humble/*` for parser tuning.
- **Nintendo Store wishlist fetcher** — new `nintendo_wishlist` Connections provider (CDP browser profile at `cache/auth/profiles/nintendo_wishlist`, separate from the eShop `nintendo` library path). `fetch_nintendo_wishlist.py` loads `nintendo.com/us/wish-list/` headlessly, parses `__NEXT_DATA__` and captured wishlist JSON, writes `games_wishlist_nintendo.json`. Manifest key `wishlistNintendo`; `--dump` saves `cache/nintendo/wishlist_dump.*` for parser tuning.
- **Auto-fetch on connect + stale-store refresh** — Connections prefs: **Auto-fetch when a store connects** (default on) runs that provider's fetcher keys on disconnect/expired → connected transitions (not first boot); **Auto-refresh stores older than 24h** (default off) quietly refreshes one stale store per ~30 min while the app is open. See `js/fetcher-health.js` and `tests/auto-fetch.test.js`.
- **Chip-level auth-failure backoff** — when a fetcher run ends in an auth-ish failure (401/403, expired cookie/session, rejected sign-in) the chip cools down with an escalating window on consecutive failures (5m → 15m → 60m). While cooling down the chip is disabled, shows an `auth Nm` badge + tooltip, and is skipped by both auto-refresh and the bulk "Run stale" sweep — closing the request-flood path against a provider that needs reconnecting. The cooldown clears on the next successful run, when the timer expires, or the moment the mapped provider shows "connected" in Connections (so reconnecting never leaves a chip stuck). Persisted across reloads.
- **PSN trophy completion pill** — library rows with `trophy_progress` show a slim muted `🏆 N%` pill in the game-name meta line (no new column); wishlist rows omit it.
- **SECURITY.md threat model** — formal local-first security model: trust-boundary diagram, protected assets, the at-rest crypto (AES-256-GCM with an OS-keychain key; scrypt N=2¹⁴ for the optional master password and the portable bundle), and an explicit out-of-scope list (local malware, plaintext `.env`/cookie jars, the `.master_key` fallback, storefront ToS). Linked from README and PRIVACY.md. Marketing suite gains a "Nothing to breach" security campaign and a founder-truth line on why local install _is_ the security posture.
- **Library count 1UP** — after a fetch adds games, the library / wishlist count rolls over ~1s with floating green "+N" popups (Mario 1UP / scrolling-combat-text style). Popups anchor on the right edge of the number, spawn ~70ms apart (up to 10 per burst) so several climb at once, and the rolling number uses `tabular-nums` so digits don't shift sideways as it counts. Only fires on fetch-driven _increases_, not filters or cold boot. Cancels cleanly on tab switch, view change, or `prefers-reduced-motion`. Chained fetcher landings (Steam, then GOG, then PSN) keep prior popups climbing instead of cutting them off mid-flight. Surfaces: Dashboard hero number and Library / Wishlist summary chips. Demos for screen recordings: load `index.html?demo=count` (six fake stores landing) or `?demo=count-small` (five `+1` bursts), or run `baklogDemoLibraryCount()` / `baklogDemoLibraryCountSmall()` from the console.
- **Portable secrets bundle** — passphrase-encrypted export/import of all Connections credentials plus CDP browser profile dirs (`auth/bundle.py`, format version 1: magic `BAKLOGSB`, scrypt + AES-GCM). Dashboard: Connections ⋮ → Portable bundle… → Export / Import. API: `POST /api/auth/secrets/export` and `POST /api/auth/secrets/import`. CLI: `python -m auth export-bundle` / `import-bundle` (with `--dry-run`). Import snapshots existing profiles to `cache/auth/profiles_pre_import_<timestamp>/` before overwrite. See PRIVACY.md.
- **Opt-in bug report submit** — kebab **Report a bug…**, error toast **Send report**, and `?debug=1` overlay open a consent dialog with payload preview. Explicit click POSTs the sanitized bug bundle to `https://baklog.app/api/report` (Supabase log + Resend email). **Copy instead** remains clipboard-only. See PRIVACY.md.
- **Local-only bug bundle** — sticky error toast and `?debug=1` overlay gain a "Copy bug bundle" button that puts a sanitized JSON payload on the clipboard (app version, view, data version, table fingerprint, filter count, last render time, session + persisted error log). Persisted log is a rolling 200-entry localStorage ring at `baklog-error-log`. Nothing is sent automatically. Kebab menu adds "Report a bug…" for the same bundle without needing a live error. See PRIVACY.md.
- **BAKLOG branding** — product title, favicon, README tagline, header subtitle (“Cross-store backlog · local-only”).
- **Deal badges** — price-dropped-since-last-ITAD (↓), all-time vs 1-year historical low, owned-elsewhere on dashboard deal cards.
- **Library cross-store pill** — “also on GOG · …” when deduped copies exist on multiple stores.
- **Export top 20 backlog** — ⋯ menu copies a Markdown table to clipboard.
- **Nintendo fetch** — clearer reconnect hint when session cookie expires (9001-1620).
- **Installer** — `dist/baklog` output folder and `Start BAKLOG.bat`.
- **Connections tab** — unified sign-in for all stores: form fields for API keys (Steam, Xbox, itch, ITAD), headed Chrome/Edge sign-in via CDP for cookie/OAuth providers (GOG, PSN, Epic, Battle.net, Nintendo, Ubisoft), encrypted at rest via OS keychain + AES-GCM (`auth/` package).
- **Reconnect banner** when a fetcher fails auth (401/403) — links to Connections tab.
- **`scripts/build_installer.ps1`** — bundles app into `dist/baklog/` (target machine needs Chrome or Edge for Connections).
- **Tracker Notes tab** — `tracker.html` gains a Notes panel for ops/guardrail reference (e.g. BAKLOG_PROFILE auto-ignore); moved out of Triage.

### Fixed

- **Fetchers overwriting saved play data with zeros on re-fetch** — `merge_cached_row` now keeps any populated authoritative field when the fresh API row is empty (except pricing, which may legitimately drop to free). Play dates are monotonic (`last_played` keeps the newer ISO timestamp, `first_played` the earlier). Fixes PSN `first_played` / `trophy_progress` loss when title-stats do not match. `fetch_humble.py` now merges rows like other library fetchers instead of full-replacing enrichment each run.
- **Blank library/wishlist rows right after boot curtain** — `reloadGames()` fetches store JSON in parallel; `liftBootCurtain()` nudges layout after reveal so table cells paint on hard refresh (library, wishlist, itch).
- **Hard refresh on itch tab jumped to dashboard** — itch→dashboard redirect is fail-open until `authStatusLoaded()` and `dashboardDataReady`; one authoritative check after bootstrap instead of clobbering the saved view mid-load.
- **Fetcher log did not stick to bottom** — explicit tail-follow flag re-pins after panel resize; clears the empty-state placeholder on first line flush.
- **Chart.js load failure surfaced as unhandled rejection** — dashboard view-overlay path catches `ensureChartJs()` rejections so a transient script error does not open the error toast.
- **Header controls clickable during boot** — fetcher status pill and profile menu are non-interactive under `data-boot-loading` (pointer-events + keyboard guard).
- **PSN cross-gen playtime** — `title_stats` for PS4 and PS5 (same game, different `title_id`) are now summed by dedupe name so titles like Fortnite keep both platforms' hours (~2304h + ~168h) instead of whichever `np_title_id` the trophy row matched that day.
- **EA fetch exit 4 after reconnect** — Connect now persists the ea.com web-session `EA_BEARER_TOKEN` (probed via Juno GraphQL) alongside the browser profile, so fetch no longer depends on headless re-sniff alone. Shared `ea_session.py` handles capture (deals + home triggers, `context.on('request')`); `EaCaptureError` maps to exit 1 without `mark_invalid`; `--headed` / `--dump-debug` for diagnosis.
- **Nintendo fetch empty after reconnect** — GraphQL responses are queued in the CDP `response` handler and parsed on the main thread (avoids deadlocking `getResponseBody` on the reader thread). Connect now requires eShop session cookies plus a valid `/api/auth/session` idToken. Capture failures raise `NintendoCaptureError` (exit 1, no `mark_invalid`) with `--headed` / `--dump-debug` hints; true session expiry still uses exit 4.
- **Fetcher console reconnect duplicated log lines** — each log line now has a monotonic `seq`; SSE emits it as `id:` and honors `?since=` / `Last-Event-ID` on replay. The client tracks `lastSeqByRunId` (sessionStorage) and resumes without re-appending the backlog after reload or stream drop.
- **Stale fetcher chips after missed `done` events** — `syncFromServer` reconciles `runStateByKey` against the server snapshot so chips and panel chrome cannot stay `running`/`queued` when the run already finished.
- **Cancel button double-submit** — disabled with a "Cancelling…" label while `cancelInFlightRuns` is in flight.
- **Run `line_count` under-reported past 25k lines** — `to_summary()` uses a dedicated `_total_lines` counter (deque still caps in-memory replay).
- **Nintendo eShop fetch rewired to browser GraphQL** — Nintendo retired the legacy REST endpoint (`/api/my/transactions` now returns 404 HTML), which the old client misread as a bad cookie and force-expired the Connections chip. `nintendo_client.py` now drives the saved CDP profile (`cache/auth/profiles/nintendo`) headlessly, intercepts the `TransactionsClientRootClient` Savanna GraphQL responses, paginates via the on-page numeric buttons, and maps rows to the legacy shape. `NintendoEndpointError` classifies 404/HTML as "endpoint moved" (exit 1, no `mark_invalid`); cookie-only with no saved profile raises a helpful reconnect error. `fetch_nintendo.py` passes `profile_dir("nintendo")`.
- **Fetcher console froze during large refreshes** — run-log lines now buffer and flush on `requestAnimationFrame` (`appendLine`/`flushLines`/`flushLinesNow` in `js/fetcher-health.js`) instead of a synchronous DOM append per SSE line; `clearLog` resets the buffer.
- **Run-log panel title/badge mismatch** — `syncLogPanelChrome` keeps the panel title and status badge aligned with real server state (no more "Running: Covers" under a "queued · launching" badge); queue position reads "2 of 2" (`activeCount + idx + 1`) instead of a confusing "1 of 2".
- **Co-op tag enrichment force-killed on silent stretches** — `enrich_steam_tags.py` prints a heartbeat every 25 Steam lookups so long quiet phases (e.g. Epic) aren't killed by the 180s server stall watchdog.
- **EA fetch argparse crash** — `fetch_ea.py` no longer registers `--allow-drift` twice (duplicate of `add_allow_empty_arg`), which prevented the EA dashboard chip and CLI from starting.
- **Humble fetch rejected `--skip-hltb`** — `fetch_humble.py` accepts the flag (no-op; HLTB stays off unless `--hltb`) so the manifest, `refresh.ps1`, and connection-matrix test commands match the script.
- **Fetcher cancel no longer leaves a ghost queue slot** — cancel waits for the server to finish before clearing chip state; suppressed runs are not hidden until terminal; duplicate submits while a run is still dying on `_active` are rejected; 409 responses re-sync the queue UI.
- **Profile menu vs BAKLOG_PROFILE in server shell** — `server.py` drops `BAKLOG_PROFILE` from the dev-server process at import so `profiles/index.json` and the header menu always own the active profile; startup prints a NOTE if the var was set. Per-run fetchers still pin profile via `subprocess_env_for_profile()`. CLI one-off fetchers in a separate shell are unchanged.
- **Multi-tab personal.json cross-write** — saves stamp the tab's bound profile id; server rejects mismatches (409) so a background tab cannot overwrite another profile's `personal.json`. Unload `sendBeacon` now reaches `POST /api/personal` (previously 404).
- **Delete profile no longer races in-flight runs** — DELETE is refused (409) while a fetch is running or queued for that profile. Switching profiles cancels runs and waits up to `SWITCH_CANCEL_WAIT_SEC` before rebinding paths.
- **Amazon launcher + web union-merge** — `fetch_amazon.py` no longer drops launcher-only titles when run with `--source web` (or vice versa). Each run refreshes only its source slice, keeps the other slice, and collapses cross-source duplicates by ASIN then name (launcher preferred). Drift guard is per-source slice, not whole-file count.
- **Steam fetch survives Store blips** — `fetch_games.py` reuses cached catalog rows when the Store API fails mid-run (playtime still refreshed from GetOwnedGames); missing-credentials message points to Connections instead of `.env`.
- **Library watch “found” banner** — no longer hidden immediately after a watched game appears in the Steam catalog.
- **Run queue can't wedge on a stubborn process** — the worker no longer blocks on `proc.wait()` forever. On cancel it re-issues the kill (Windows AppX Python can survive the first `taskkill`) and finalizes after a bounded `TERMINATE_GRACE_SEC` wait, logging and abandoning a lingering PID so the next queued run always advances.
- **Scatter chart pop-in on large libraries** — the HLTB-vs-rating scatter no longer appears in a single frame. Points animate in on their own (rise from the x-axis + pop from radius 0) at any library size, while the grid and axes stay still. Per-point color interpolation (the original chug source) remains off. Tab revisit replays the same points-only entrance.

### Changed

- **Fetcher progress heartbeats** — long pulls now emit consistent `[i/total] (NN%) phase` lines during previously-silent capture/batch steps (PSN library collect, GOG web catalog, itch owned-keys, Epic catalog pool, ITAD price batches, EA session/playtimes, Nintendo transactions, headless wishlist captures) and from enrichers, so the run console shows real progress instead of going quiet.
- **User-facing copy** — em dashes in UI strings replaced with `-` (empty-state placeholders, tooltips, toasts); code comments unchanged.
- **Dashboard spotlight portrait covers** — portrait art uses `object-fit: cover` again instead of letterboxed contain.
- **Fetcher log layout** — run log opens beside the fetcher health card (2/3 + 1/3 columns) instead of below, keeping the dashboard hero and combat-text count visible; console font 1px smaller; narrow viewports stack log under health.
- **Fetcher health hints** — missing-env warnings in the run log and Steam fetch scripts use plain “open Connections” guidance (`STEAM_CREDENTIALS_HINT` in `fetchers/_base.py`).
- **Connection matrix verification steps** — tracker text matches real behavior: Disconnect → Connect chip + blocked run; Reconnect → `python -m auth expire <provider>`; ITAD scope and HLTB flag wording corrected; EA session TTL aligned to registry (~30 days).
- **Connection matrix copy** — `tracker.html` testing steps rewritten in plain language (glossary for Reconnect, login vs setup errors, empty-result safety) and corrected to match the actual Connections controls: most cards expose only Connect/Disconnect/Reconnect (no editable cookie field), so the Reconnect test now uses the Disconnect button; only itch.io, ITAD, and Xbox have a key field to enter a wrong value.
- **Connections browser driver** — replaced Playwright with a lightweight Chrome DevTools Protocol (CDP) layer that launches the user's installed **Google Chrome** or **Microsoft Edge** (`auth/cdp_browser.py`). No `playwright install chromium` step; install is `pip install -r requirements.txt` only. Set `BAKLOG_CHROME_PATH` to override the browser executable.
- **Dashboard spotlight categories** — six new rotating hero eyebrows: On sale now (ITAD/Steam deal via `getDealInfo`), New release (last 12 months), Co-op campaign (`coop_online`, excludes `live`/`skip`), Couch co-op (`coop_local`), Long haul (HLTB ≥40h), Weekend-sized (8–15h). First-match priority places time-sensitive and co-op picks above the rating ladder.
- **Dashboard chart animation performance** — scatter no longer animates per-point colors; libraries over 200 points paint instantly; hover is rAF-throttled with spatial-hash hit tests (O(n) layout); line releases chart uses a shorter entrance; large scatter skips replay on tab revisit. CSS: huge-deal pulse uses opacity instead of filter; extended `prefers-reduced-motion` for fetcher/deal/scatter pulses.
- **Accessibility audit (bs_a11y)** — Lighthouse-aligned axe-core gate in CI (`tests/a11y/index-axe.test.js`); skip-to-main link + `<main id="main">`; focus trap/Escape on filter drawer, Connections popover, and modals; `aria-current` view tabs; co-op filter radiogroup pattern; contrast bump (`text-slate-500` → `text-slate-400` on slate-800); global `:focus-visible` outline.
- Fetch scripts read credentials from encrypted store first, then `.env` fallback (`auth.resolve_env`).

### Added (fetcher observability)

- **Fetcher observability hardening** — shared progress helpers (`fetchers/_progress.py`), start/end timing footers on all fetch/enrich scripts, heartbeats during long silent phases (HLTB cache skips, itch pagination, ITAD lookup, cover enrichment thread pool).
- **Server stall watchdog** — `server.py` emits `[server] no output for Ns — still running` when a subprocess is quiet for 30s (repeats every 60s).
- **`--allow-empty` flag** on GOG/Epic wishlist, Steam wishlist, Xbox, Epic library, GOG library, Steam library, PSN library, and ITAD fetchers — default refuses to overwrite JSON when zero items are returned (exit 2).
- **Reviews `--retry-misses`** — Shift+click on the Reviews chip re-attempts rows cached as no Steam app match (parity with HLTB/Covers).
- **Manifest `requires`** for Steam library, WL Steam, ITAD, and Reviews chips (missing-env warnings in Fetcher health).

### Changed

- HTTP failures in GOG wishlist product/price fetch, Steam cover search, Steam review search, and Ubisoft catalog batches now log status + URL instead of failing silently.
- HLTB enricher heartbeats during cached-miss skips as well as network lookups.

## [0.6.0] - 2026-05-30

### Added

- **`server.py` dev server** — replaces `python -m http.server` as the recommended
  way to run the dashboard on http://localhost:8765. Serves static files and
  exposes a small API: `POST /api/run/<key>` queues a fetcher, `GET
/api/stream/<run_id>` streams stdout/stderr over SSE, `GET/PUT
/api/personal` reads/writes `data/personal.json`. Runs are serialized through
  a single-worker queue; fetcher argv is whitelisted server-side.
- **Fetcher health row (dashboard)** — compact chip strip for all 25 fetchers
  (12 library + 8 wishlist + ITAD + 4 enrichers) with freshness coloring, entry
  counts, and an "Only stale / missing" toggle. When `server.py` is running,
  chips become buttons that enqueue the matching fetch script and open a live
  log panel below the row.
- **Server-backed personal data** — statuses, notes, priorities, tags, UI
  prefs, and manually-added games persist to `data/personal.json` (atomic
  writes + rolling backups in `data/personal_backups/`). Browser
  `localStorage` remains a hydration cache; server wins on boot. One-time
  migration banner offers to upload existing localStorage data when the server
  file is empty.
- **Filter drawer keyboard shortcuts footer** — always-visible two-row hint
  (`/` search, arrows, Enter, Esc, library status keys, priority, Space select)
  pinned to the bottom of the filter drawer.
- **Dashboard chart polish** — status/review donut palette tuned (backlog red,
  playing yellow, unfinished orange, finished green; Unreviewed grey); Top
  genres and Backlog hours by store unified (sorted bars, rounded ends, end
  labels, inline backlog legend); Releases by year switched to area chart with
  3-year rolling average and era bands; HLTB vs Steam rating scatter uses
  amber-to-emerald rating gradient; KPI strip adds Wishlist count and fits nine
  tiles on one row at xl widths.
- **Co-op spotlight (dashboard)** — replaced the old "Personal tags" bar chart
  with a full-width Co-op spotlight card laid out as a head-to-head versus:
  Online co-op on the left (blue-tinted side panel, blue-gradient hover) and
  Couch co-op on the right (emerald-tinted side panel, emerald-gradient
  hover), with a thin central unifier strip that shows Total co-op and Both
  flavors stats. Each side panel surfaces its own big count, Backlog /
  Finished / Avg HLTB numbers, and a three-row "Top unplayed picks" list
  (cover thumb, name, Steam rating %), all sorted by review score. The
  whole side panel is clickable (`role="button"` + Enter/Space keyboard
  support) to drill into the library with the matching co-op filter; the
  pick rows short-circuit the side click and focus the individual game
  instead. Empty-state copy guides the user back to `fetch_games.py` if no
  co-op flags are detected. The `dashDrillTag` helper and `chartTagsBar`
  block are gone (personal tags are still filterable via the drawer, just
  no longer charted on the dashboard).
- **Per-view sort persistence** — Library, Wishlist, and itch.io each now
  remember their last-used column sort across reloads. New `prefs.viewSorts`
  object stores `{ key, dir }` per view; the column header click handler
  persists it via a new `persistCurrentSort()` helper, and both
  `bootstrap()` and `switchView()` restore the right sort on entry through
  `applySavedSortForView()`. Also fixes a pre-existing cross-contamination
  bug: sorting Library by `hltb_main_hours` and then hopping to Wishlist no
  longer leaves Library stuck on `deal_price` when you come back. The old
  one-shot `wishlistSortVersion` migration is gone — wishlist's "cheapest
  first" preference is now just the default value of `viewSorts.wishlist`
  (`deal_price` asc), overrideable by any column click.
- **Co-op signal (Steam)** — `fetch_games.py` and `fetch_wishlist.py` now parse
  Steam's `categories` array into structured `coop_online` and `coop_local`
  booleans on every row. "Online Co-op" and "LAN Co-op" set `coop_online`;
  "Shared/Split Screen Co-op" sets `coop_local`. The bare "Co-op" category is
  intentionally ignored because the flavor is unknown. The category cap was
  also raised from `[:8]` to `[:16]` so co-op tags can't be silently truncated
  when a game ships with a lot of leading achievement/cloud-save flags.
  Existing JSON files (`games_steam.json`, `games_wishlist.json`) were
  backfilled in-place from the data already present in the `tags` array, so no
  refetch is required to see the new pills.
- **Co-op row pills** — the table title cell now renders a blue `ONLINE`
  pill and/or an emerald `COUCH` pill (right after the EA pill) whenever the
  matching co-op flag is set, mirroring the visual weight of the existing
  Early Access pill.
- **Co-op filter toggles** — the filter drawer gained a Co-op section with
  two checkboxes ("Online co-op", "Couch co-op"). Each acts as an AND filter
  (check both to require games that support _both_ flavors), produces a
  matching active-filter pill ("Online co-op" / "Couch co-op"), and is
  cleared by both the per-pill × button and the Clear-all sweep. Filters
  feed into the same `table-query.js` worker pipeline as the rest of the
  drawer so the virtual table stays responsive.
- **Early Access filter toggle** — new "Early Access only" checkbox in the
  filter drawer (with an inline `EA` pill so its function is obvious). Hides
  every non-EA game across Library, Wishlist, and itch.io. Adds a matching
  active filter pill ("Early Access only") that the Clear-all sweep and the
  per-pill × button both reset. Detection reuses the same `isEarlyAccess`
  helper that drives the cover ribbon and table pill — now exported from
  `table-query.js` so the worker thread can use it too (the duplicate copy in
  `app.js` was removed to prevent drift).
- **Wishlist source filter chips** — the filter drawer now shows an "All ·
  Steam · GOG · Epic" chip row whenever the Wishlist tab is active (mirroring
  the Library tab's Store chips). Picking a chip filters the wishlist table
  by `wishlist_store`, adds a "Wishlist source: …" pill to the active filter
  bar, and persists across reloads via the `wishlistStoreFilter` pref. Manual
  wishlist entries still appear under "All".
- **Early Access badge** — games tagged "Early Access" (e.g. _Hyper Light
  Breaker_, _Slay the Spire 2_) now wear a Steam-style amber ribbon across the
  bottom of their cover art on the dashboard pick cards, deal hero card, and
  wishlist deal cards, plus a small `EA` pill next to the title in the main
  table. Detection is data-driven: any genre/tag containing "early access" or
  an explicit `early_access: true` flag triggers the badge — no extra fetch
  pass required.
- **Epic Games Store wishlist** fetcher (`fetch_epic_wishlist.py`) — uses the
  storefront session cookie (`EPIC_STORE_COOKIE` in `.env`) to query
  `www.epicgames.com/graphql`. Required because Epic discontinued
  `graphql.epicgames.com` and the launcher OAuth bearer can't reach the
  storefront. Results merge into the dashboard Wishlist tab and deal radar
  alongside Steam + GOG entries.
- `epic_client.EpicStoreClient` — cookie-based storefront GraphQL client.

### Changed

- **Dashboard `Top rated unplayed` and `Quick wins` rows are now clickable.**
  Each row in those two list cards is rendered as a button that calls
  `focusGame()` — clicking a game flips you to the Library tab, scrolls the
  matching row to the center of the table, and highlights it (same plumbing
  used by the deal hero and steals list).
- **Top deal card got a hero treatment.** The "Today's top deal" cover jumped
  from 52×78 to 92×138, the name now wraps to two lines instead of truncating,
  the price font is bumped, and a stat strip below the badges shows review%
  and HLTB main hours as pills with genres as plain text on a second line.
- **Wishlist deal cards fill their grid row.** All three dashboard deal cards
  now stretch to match the tallest column (driven by the steals list). The top
  deal meta column distributes name/price, badges, and stats top→middle→bottom;
  the sale scoreboard pins its cut-distribution bar to the card floor; the
  steals footer anchors to the bottom — so short and tall rows both look
  balanced instead of leaving dead space or crowded pill stacks.
- **Sale scoreboard stats are larger** and now include a **cut distribution**
  strip beneath the numbers: a horizontal stacked bar splitting wishlist sale
  items into Light (<25%) · Medium (25-49%) · Deep (50-74%) · Huge (75%+),
  with a labelled legend underneath showing each bucket's count. Lets you see
  at a glance whether your wishlist is full of mild sales or deep ones.
- **Wishlist deal cards revamped** — the dashboard's two scoreboard cards next
  to "Today's top deal" got real upgrades:
  - **Saved by waiting → Sale scoreboard.** The hypothetical "$70 you'd save
    if you bought everything" dollar figure was replaced by three actionable
    stats: `On sale 8 / 30`, `Avg cut -25%`, `Best cut -75%` (with the
    leading game's name as a caption). Click still drills to the
    on-sale-only wishlist view.
  - **Steals waiting → mini-list.** The big "4" + three thumbs were replaced
    with up to six clickable rows (cover · name · ★ if historical low · cut%
    · price). Each row jumps straight to that wishlist entry; the footer
    `+N more · view all →` still applies the steals filter (50%+ off or
    historical low, 80%+ rated).
- Wishlist row/pick badges now show the plain source-store letter (S/G/E/…)
  instead of a stacked `W*` glyph. The tooltip still reads "Wishlist · STORE".
- Dashboard itch.io recap pie chart now reflects the stats shown (rated games,
  unrated games, non-game items) instead of a personal-status breakdown.
- Header meta strip now consolidates wishlist counts into one entry
  (`Wishlist 30 (S 29 · G 0 · E 1)`) instead of three separate entries —
  scales as more stores are added.
- `state.libraryMeta` initial keys now cover every store (xbox, battlenet,
  ubisoft, wishlistGog, wishlistEpic, itad, hltb) for consistency.
- **Default local URL** — README and stack table now recommend
  `python server.py` → http://localhost:8765; plain `http.server` documented
  as read-only fallback.
- **`enrich_hltb.py`** — writes `fetched_at` into `cache/hltb_map.json` on
  save; dashboard HLTB fetcher-health chip falls back to the file's HTTP
  `Last-Modified` when the field is absent.

### Fixed

- **Bulk selection now works on Wishlist + itch.io tabs.** Previously the
  row-select checkboxes were rendered only when `activeView === "library"`
  and the bulk action bar refused to open elsewhere, so the column-header
  "select all visible" checkbox effectively no-op'd on those tabs. The per-row
  checkbox is now rendered in all table views and the bulk bar opens
  whenever there's at least one selection (any non-dashboard view).
- **Bulk status buttons now match the active tab.** The bottom bulk bar
  previously always showed all seven library statuses (Playing, Unfinished,
  Live service, …) even on Wishlist, where row dropdowns only offer Watching /
  Want it / Pass / Bought. Status buttons are rendered per view from shared
  label maps (`STATUS_LABELS` for Library + itch.io, `WISHLIST_STATUS_LABELS`
  for Wishlist) so bulk-set values always align with what each row can display.
- **"Select all visible" now visually checks every row.** The select-all and
  bulk-clear handlers updated `state.selectedKeys` but `renderTable()`
  short-circuited on the unchanged fingerprint, so the per-row boxes never
  re-painted. Each selection-mutation site (`selectAllVisible`, `bulkClear`,
  `bulkSetStatus`, `bulkSetPriority`) now calls `invalidateTableCache()`
  before re-rendering, so the table redraws with the new checkbox state.
- **HLTB enrichment now covers Xbox, Battle.net, Ubisoft, and Nintendo.**
  `enrich_hltb.py`'s `STORE_FILES` list was stale and silently skipped those
  four `games_*.json` files, leaving `hltb_main_hours` null on every entry.
  The Dashboard "Backlog hours by store" chart consequently showed empty bars
  for those stores. Added them to the loop so a single
  `python enrich_hltb.py` pass now backfills hours for all stores.
- **Dashboard wishlist cards no longer surface "fake" historical lows.**
  Newly released wishlist games whose price has never dropped were appearing
  in "Today's top deal" and "Steals waiting" because ITAD/Steam still reports
  `is_historical_low: true` for any never-discounted current price (e.g.
  _Mina the Hollower_, _MOUSE: P.I. For Hire_). `isStealDeal` and
  `wishlistGamesWithDeals` now require `cut > 0` first, so the dashboard only
  shows games that are genuinely on sale. The full wishlist tab still keeps
  the historical-low badge for those entries — it's just no longer flagged as
  a steal on the dashboard.
- **Fetcher SSE log panel on Windows** — `ConnectionAbortedError` when the
  browser closes an EventSource is handled gracefully; client reconnects to
  active/queued runs via `/api/runs` instead of showing a blank log.
- **Dashboard loading overlay** — `.dash-card { display: flex }` no longer
  overrides Tailwind `.hidden` on `#dashboardLoading`.
- **KPI row wrap** — nine KPI tiles stay on one row at xl (`xl:grid-cols-9`).

### Removed

- **Metacritic score** column, schema field (`metacritic_score`), and Steam
  `appdetails.metacritic` ingestion. Only Steam provided values, coverage was
  sparse (~10% of the Steam library; 0% of every other store), and the field
  doubled as a misleading signal next to Steam's own review %. Steam review %
  is now the single source of truth for rating. Existing
  `metacritic_score` fields are stripped from `games_*.json` on next fetch and
  the dashboard ignores any cached values.

## [0.5.1] - 2026-05-29

### Added

- Virtual scrolling for large tables (80+ rows): only visible rows are painted
- Web Worker filter/sort for libraries with 500+ games
- Shared row `<select>` templates and memoized `getPersonal()` lookups

### Changed

- `#tableWrap` is vertically scrollable with sticky header; compact `.row-ctl` selects
- Dashboard chart timers cancelled when leaving the dashboard tab (avoids stray renders)

## [0.5.0] - 2026-05-29

### Added

- **Phase 0 refactor:** `js/state.js` + `js/app.js` (ESM); dashboard logic moved out of inline `<script>`
- `shared/json_util.py` — strips null enrichment stubs when writing `games_*.json`
- `fetchers/_base.py` — shared fetcher helpers (stdout, HLTB/dry-run args, cache merge, JSON write)
- `enrichers` package — `python -m enrichers hltb|steam-reviews|cross-store-images`
- `pyproject.toml` + `tests/` (pytest for JSON slim + dedup name normalization)
- `tools/split_index_js.py` — re-extract script from HTML if needed

### Changed

- `fetch_itch.py` uses `fetchers._base` and slim JSON output

## [0.4.0] - 2026-05-29

### Added

- **Dashboard tab** (default view): Chart.js analytics with store/status/review donuts, genre and tag bars, backlog-hours-by-store stacked bar, HLTB histogram, releases timeline, HLTB-vs-rating scatter (log x-axis), wishlist deal stats, top-rated unplayed and quick-wins lists, itch.io recap card
- Per-view table render cache: instant tab switching when filters/sort/data unchanged
- `formatNum()` helper: comma-separates values with 5+ digits (KPIs, summary chips)
- PSN `psn_platforms` field; frontend `NON_GENRE_TOKENS` blocklist so platform labels never appear in genre charts
- itch.io fetcher merge preservation (`FETCHER_AUTHORITATIVE`, `_merge_cached_row`) and `--dry-run` flag

### Changed

- Score column toggle uses CSS class flip (`.table-hide-score`) instead of full table rerender
- Untouched games count as **Backlog** in status chips and dashboard donuts (removed misleading "No status" slice)
- HLTB histogram bars shade green→red by bucket; backlog-hours bars use store brand colors with bright cyan **Playing** segment
- itch.io recap moved into the 3-list row beside Quick wins; "Recently completed" card removed
- Dashboard legend labels use white text; custom backlog-hours legend uses `fontColor`
- `fetch_psn.py`: platforms stored in `psn_platforms`, not `genres`
- `fetch_games.py` writes only `games_steam.json` (dropped legacy `games.json` dual-write)
- File picker menu label: **Load Steam JSON…**
- Tailwind rebuilt with responsive variants (`md:`, `sm:`, `xl:`); removed dashboard `.dash-grid` workaround CSS
- Table render uses single `innerHTML` batch + delegated row-click handler

### Removed

- `enrich_steam_images.py` (superseded by `enrich_cross_store_images.py`)
- `patch_store_urls.py` (one-shot URL fix, complete)
- Legacy `games.json` auto-fetch fallback in dashboard

## [0.3.1] - 2026-05-29

### Added

- Epic Games library fetcher (`fetch_epic.py`, `epic_client.py`)
- Amazon Prime Gaming fetcher (`fetch_amazon.py`, `amazon_client.py`) via local SQLite
- Xbox / Game Pass / Microsoft Store fetcher (`fetch_xbox.py`, `xbox_client.py`) via OpenXBL
- Battle.net fetcher (`fetch_battlenet.py`, `battlenet_client.py`) via unofficial cookie scrape
- Ubisoft Connect fetcher (`fetch_ubisoft.py`, `ubisoft_client.py`) via unofficial API headers
- Nintendo Switch fetcher (`fetch_nintendo.py`, `nintendo_client.py`) via eShop transactions (~2yr history; older/cartridge = manual Add Game)
- itch.io quarantine tab: `itchGames` array separate from `allGames`; Top Rated picks only; summary chip shows game count vs total keys
- itch.io non-game filter pill ("Hide tools, soundtracks, etc.") default-on; fetcher imports all owned keys
- Live service status in row dropdown, bulk toolbar, sidebar filter, and keyboard shortcut (`L`)
- A–Z jump nav pinned to right edge (`#` bucket for non-letter titles); dims unused letters
- Status breakdown chips in Library and itch.io summary rows (click to filter by status)
- Wishlist Deals tab sorts by post-sale price ascending (cheapest first)
- Deal discount badge styling tiers: ≥50% gradient glow, ≥75% animated gradient
- `enrich_steam_reviews.py --stores itch` backfills Steam review % on itch.io game-class rows
- `enrich_hltb.py` backfill script for any `games_*.json` row missing HLTB hours

### Changed

- Top-stats itch.io chip on Library tab shows videogame count only (not TTRPG/tools total)
- `refresh.ps1` clears log before run, includes itch Steam-review enrich step
- `.gitignore` covers Xbox, Battle.net, Nintendo, Ubisoft, GOG wishlist JSON outputs
- README documents all 11 data sources and enrichment scripts

### Added (earlier unreleased)

- Wishlist becomes a deal radar: dedicated drawer section with On sale only, Historical low only, Hide already-owned (cross-store), Min discount %, and Max price filters
- Default sort on first wishlist visit is Discount % desc, plus a deal-stat row count (e.g. "12 on sale, 3 at historical low")
- New "Wishlist Deals" Picks tab ranks wishlist items by deal score (discount + historical-low bonus + rating bonus, owned-elsewhere penalty); clicking a card switches view and focuses the row
- "+ Add game" modal grew an "Add to Wishlist" mode with optional price, discount %, and store URL fields, persisted via `manualGames` with a `wishlist: true` flag
- GOG wishlist fetcher (`fetch_gog_wishlist.py` → `games_wishlist_gog.json`) using the existing `GOG_AL` cookie; entries merge into the Wishlist tab with a GOG-tinted "WG" badge
- Wishlist row badges now indicate the target storefront (S/G/E/P/A/N/X/I/M)
- Wishlist polish: ITAD-aware Price sort, deal-aware CSV export, view-specific summary pills, library-only filter drawer sections, wishlist Tracking status column, Pick for me prefers on-sale items, manual discount-only entries pass max-price filter
- PlayStation library fetcher (`fetch_psn.py`, `psn_client.py`) using NPSSO token auth via `psnawp`
- PSN store filter chip, badge, and summary counts in the dashboard
- Trophy progress and platform tags on PSN rows
- itch.io owned-games fetcher (`fetch_itch.py`, `itch_client.py`) + dashboard chip/badge
- Slim toolbar with filter drawer, active filter pills, and kebab menu for data actions
- Personal free-form tags per game with filter chips, bulk tag add, picks integration, CSV export
- Bulk row selection with status/priority bar; cleanup mode filter; keyboard shortcuts
- Steam wishlist tab (`fetch_wishlist.py` → `games_wishlist.json`) with “already owned” hints
- IsThereAnyDeal prices (`fetch_itad.py`, `itad_client.py` → `itad_prices.json`) in Price column
- Cross-store cover backfill (`enrich_cross_store_images.py`) via Steam store search

## [0.3.0] - 2026-05-28

### Added

- GOG library fetcher (`fetch_gog.py`, `gog_client.py`) using session cookie auth
- Multi-store dashboard: load `games_steam.json` + `games_gog.json`, store filter chips, store badges
- Namespaced personal data keys (`steam:<id>` / `gog:<id>`) with automatic migration from v0.2

### Changed

- Steam fetcher writes `games_steam.json` and adds `store` / `id` fields on every game row
- Dashboard title and summary pills show per-store counts

## [0.2.0] - 2026-05-27

### Added

- Compact top layout with tabbed Picks panel (Top Rated, Next Up, Quick Wins, Hidden Gems)
- Pick-for-me randomizer, reload button, multi-select genre filters, and score column toggle
- Priority Score sorting, hidden-gem badge, status row colors, and persistent multi-row expansion
- Inline HLTB main-hour override and compact Main/Extra/Completionist display
- Price/discount support in store JSON and Price column in the dashboard
- Weekly automation helper script (`refresh.ps1`) and updated README docs

## [0.1.0] - 2026-05-27

### Added

- Python fetcher for Steam library (owned games, store metadata, review scores)
- HowLongToBeat integration for game length estimates
- Local HTML dashboard with sort, filter, status, notes, and priority
- On-disk API cache for faster re-runs
- GitHub repo and local-only workflow (no hosting)
