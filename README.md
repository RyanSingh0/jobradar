# JobRadar v3: every relevant US posting, as early as possible, without using Claude

## How it covers the market (four layers)
| Layer | What it reads | Speed | Cost |
|---|---|---|---|
| 1. Company boards | ~4,800 boards read directly from their hiring systems (Workday, Oracle, Greenhouse, Ashby, Lever, iCIMS, SmartRecruiters, Workable, Rippling, BambooHR, and from 23 Nov 2026 Jibe, ADP Workforce Now, Paylocity, SuccessFactors and Radancy), plus Amazon, Google, Netflix, TikTok and Bloomberg | ≤1 h after posting (8am-6pm ET), ≤2 h overnight, Mon-Fri (no weekend sweeps) | free |
| 2. Your alert emails | LinkedIn, Indeed, Glassdoor, HiringCafe and Jobright alerts forwarded to a jobs-only inbox. This catches everything else: Microsoft, Meta, Apple, Taleo/SuccessFactors/Phenom companies, LinkedIn-only and recruiter posts | as fast as each site's alerts | free |
| 3. Coverage audit | Every relevant alert posting is checked against what layer 1 already had: % caught and how many minutes earlier. Companies it missed go to `out/missing_companies.csv`, so you can add their boards | daily number in `out/latest.md` | free |
| 4. Paid gap-filler (optional) | fantastic.jobs feed via Apify: 275k+ career sites on 58 hiring systems, including Taleo, SuccessFactors, Phenom, Eightfold, Apple, Meta, Google and Amazon, filtered to US, 0–2 years and your titles | jobs land within ~3 h, run every 6 h | ~$0.004–0.012 per job; capped |

**Turn on layer 4 only if layer 3 shows coverage below 95% after a week.** The number tells you whether the money is needed.

**Job types in scope (2 Nov 2026):** full-time, part-time, temporary, contract, seasonal, visiting and volunteer roles all pass the title filter. Every posting in the HOT and MAYBE files carries a `Type:` line. On STEM OPT a job only counts if it is paid, 20+ hours a week, related to the degree and at an E-Verify employer with a Form I-983, so a part-time posting that states under 20 hours a week, or an unpaid one, is listed as MAYBE with that note instead of HOT. Other part-time and contract postings can still be HOT, with a reminder to confirm hours, W-2 status and E-Verify before applying.

**Internships, contracts and staffing firms (24 Nov 2026):** internships now pass the title filter when a recent graduate can take them. A posting that needs the candidate to be enrolled now, returning to school, a rising junior or senior, or graduating in a future term is a SKIP (`needs current enrollment`); a line that also welcomes people who have finished ("pursuing or completed", "recent graduates") stays in. Co-op, summer-program, student and apprentice titles are still dropped. Staffing-firm W-2 contracts are scored like any other posting and tagged `temporary/contract` with a reminder to confirm W-2, no fees, the end client and the end date. Corp-to-corp or 1099-only contracts, and any posting that asks the candidate to pay a training, placement or marketing fee, are a SKIP. The paid fantastic.jobs feed still removes agency postings unless `FANTASTIC_AGENCIES=1` is set. Benefit-plan wording such as "a Sponsor's welfare benefit plan" no longer reads as a visa-sponsorship refusal.

**Builder titles (23 Nov 2026):** entry Forward Deployed / Deployment Engineer, AI Engineer, AI solutions analyst, automation or transformation associate, agentic/GenAI developer and LLM or agent evaluation titles now pass the title filter. They count as core (and can be HOT, with `Title scope: builder`) only when the description asks for Python and SQL and every stated year count is 2 or below; otherwise they are "broad" (MAYBE at best). Distinguished, test/QA, marketing and plant automation titles stay out.

