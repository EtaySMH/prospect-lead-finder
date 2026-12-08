# Prospect Lead Finder (Windows)

Finds self-employed professionals, realtors, brokers and small-business owners from public and authorized sources, matches them to phone numbers those sources publish, scores them, and exports clean CSVs for OnlySales.

## Install (Windows 10/11)

1. Right-click `ProspectLeadFinder.zip` and choose **Extract All…**
2. Open the extracted folder and double-click **START HERE - Prospect Lead Finder**.

The first time, it sets itself up, which takes about 2 minutes. If Python is missing it installs it, and puts a **Prospect Lead Finder** icon on your desktop. After that, the app just opens. You never edit code. If something goes wrong, run `tools\troubleshoot - show errors.bat` and it will show the error.

All your data stays in the `data` folder: the database, backups, exports, logs and settings. Updates never touch that folder.

**Automatic updates:** when an update channel is set up, the app checks for a new version each time it starts. It asks you, downloads the update, restarts itself, and keeps your leads and settings. You can also go to Settings → **Check for updates**.

## Daily workflow

1. **Settings tab:** put your email in "Crawler identity". Websites can see who is visiting, and good-citizen crawling depends on it.
2. **Dashboard → States to search:** tick the states you want. FL, NY, CT, CO, IL and TX have built-in sources. For any other state, click **Find sources for ticked states…** to search that state's official open-data portal. **Source Management** lists every source. The South Florida realtor license files are on by default. Turn on Central Florida, Tampa Bay or the rest of Florida when you're ready. Add brokerage roster URLs to "Brokerage websites" (see `docs/DATA_SOURCES.md`).
3. Click **SEARCH / SCRAPE PROSPECTS**. You can use **PAUSE** and **STOP** at any time. To narrow the license files to an area, fill in counties, cities or ZIP prefixes on the Dashboard.
4. **View All Prospects:** filter by state, city, ZIP, occupation, category, phone type, verification status, consent status, score or source. Click a row to see why it got its score (and, for Discovery rows, exactly why it isn't qualified yet), where each number came from, and what's blocking it from being text-ready.
5. **Consent & Do-Not-Call:** import the National DNC list for your area codes, plus any opt-out lists. To record a documented opt-in, select the prospect and click "Record texting consent…".
6. Download your files:
   - **DOWNLOAD QUALIFIED CSV**: the OnlySales file.
   - **DOWNLOAD TEXT-READY CSV**: only contacts with documented consent that pass the suppression checks.
   - **EXPORT DISCOVERY LIST**: people who still need a phone number.
   - **REJECTED CSV**: incomplete, malformed, duplicate or unmatched records.

   Any filters set on the Prospects tab also apply to the exports.

## What each list means

| List | Rule |
|---|---|
| **Qualified** | First name, last name and a valid US phone number tied to that person. Numbers known to be landlines or office lines are left out. Numbers whose line type is unknown are included, because OnlySales checks textability and DNC on upload. Set `require_mobile = True` in Settings to include only confirmed mobiles. The number must also be tied to that person (it appears in the same listing/card or row as their name). The number isn't shared by several people (switchboards are excluded), isn't toll-free, and isn't on any suppression list. One row per phone number. |
| **Text-Ready** | Qualified, **plus** a consent record with a date, a method and evidence; plus the line isn't known to be a landline or business line; plus a DNC list was imported within the last 31 days (adjustable). |
| **Discovery** | A real person with no usable phone yet. Most license-file records start here. |
| **Rejected** | Business names with no individual, malformed numbers, duplicates within a batch, and phone numbers that couldn't be tied to exactly one person. |

## OnlySales CSV columns

`First Name, Last Name, Phone, City, State, ZIP Code, Occupation, Business Name, Prospect Category, Source URL, Phone Type, Phone Status, Contact Permission Status, Date Collected, Lead Score`

By default, phones are exported as 10 digits (for example 3055552345). Settings also offers `e164` (+13055552345) and `pretty` ((305) 555-2345). Files are UTF-8 with BOM and Windows line endings so Excel opens them correctly. Sample files are in `templates`.

## More docs

- `docs/DATA_SOURCES.md`: every source, what it provides, and its terms
- `docs/LIMITATIONS_AND_PAID_FEATURES.md`: what free data can't do, and what needs a paid provider
- `docs/TEST_REPORT.md`: what was tested and how

*This tool keeps records. It is not legal advice. Texting marketing messages is regulated by the TCPA and Florida's Telephone Solicitation Act (FTSA). Have your consent language and process reviewed by an attorney.*
