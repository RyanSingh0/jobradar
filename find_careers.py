"""Find a company's career page and the hiring system behind it (10 Dec 2026).

For employers JobRadar has no board for. Give it company names (and a domain when you know it); it tries the usual
career-page addresses, then says what it found:
  BOARD    the page links or embeds a system JobRadar reads (Greenhouse, Lever, Ashby, Workable, Rippling, BambooHR,
           SmartRecruiters, Workday): add the printed companies.csv row, which keeps posting dates
  PAGE     a plain career page with N jobs on it: add the printed careers.csv row (no dates: new = not seen before)
  EMPTY    the page loads but shows 0 jobs (usually built by JavaScript): put the employer on the board watchlist or
           set an Indeed/LinkedIn alert for it instead
  NONE     no career page answered at the guessed addresses: look it up by hand ("<company> careers") and pass --url

Usage:
  python find_careers.py "Ketryx" "Nourish=usenourish.com" "Vouch=vouch.us"
  python find_careers.py --url "Arkestro=https://arkestro.com/careers"
  python find_careers.py --file names.txt --write     # append BOARD rows to companies.csv and PAGE rows to careers.csv
No secrets and no Claude: it only reads public pages.
"""
import argparse, csv, re, sys
from pathlib import Path

import jobradar as jr

ROOT = Path(__file__).resolve().parent
PATHS = ["/careers", "/careers/", "/jobs", "/company/careers", "/about/careers", "/careers/open-positions", "/join-us", "/work-with-us"]


def guess_domains(name):
    base = re.sub(r"[^a-z0-9]", "", name.lower().replace("&", "and"))
    return [f"{base}.com", f"{base}.ai", f"{base}.io", f"get{base}.com", f"{base}hq.com"]


def candidates(name, domain=None, url=None):
    if url:
        return [url]
    doms = [domain] if domain else guess_domains(name)
    out = []
    for d in doms:
        d = d.removeprefix("https://").removeprefix("http://").strip("/")
        out += [f"https://{d}{p}" for p in PATHS] + [f"https://careers.{d.removeprefix('www.')}", f"https://jobs.{d.removeprefix('www.')}"]
    return out


def probe(name, domain=None, url=None):
    for u in candidates(name, domain, url):
        try:
            page = jr._get(u, raw=True, timeout=15)
        except Exception:
            continue
        if len(page) < 500:
            continue
        b = jr.detect_board(page)
        if b:
            return "BOARD", u, b, 0
        jobs = jr.page_jobs(page, u)
        return ("PAGE" if jobs else "EMPTY"), u, None, len(jobs)
    return "NONE", "", None, 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*", help='"Company" or "Company=domain.com"')
    ap.add_argument("--url", action="append", default=[], help='"Company=https://full/careers/url"')
    ap.add_argument("--file", help="one name (or Company=domain) per line")
    ap.add_argument("--write", action="store_true", help="append the found rows to companies.csv / careers.csv")
    ap.add_argument("--source", default="find_careers")
    a = ap.parse_args()
    items = [(n.split("=", 1) + [None])[:2] + [None] for n in a.names]
    items += [[u.split("=", 1)[0], None, u.split("=", 1)[1]] for u in a.url]
    if a.file:
        items += [(l.strip().split("=", 1) + [None])[:2] + [None] for l in open(a.file) if l.strip() and not l.startswith("#")]
    have = {jr.norm(r["company"]) for r in csv.DictReader(open(ROOT / "companies.csv", encoding="utf-8"))}
    board_rows, page_rows = [], []
    for name, dom, url in items:
        kind, u, b, n = probe(name, dom, url)
        if kind == "BOARD":
            row = [name, b["ats"], b["slug"], b["site"], "", a.source]
            print(f"BOARD {name}: {b['ats']} {b['slug']} {b['site']}  (from {u})" + ("  [already in companies.csv]" if jr.norm(name) in have else ""))
            if jr.norm(name) not in have:
                board_rows.append(row)
        elif kind in ("PAGE", "EMPTY"):
            print(f"{kind} {name}: {u}  ({n} jobs on the page)")
            if kind == "PAGE" or url:
                page_rows.append([name, u, "", a.source])
        else:
            print(f"NONE {name}: no career page at {', '.join(candidates(name, dom)[:3])} ...")
    if a.write:
        if board_rows:
            with open(ROOT / "companies.csv", "a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerows(board_rows)
        if page_rows:
            p = ROOT / "careers.csv"
            new = not p.exists()
            with open(p, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["company", "url", "lca", "source"])
                w.writerows(page_rows)
        print(f"wrote {len(board_rows)} companies.csv rows and {len(page_rows)} careers.csv rows")


if __name__ == "__main__":
    sys.exit(main())