**Board fixes (23 Nov 2026, evening):** Workday hosts are now limited to 6 requests at a time each (`WORKDAY_PER_HOST`), a 429 waits for Retry-After or 5, 20 and 45 s, and boards still rate-limited get one slower retry pass; Mass General Brigham had been rate-limited in 4 of 6 afternoon sweeps. iCIMS boards are read from their sitemap (every open job) instead of page 1 of four searches; all iCIMS boards re-seed once on the first sweep after this change, so they send no alerts that hour. New readers: Jibe (iCIMS/Google career sites with JSON and dates), ADP Workforce Now, Paylocity, SuccessFactors search pages and Radancy/TalentBrew; detail pages are read from their schema.org JobPosting block. Carnegie Mellon's board row was wrong (422 every sweep) and is fixed; 14 boards from the fantastic.jobs test were added. About 50 Workday boards had answered 422 on every sweep. 19 of them only needed Workday's internal tenant id (`sallie-mae.wd5` is tenant `sallie_mae`), which JobRadar now reads from the board's landing page after a 422. The other 31 sites no longer exist (landing page 500 / maintenance page): their rows are disabled with a leading `#` and a note in `source` (Walmart, Dell, Lilly, Kohl's, IDEXX, Advocate Health, SSM Health, Otis, NXP and others). Comcast and Takeda moved to Radancy and were re-added there; LendingClub is now Happen Bank (`happen.wd1/External`).

**US-only location gate (23 Nov 2026):** Workday postings now carry their own country from Workday's detail record, so site names such as "CRI-Sabana", "Corp - Zug Corporate Office" or "Cork" no longer slip through. Foreign city and country names need word boundaries, country codes no longer pass as state codes ("Haifa ... IL", Lever "CA"), Ashby's "remote" tag no longer makes a London posting American, and US towns that share a foreign name (Dublin OH, Melbourne FL, Vancouver WA, anything in Indiana or New Mexico) are kept. A non-Workday location the gate cannot place is kept only if the description names a US place, a dollar pay range, 401(k), E-Verify or a US-style EEO line. Cases live in `tests/test_filters.py`.


**Career pages and associate roles (10 Dec 2026):** employers with no board JobRadar can read go in `careers.csv` (company, careers-page URL). Each sweep reads the page once: if it links or embeds Greenhouse, Lever, Ashby, Workable, Rippling, BambooHR, SmartRecruiters or Workday, that board is read with its dates; otherwise JobPosting blocks and same-site job links are listed, and since they carry no dates a job counts as new the first sweep it appears (the first sweep only remembers). A companies.csv row for the same employer wins. `python find_careers.py "Company" "Company=domain.com"` tries the usual careers addresses and prints the row to add (`--write` appends it); pages built only by JavaScript show 0 jobs and belong on the board watchlist or an email alert instead. Titles such as Delivery and Success Associate, Solutions or Implementation Associate and Associate Deployment Strategist now pass the title filter and count as core (year gates still apply); sales and customer-service associates stay out. Ketryx, Vouch and Arkestro were added as Greenhouse boards found this way. Tests: `python tests/test_careers.py`.

---

## Deploy (about 40 minutes)

### 1. Phone alerts (3 min)
Install **ntfy** (free). Tap **+ → Subscribe to topic** and choose a long random name, e.g. `aryan-radar-8k2m4q7x`. Keep it private.

### 2. GitHub repo (10 min)
1. github.com → **+ → New repository** → name it `jobradar` → **Public** (Actions minutes are unlimited on public repos; private repos get 2,000 a month, which is not enough here). The repo holds only code and public job postings. Every password stays in Secrets.
2. Click **uploading an existing file** and drag in `jobradar.py`, `alerts.py`, `companies.csv`, `sponsors.csv`, `fantastic_orgs.txt`, `sponsor_targets.csv`, `discover.py`, `build_sponsors.py`, `voice_check.py` and `README.md`. Click **Commit changes**. (Do not upload the `Sample` folders.)
3. **Add file → Create new file**, name it `.github/workflows/jobradar.yml`, paste in the contents of `jobradar-workflow.yml`, then **Commit**.
4. **Settings → Actions → General → Workflow permissions → Read and write** → Save.
5. **Settings → Secrets and variables → Actions → New repository secret**: `NTFY_TOPIC` = your topic.

### 3. Alert inbox (15 min, free, strongly recommended)
1. Create a new Gmail account just for alerts, e.g. `aryan.jobalerts@gmail.com`. That way JobRadar never touches your main inbox.
2. In the new account: **Google Account → Security → 2-Step Verification** (turn on), then search **App passwords** and create one called `jobradar`. Copy the 16-character password.
3. In your **main** Gmail: **Settings → Forwarding and POP/IMAP → Add a forwarding address** → the new address (confirm it from the new inbox). Then **Settings → Filters → Create filter**:
   - From: `jobalerts-noreply@linkedin.com OR alert@indeed.com OR noreply@glassdoor.com OR ali@hiring.cafe OR jobright.ai`
   - → **Forward it to** the new address (keep a copy in your inbox if you like).
