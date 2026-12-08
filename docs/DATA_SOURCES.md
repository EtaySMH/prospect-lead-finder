# Data sources

Each source is one entry on the **Source Management** tab. Sources run top to bottom. On a re-run, records already in the database are updated rather than duplicated.

## 1. Florida DBPR licensee files (`fl_dbpr`): free, government

**What it is**

Florida's Department of Business & Professional Regulation publishes licensee lists as free CSV downloads under Chapter 119, F.S. (the public records law). The files are refreshed weekly. Download page: https://www2.myfloridalicense.com/real-estate-commission/public-records/

**What you get**

- Licensee name ("LAST, FIRST MIDDLE"). Only individual licensees (code 2501) are kept; brokerage corporations and branch offices are skipped, and by default so are inactive licensees (set `keep_secondary_status` to `[]` to keep them)
- DBA name and rank (SL = sales associate, BK = broker, BL = broker-sales associate)
- Mailing address, city, ZIP and county
- License number and status
- Self-proprietor name
- **Employer (brokerage)** name and license number

**What you don't get**

**Phone numbers are not in these files.** Every DBPR record starts on the **Discovery** list. It becomes Qualified only when another source (a brokerage roster page or an authorized import) supplies a phone that matches the person.

**Built-in regions, in your priority order**

| Group | File | Counties |
|---|---|---|
| South Florida | RE_rgn8 | Palm Beach, Martin, St. Lucie, Indian River, Okeechobee |
| South Florida | RE_rgn9 | Broward |
| South Florida | RE_rgn10 | Miami-Dade, Monroe |
| Central Florida | RE_rgn12 | Orange |
| Central Florida | RE_rgn5 | Brevard, Lake, Osceola, Seminole, Volusia |
| Tampa Bay | RE_rgn13 | Hillsborough |
| Tampa Bay | RE_rgn6 | Pinellas, Pasco, Hernando, Manatee, Polk, Hardee |
| Rest of Florida | RE_rgn7, 3, 4, 1, 2 | Southwest, Northeast, North Central, Panhandle, Big Bend |

**Other professions**

DBPR boards that use the standard layout (home inspectors, CPAs, contractors and so on) work too:

1. Click **Add source → fl_dbpr**.
2. Paste the file URL from that board's "Public Records" page.
3. Set `"layout": "standard"`, plus a `category` and an `occupation`.

**Filters**

You can set `counties`, `cities`, `zips` and `keep_secondary_status` in the source settings, or fill in the Search-area boxes on the Dashboard.

**Terms**

These are public records. DBPR asks users to read its ReadMe/Disclaimer, and it provides no technical support for the files. The app downloads each file once per run, politely.

## 2. Business website rosters (`website_roster`): free, public business pages

**What it is**

Many brokerages and firms publish an "Our Agents" or "Team" page that lists each agent's name and phone number. You paste those page URLs into `start_urls`. The crawler can also follow same-site links that look like roster or profile pages.

**How phone-to-person matching works**

- **Structured data:** schema.org `Person` or `RealEstateAgent` entries that contain both a name and a telephone number. These are matched with high confidence.
- **Visual cards:** a number is tied to a person only if the smallest page block containing that number also contains **exactly one** person's name. Blocks with no name, or with several names, are not guessed. Their numbers go to **Rejected** as "unmatched".
- **Line type labels:** "Cell", "Mobile" or "M:" before a number sets the type to *mobile (label on source page)*. "Office" or "Main" sets it to *business*. "Fax" numbers are discarded. Anything else stays *unknown*.
- **Shared numbers:** a number that appears for two or more different people is flagged as shared (an office or switchboard line) and never qualifies anyone.
- **Matching to license records:** names are matched against DBPR people by ZIP, then brokerage name, then city. If several people with the same name fit, no merge happens.
- **Restricting to licensees:** set `only_match_existing: true` to keep only people who are already in the database, for example licensees from DBPR.

**Rules the crawler follows**

- It obeys `robots.txt`, including Crawl-delay.
- It waits at least 3 seconds between requests to the same site (adjustable).
- It identifies itself with your user agent and contact email.
- It stops visiting a site that answers 401, 403, 429 or 451, or that shows a login or CAPTCHA page.
- It never logs in, solves CAPTCHAs, or goes around paywalls.
- It caps the number of pages per site.

**Your responsibility**

Read each site's Terms of Use before adding it. Some sites forbid automated collection even when robots.txt allows it. Don't add a site if its terms say no.

## 3. Authorized CSV import (`csv_import`): your files

**What it is**

Use this for any file you're entitled to use:

- an export from a licensed data provider
- leads from your own opt-in web forms
- a list you built by hand
- another state's public license CSV (set `url` instead of `path`)

**How columns are matched**

Columns are matched by their header names. The recognized names are listed in `leadfinder/sources/csv_import.py`, and `templates/IMPORT_Authorized_Data_TEMPLATE.csv` shows every supported column.

**Provider files**

- `is_provider: true` marks phones as *provider-supplied*.
- `phone_type_verified: true` means the provider's line-type column comes from a carrier lookup.

**Consent columns**

Consent is recorded only when **Consent Date**, **Consent Method** and **Consent Evidence** are all filled in.

**DOB and income**

These are stored only from provider files, and the provider is kept as their source. The app never infers or guesses either one.

**Quick import**

Source Management → **Import a CSV file now…**

## 4. Suppression lists (Consent & Do-Not-Call tab)

**National Do Not Call Registry**

Download your area codes at https://telemarketing.donotcall.gov/. You must register as a seller or telemarketer to get access. The first 5 area codes are free; more cost an annual fee per area code. Import the downloaded `.txt` file with "Import National DNC list".

**Florida / state DNC**

If you get access to a state list, import it with "Import Florida/state DNC list".

**Internal opt-out**

Any STOP reply or "don't contact me" request. Numbers on this list are excluded from **every** export.

**Freshness rule**

The registry must be re-checked at least every 31 days. Text-Ready status is blocked when your last DNC import is older than the setting (31 days by default).

## Adding new sources without rebuilding

Drop a `.py` file into `plugins/` that defines a `Source` subclass with a new `type`, then restart the app. `plugins/example_source.py.sample` is a working template. The engine handles merging, dedup, phone validation, scoring and exports, so a plugin only has to yield records.
