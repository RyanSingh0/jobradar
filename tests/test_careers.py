"""Career-page reader and associate-role titles (10 Dec 2026). No network.
Run: python tests/test_careers.py  (exit 1 on failure)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jobradar as jr

GH = '<div id="grnhse_app"></div><script src="https://boards.greenhouse.io/embed/job_board/js?for=ketryx"></script>'
GH2 = '<a href="https://job-boards.greenhouse.io/acmehealth/jobs/123">Data Analyst</a>'
ASH = '<iframe src="https://jobs.ashbyhq.com/Commure/embed"></iframe>'
WD = '<a href="https://mayo.wd5.myworkdayjobs.com/en-US/MayoClinic/job/x">Jobs</a>'
LD = ('<script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting","title":"Data Analyst I",'
      '"url":"/careers/data-analyst-i","datePosted":"2026-12-10"}</script>')
LINKS = ('<a href="/careers/open-roles/delivery-and-success-associate">Delivery and Success Associate - Enterprise</a>'
         '<a href="https://other.com/jobs/1">Elsewhere Analyst</a><a href="/about">About us</a>'
         '<a href="/jobs/">Jobs</a>')

CASES = [
    ("Greenhouse embed found", lambda: jr.detect_board(GH), {"ats": "greenhouse", "slug": "ketryx", "site": ""}),
    ("Greenhouse job link found", lambda: jr.detect_board(GH2)["slug"], "acmehealth"),
    ("Ashby embed found", lambda: jr.detect_board(ASH)["slug"], "Commure"),
    ("Workday link found", lambda: jr.detect_board(WD), {"ats": "workday", "slug": "mayo.wd5", "site": "MayoClinic"}),
    ("plain page has no board", lambda: jr.detect_board(LINKS), None),
    ("JobPosting block read with its date", lambda: [(t, u, p.date().isoformat()) for t, u, p in jr.page_jobs(LD, "https://acme.com/careers")],
     [("Data Analyst I", "https://acme.com/careers/data-analyst-i", "2026-12-10")]),
    ("same-site job links only", lambda: [t for t, u, p in jr.page_jobs(LINKS, "https://www.acme.com/careers")],
     ["Delivery and Success Associate - Enterprise"]),
    ("Ketryx-style associate title passes", lambda: bool(jr.TITLE_OK.search("Delivery and Success Associate - Enterprise")
                                                       and jr.CORE.search("Delivery and Success Associate - Enterprise")
                                                       and not jr.TITLE_BAD.search("Delivery and Success Associate - Enterprise")), True),
    ("Associate Deployment Strategist passes", lambda: bool(jr.TITLE_OK.search("Associate Deployment Strategist")
                                                            and jr.CORE.search("Associate Deployment Strategist")), True),
    ("Solutions Associate passes", lambda: bool(jr.TITLE_OK.search("Solutions Associate")), True),
    ("customer service associate still out", lambda: bool(jr.TITLE_BAD.search("Customer Service Associate")), True),
    ("sales associate still out", lambda: bool(jr.TITLE_BAD.search("Sales Associate")), True),
    ("careerpage is a reader", lambda: "careerpage" in jr.FETCH, True),
]

bad = 0
for name, fn, want in CASES:
    got = fn()
    ok = got == want
    bad += not ok
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": got {got!r}, want {want!r}"))
sys.exit(1 if bad else 0)