4. Add two more secrets to the repo: `ALERTS_IMAP_USER` = the new address, `ALERTS_IMAP_PASSWORD` = the app password.
5. **Fix your alerts so they feed the audit well:**
   - **LinkedIn:** delete the alert that includes "Internship". Create one alert per title group (Data Analyst; Data Scientist; Business Intelligence Analyst; Quantitative/Risk Analyst; Research Analyst/Associate). For each: United States, Entry level + Associate, the most frequent email option, notifications on.
   - **Glassdoor:** your current alert is for **Remote, India**. Change it to **United States** or delete it.
   - **HiringCafe:** delete the **Software engineer** saved search, which mostly sends senior engineering jobs. Keep Data analyst and Data scientist.
   - **Indeed / Jobright** (optional): create the same title alerts with email on.

### 4. First run (5 min)
**Actions → jobradar → Run workflow**. Wait about 4 minutes for a green tick. You should get HOT pushes. `out/` then holds today's `jobs-…-hot.md`, `jobs-…-maybe.md` and, once alerts arrive, `jobs-…-alerts.md` and `coverage.csv`. If it is red, copy the error to Claude.

### 5. Paid gap-filler (optional, only after a week of coverage numbers)
1. Sign in at apify.com (you already have an account). Go to **Settings → API & Integrations** and copy your API token.
2. Add the repo secret `APIFY_TOKEN`. Optional: **Settings → Variables → New variable** `FANTASTIC_LIMIT` (jobs per run, default 60).
3. **What you pay for (changed 23 Nov 2026):** only jobs on hiring systems JobRadar cannot read (Taleo, Cornerstone, Dayforce, SuccessFactors, Phenom, UKG, BrassRing, Jobvite, Paycom, Paycor, Paylocity, ADP and smaller ones: `FANTASTIC_ATS` in `jobradar.py`). A $0.55 test on 23 Nov found the sponsor-employer list (`fantastic_orgs.txt`) gave only 4 postings a day, while 9 of the 20 new postings in an unfiltered run sat on those systems. To go back to the sponsor list, add `FANTASTIC_MODE: orgs` to the workflow's `env:` block; `FANTASTIC_MODE: all` drops both filters (much more expensive).
4. **Cost cap:** it runs 4 times a day and bills at most 4 × limit jobs a day. With the default 60, that is at most 240 jobs a day, about $2.90 at the free/Starter price ($0.012 per job). Expected volume with the hiring-system filter is not measured yet: run it a day with `FANTASTIC_LIMIT` 20 and check the count. Check **Apify → Billing** after the first day.

---

## Daily routine
1. **Push arrives** → tap → read the posting on the employer's site.
2. **Once or twice a day**: download `out/jobs-<today>-hot.md` (plus `-alerts.md` if it has rows) and give it to the Job Tailoring chat with the batch prompt in `claude/job-pipeline-v3.md`.
3. **Monday**: open `out/latest.md` and look at the coverage line. For any company that keeps appearing in `out/missing_companies.csv`, ask Claude to add its board.

## Upkeep and tuning
- New companies: `python discover.py names.txt >> companies.csv`, or `python discover.py --missing >> companies.csv` for the companies your alert emails showed that JobRadar has no board for (`out/missing_companies.csv`). Since 27 Nov a board is added only when its own name or postings match the company, and companies already listed are skipped; unconfirmed ones print as `#` comment lines for you to check by hand. For Workday, add `Company,workday,TENANT.wdN,SITE,,manual` from the careers URL `https://TENANT.wdN.myworkdayjobs.com/SITE`.
- New H-1B data each quarter (DOL LCA file): `python build_sponsors.py <files>.xlsx`, then upload `sponsors.csv`.
- Filters are plain word lists at the top of `jobradar.py`. Tell Claude a title that was wrongly kept or dropped and it will give you the one-line change.
- Microsoft and Qualcomm block automated reads of their career sites, so they reach you through layer 2 (LinkedIn alerts) or layer 4.
