# Live run report: Roofing in Dallas, TX (phase L6)

Date: 15 Dec 2026. Campaign 1, "Roofing in Dallas (live run)", cap 50, all five services sold.
The full ranked list is in `LIVE-RUN-RESULTS.csv`, with empty columns for the owner's hand check.

## Sources used

| Source | Result in the final run |
|---|---|
| Open map data (Overture, release 2026-11-18.0) | 850 roofing places in the Dallas box (251 with an email) |
| Roofing contractor licence list (Dallas roofing permits) | 297 contractors, ordered by number of permits |
| Company websites (crawl) | 35 of 50 sites read; 2 sites found by the domain check; 3 skipped by robots.txt; 10 could not be read (403 bot protection, dead domains, one 409) |
| Business registry (state) | Failed: `data.texas.gov` does not resolve from this network. Recorded; the run carried on |
| Industry directories | No allowed directory set up for Roofing yet |
| Hand entry | None entered |
| Google Places, Contact finder (paid) | Off. Not added, nothing spent |
| Google Maps, LinkedIn, Google Search scraping | Blocked by policy. Never contacted |

## Runs

| Run | How it was started | Time | Notes |
|---|---|---|---|
| 1 | Command line | 400 s (6.7 min) | Cold Overture query (about 6.5 min of the total) |
| 2 | Command line | 133 s | After fixing the AEO detector (see below) |
| 3 | Web API, then the worker | 121 s | Proves the queue and worker work |
| 4 | Web API, then the worker | 118 s | After adding parked-lander detection (pack `visibility_gap` 1.2.0) |

Re-runs kept the earlier results: all 50 businesses matched the ones already saved (no duplicates), and older
evidence is still in the ledger.

## Result (run 4)

| Priority | Businesses |
|---|---|
| Top | 0 |
| Good | 2 (Danco Roofing, gap 50; Angels Roofing, gap 46) |
| Low | 32 |
| Needs data | 16 |

* All 50 have a phone, 45 a website and 25 an email.
* Red lights: AEO is the most common gap, then Content.
* No business on this list is closed. Overture marks 17 of the 850 Dallas roofers permanently closed. None of
  them reached the 50-business cap, because closed businesses are picked last.

## Success measures (doc 1, section 7)

| Measure | Target | Result |
|---|---|---|
| A 50-business campaign finishes | under 15 min | Met. 6.7 min cold, about 2 min with the Overture cache |
| Businesses with 2 or more known lights | 80% or more | **Not met: 68% (34 of 50)** |
| Callers can start a call from the board | all | Met. Every listed business has a `tel:` link |
| Messages sent by LeadBeast | zero | Met. There is no sending code (`lint-imports` contract) |
| Blocked sources contacted | zero | Met. The policy gate and fetcher refuse them |

**Why 68%, and how to raise it:**

* The 16 Needs data businesses break down as:
  * 5 with no website we could find
  * 7 whose site could not be read (403 bot protection, dead domains, 409)
  * 3 skipped by robots.txt
  * 1 whose listed site is a parked domain
* GMB is Unknown for all 50, because decision D2 needs either the owner's GMB CSV import or the paid Google
  Places source. With GMB data, most of these 16 would have two known lights. That is the single biggest
  improvement available.
* The rules say a missing fact is never a failure (B5). So a business with no findable website is "Needs data",
  not "Top". In practice these are often the best prospects. The owner may want a rule such as "no website found
  after a domain check counts as No". That would be a change to the rules, so I did not make it.

## Hand check (doc 4, section 4.5)

The plan asks a person to check 10 businesses by hand, and at least 8 of 10 must agree. A person still needs to
do this: use the empty columns in `LIVE-RUN-RESULTS.csv`.

Before that, I cross-checked the 10 highest-gap scored businesses automatically. I fetched each home page
separately with `curl` and compared six facts (HTTPS, phone viewport, meta description, main heading, FAQ
markup, local-business markup) with what LeadBeast saved:

* 57 of 60 facts agreed, and 8 of 10 businesses agreed on every fact.
* B&C Quality, meta description: an error in my check script. Its pattern stopped at an apostrophe. LeadBeast
  was right.
* Allied Roofing, local-business markup: another check-script error. The site uses microdata, which LeadBeast
  reads and the script did not.
* Allied Roofing, phone viewport: a real difference. The site adds its viewport tag with JavaScript, and the
  crawler does not run JavaScript. **Fixed:** a viewport found only in the page source is now saved as
  `inferred` (confidence 0.6).

The cross-check also showed two detector problems, both fixed and covered by tests:

1. **AEO was too generous.** A plain schema.org `Organization`, which most SEO plugins add, counted as
   local-business markup. Green AEO lights went from 24 to 17.
2. **Parked domains missed.** The top business in run 1, "Restoration Builders of Texas", lists
   `aspenmarkroofing.com`. That page is empty apart from a script that redirects to a parking `/lander`.
   Pack `visibility_gap` **1.2.0** (a new version; 1.1.0 is unchanged) adds page-source markers for parking
   landers. That business is now Website red and Needs data.

## Limits to know

* Sites with bot protection (HTTP 403) are not worked around. They stay Unknown.
* No JavaScript runs during the crawl, so a site built entirely in JavaScript reads as thin.
* The domain check can only find sites named after the business (`kpostroofing.com`). A guessed site is accepted
  only if it names the business and Texas, or shows the business's phone.
