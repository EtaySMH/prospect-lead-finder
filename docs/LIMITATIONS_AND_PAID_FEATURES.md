# Limitations and features that need a paid provider or extra authorization

## Honest limits of free public data

**1. Government license files carry no phone numbers**

Florida DBPR has names, addresses, brokerages and license status, but no phones. Expect most DBPR records to sit on the Discovery list until a phone is matched.

**2. Website rosters give phones for only part of the market**

- Many brokerages list only an office line, which is flagged as shared or business.
- Many use portals that forbid scraping, or need a login. The app skips both.
- Realistic yield: some brokerages list agents' cell numbers; many don't.

**3. Most free sources can't tell mobile from landline**

US numbers share one numbering plan, so a mobile number and a landline look the same. Without a carrier lookup, the app marks a number *mobile* only when the source itself labels it "Cell" or "Mobile". It keeps the basis for every type it assigns.

**4. Nobody's insurance status or income can be known from public data**

Scores rank *likely fit* (self-employed, broker, independent contractor). They are not a statement about coverage or income.

**5. No automatic consent**

Public listing is not permission to text. Text-Ready status requires a consent record that you or your provider actually obtained, with evidence.

**6. Statewide volume**

- South Florida realtor files alone contain tens of thousands of licensees, so **Discovery** volume will easily exceed 1,000–5,000 a month.
- **Qualified** volume depends almost entirely on phone sources. Free roster pages may produce dozens to low hundreds a month. Reaching thousands of qualified, matched phone numbers usually needs an authorized provider.

**7. Nationwide**

Florida is built in. Other states publish license data in different formats, often by request. Add them with `csv_import` (`url` or `path`) or a plugin, one state at a time.

## Optional paid or authorized features

| Feature | Status | Typical cost / requirement |
|---|---|---|
| **Line-type verification** (mobile vs landline) | Built in via Twilio Lookup v2, Line Type Intelligence. Turn it on by adding your Twilio SID and token in Settings. **Not live-tested here** (needs your account). | Charged per lookup; check Twilio's current pricing. |
| **National DNC Registry access** | Import is built in. You register and download the list yourself. | First 5 area codes free; an annual fee for each area code after that. |
| **Phone append for Discovery records** (adding phones to name + address) | Supported through `csv_import` with `is_provider: true`. No provider is bundled. | Licensed data vendors (skip-tracing or contact-data providers). Confirm they provide **TCPA-compliant sourcing** and allow SMS marketing use. Typically priced per match. |
| **Consent capture** (web opt-in forms) | Import is built in, using the Consent Date, Method and Evidence columns. | Your own landing page, form tool, or CRM. Keep the opt-in text and timestamp. |
| **Florida Sunbiz corporate data** (officers of small LLCs) | Not built in. Sunbiz bulk files are fixed-width and delivered by SFTP. They could be added as a plugin. Like DBPR, they have no phone numbers. | Free, but a separate download process. |
| **Search-engine discovery of brokerage sites** | Not built in. You paste roster URLs yourself, which keeps you in control of which sites' terms you accept. | Search APIs are paid (Google Programmable Search, Bing alternatives). |

## Not tested from the build environment

The build sandbox could not reach the internet. Code paths that depend on these things were tested only against a local test server, not live:

- **Live downloads from myfloridalicense.com.** The URLs come from DBPR's public-records page as of Dec 2026, and the column layout follows DBPR's published layout. If DBPR changes a URL, update it under Source Management → Edit.
- **Live brokerage websites.** Every site's HTML is different. The extractor handles schema.org data and agent "cards". Check the per-page counts in the Activity log, plus the Rejected list, the first time you add a site.
- **Twilio lookups.**
- **The actual OnlySales import screen.** The CSV uses the exact column names you specified and standard formatting. Map the columns on first import and confirm one test row.
- **The Windows installer scripts.** They were written for Windows 10/11 but could not be run in the Linux build environment. The included GitHub workflow runs the full test suite on Windows if you want proof before installing.
