# Test report (build of 2026-12-08)

All tests run real code end to end: a real SQLite database, real HTTP requests to a local test website that has a `robots.txt`, real CSV files, and the real GUI. Run them yourself with `.venv\Scripts\python -m unittest discover -s tests -v`.

**Result: 29 of 29 automated tests pass, and the GUI smoke test passes. The frozen (.exe-style) build also starts and creates its data folder.**

## What the checks prove

| Your requirement | How it was checked | Result |
|---|---|---|
| Search button actually searches and imports | `gui_smoke.py` clicks the real SEARCH button under a virtual display. Three sources run (a DBPR-format file downloaded over HTTP, a brokerage website crawl, and a provider CSV), giving 9 prospects. | Pass |
| Names and phones are correctly matched | Maria Gonzalez's cell number from her roster card merges onto her DBPR license record. Raj Patel's number from schema.org data matches his record. | Pass |
| Shared office lines don't qualify anyone | (305) 555-2000 appears for two agents, is flagged as shared, and the agent whose only number it is stays on Discovery. | Pass |
| Ambiguous same-name people aren't merged | Two "Anna Lee" licensees in one ZIP stay separate. A website phone for "Anna Lee" isn't attached to either of them. | Pass |
| Duplicates are removed | A duplicate row in the license file is logged as "duplicate within batch". A re-run creates 0 new records. The same person found in 3 sources becomes 1 record with 3 provenance entries. | Pass |
| Missing phones are rejected from the qualified export | Priya Shah (no phone) and Sam Lee (malformed "555-12") are absent from the Qualified CSV. | Pass |
| Malformed phones | "555-12", "(000) 123-4567", 555-01xx fictional numbers and repeated digits are rejected, with the reason recorded. | Pass |
| Phones are never invented | A record with no phone gets 0 phone rows. | Pass |
| robots.txt is respected | A page under `/private/` (disallowed in robots.txt) is never fetched. | Pass |
| Fax numbers are dropped | Numbers labeled "Fax" are never stored. | Pass |
| Text-Ready gate | Linda Nguyen has documented consent. She is **not** text-ready until a DNC list is imported, and becomes text-ready after it. Derek Holt is on the DNC list, so he's excluded. Opting Linda out removes her from every export. | Pass |
| Scores are explained | Each point has a written reason (shown in the app's detail pane). | Pass |
| CSVs open in Excel | Exact OnlySales column order, UTF-8 BOM, CRLF line endings, 10-digit phones, one row per phone. | Pass (format checked; not opened in a real Excel) |
| Only textable numbers qualify | A number with no Cell/Mobile label and no carrier check stays on Discovery. A carrier result of \"mobile\" moves it to Qualified; \"landline\" keeps it out. Every row in the Qualified CSV has Phone Type = mobile. | Pass |
| Auto-update | Against a fake GitHub release: it finds the newer version, downloads and unpacks it, and the swap script skips the `data` folder. | Pass (the Windows swap step itself isn't run here) |
| Any-state open data | Against a fake Socrata portal: paging, full-text filter, LAST-FIRST names, business rows skipped, word-exact status filter (INACTIVE isn't treated as ACTIVE), same-row phone matched, dataset discovery, and the user's source edits kept when new built-ins are merged in. | Pass (live portals not reachable from the build machine) |\n| Pause / Stop | Paused runs make no progress, resume continues, and Stop ends the run with the status "stopped". | Pass |
| Scale | 40,000 license rows imported in about 5.5 s. A re-run of the same 40,000 takes about 4.7 s and creates 0 duplicates. | Pass |
| Plugins | A sample plugin dropped into the folder loads without a rebuild. | Pass |

## Not verified here (needs your Windows PC or accounts)

- The `START HERE` launcher, the installer and the update swap script on real Windows. The GitHub workflow will run the suite on Windows.
- Live downloads from DBPR and live brokerage sites. The sandbox has no internet access.
- The OnlySales import screen.
- Twilio lookups.
