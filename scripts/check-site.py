#!/usr/bin/env python3
"""Consistency checks for the drkeithobrien.com static site.

Standard library only. Run from anywhere:

    python3 scripts/check-site.py              check the site this script sits in
    python3 scripts/check-site.py --root DIR   check another copy (used for testing)
    python3 scripts/check-site.py --hook       Claude Code PostToolUse mode (reads the
                                               hook JSON on stdin, checks only when an
                                               edited file is one the checks read)

Checks, each of which has caught or would have caught a real mistake:
  1. Every JSON-LD block parses.
  2. Fees agree across the visible page, the JSON-LD and llms.txt, including the price
     range, the foundation-place price and the organisational "on request" wording.
  3. Each FAQ answer in the visible page matches its JSON-LD answer.
  4. Booking links are identical everywhere they appear.
  5. No "chartered" and no price on the organisational programme.
  6. No em-dashes in visible copy, meta text, JSON-LD text or llms.txt.

Exit status: 0 all pass, 1 a check failed (2 in --hook mode, so Claude sees the report).
"""
import argparse
import html
import json
import pathlib
import re
import sys
from html.parser import HTMLParser

PUBLISHED = ["index.html", "llms.txt", "sitemap.xml", "404.html", "robots.txt"]
WATCHED = {"index.html", "llms.txt", "sitemap.xml", "404.html", "check-site.py"}
EMDASH = "\u2014"
ORG_NAMES = {"Organisations": "Organisational Leadership Programme"}


def norm(text: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def money(text: str):
    m = re.search(r"([\d,]+(?:\.\d+)?)", text or "")
    return int(float(m.group(1).replace(",", ""))) if m else None


class Visible(HTMLParser):
    """Collects text a visitor can see, plus meta text that search engines show."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "template"):
            self.skip += 1
        if tag == "meta" and (a.get("name") in ("description", "twitter:description") or
                              a.get("property") in ("og:description", "og:title")):
            self.parts.append(a.get("content") or "")
        if tag in ("img", "a") and (a.get("alt") or a.get("title")):
            self.parts.append(a.get("alt") or a.get("title") or "")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "template") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def jsonld_blocks(page: str):
    return re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings(v)


def run_checks(root: pathlib.Path):
    problems, passed, skipped = [], [], []

    def ok(msg):
        passed.append(msg)

    def bad(msg):
        problems.append(msg)

    def skip(msg):
        skipped.append(msg)

    page_path, llms_path = root / "index.html", root / "llms.txt"
    if not page_path.exists() or not llms_path.exists():
        return ["index.html or llms.txt is missing from " + str(root)], passed, skipped
    page = page_path.read_text(encoding="utf-8")
    llms = llms_path.read_text(encoding="utf-8")

    # 1. JSON-LD parses
    docs = []
    blocks = jsonld_blocks(page)
    if not blocks:
        bad("JSON-LD: no block found in index.html")
    for i, block in enumerate(blocks, 1):
        try:
            docs.append(json.loads(block))
        except ValueError as exc:
            bad(f"JSON-LD block {i} does not parse: {exc}")
    if blocks and len(docs) == len(blocks):
        ok(f"JSON-LD: {len(blocks)} block(s) parse")
    nodes = [n for d in docs for n in walk(d)]
    json_ok = bool(blocks) and len(docs) == len(blocks)

    # 2. Fees agree
    cards = {norm(n): norm(p) for n, p in re.findall(
        r'<h3>((?:(?!<h3>).)*?)</h3>\s*<p class="fee-price">(.*?)</p>', page, re.S)}
    offers = {n["name"]: n for n in nodes if n.get("@type") == "Offer" and "name" in n}
    fee_problems = 0
    if not json_ok:
        skip("Fees: JSON-LD could not be read")
        cards = {}
    elif not cards:
        bad("Fees: no fee cards found on the page")
        fee_problems += 1
    for name, shown in cards.items():
        amount = money(shown) if "request" not in shown.lower() else None
        offer_name = ORG_NAMES.get(name, name)
        offer = offers.get(offer_name)
        llms_line = next((ln for ln in llms.splitlines() if offer_name in ln), "")
        if offer is None:
            bad(f"Fees: no JSON-LD offer named '{offer_name}' for the '{name}' card")
            fee_problems += 1
            continue
        if amount is None:  # on request
            if "price" in offer:
                bad(f"Fees: '{name}' says on request on the page but the JSON-LD offer has price {offer['price']}")
                fee_problems += 1
            if "on request" not in offer.get("description", "").lower():
                bad(f"Fees: '{name}' JSON-LD offer description does not say it is priced on request")
                fee_problems += 1
            if "on request" not in llms_line.lower() and "on request" not in " ".join(
                    llms.splitlines()[llms.splitlines().index(llms_line):][:3]).lower():
                bad(f"Fees: '{name}' says on request on the page but llms.txt does not")
                fee_problems += 1
        else:
            if money(str(offer.get("price", ""))) != amount:
                bad(f"Fees: '{name}' is {shown} on the page but {offer.get('price')} in the JSON-LD")
                fee_problems += 1
            if not llms_line or amount not in [money(x) for x in re.findall(r"£[\d,]+", llms_line)]:
                bad(f"Fees: '{name}' is {shown} on the page but llms.txt reads: {llms_line.strip() or 'no line found'}")
                fee_problems += 1
    amounts = sorted(money(p) for p in cards.values() if "request" not in p.lower() and money(p))
    for n in nodes:
        if "priceRange" in n and amounts:
            want = f"£{amounts[0]}-£{amounts[-1]}"
            if norm(n["priceRange"]) != want:
                bad(f"Fees: priceRange is {n['priceRange']} but the published prices give {want}")
                fee_problems += 1
    visible_text = norm(re.sub(r"(?s)<script.*?</script>|<style.*?</style>", " ", page))
    found = re.search(r"£(\d+) a session", visible_text)
    foundation = offers.get("Foundation place (six-session programme)")
    if found and foundation:
        per = int(found.group(1))
        if f"£{per} per session" not in norm(foundation.get("description", "")):
            bad(f"Fees: page says £{per} a session but the JSON-LD foundation offer says otherwise")
            fee_problems += 1
        if money(str(foundation.get("price", ""))) != per * 6:
            bad(f"Fees: foundation price {foundation.get('price')} is not six sessions at £{per}")
            fee_problems += 1
        if f"£{per} a session" not in llms:
            bad(f"Fees: llms.txt does not say £{per} a session for the foundation places")
            fee_problems += 1
    for q, a in re.findall(r'<summary>(.*?)</summary>\s*<p>(.*?)</p>', page, re.S):
        if "cost" in q.lower():
            for amount in amounts:
                if f"£{amount:,}" not in norm(a):
                    bad(f"Fees: the cost FAQ answer does not mention £{amount:,}")
                    fee_problems += 1
    if json_ok and not fee_problems:
        ok("Fees agree across page, JSON-LD and llms.txt")

    # 3. FAQ answers match
    faq_json = {}
    for n in nodes:
        if n.get("@type") == "Question":
            faq_json[norm(n.get("name", ""))] = norm(n.get("acceptedAnswer", {}).get("text", ""))
    faq_page = {norm(q): norm(a) for q, a in re.findall(
        r'<details>\s*<summary>(.*?)</summary>\s*<p>(.*?)</p>\s*</details>', page, re.S)}
    faq_problems = 0
    if not json_ok:
        faq_page = faq_json = {}
    for q in sorted(set(faq_json) | set(faq_page)):
        if q not in faq_page:
            bad(f"FAQ: '{q}' is in the JSON-LD but not on the page")
            faq_problems += 1
        elif q not in faq_json:
            bad(f"FAQ: '{q}' is on the page but not in the JSON-LD")
            faq_problems += 1
        elif faq_page[q] != faq_json[q]:
            bad(f"FAQ: the answer to '{q}' differs between the page and the JSON-LD")
            faq_problems += 1
    if not json_ok:
        skip("FAQ: JSON-LD could not be read")
    elif not faq_page:
        bad("FAQ: no visible FAQ found")
    elif not faq_problems:
        ok(f"FAQ: {len(faq_page)} visible answers match the JSON-LD")

    # 4. Booking links identical
    links = set(re.findall(r"https://calendar\.app\.google/[A-Za-z0-9_-]+", page + "\n" + llms))
    if len(links) == 1:
        ok("Booking link is identical in the page and llms.txt")
    else:
        bad("Booking links differ or are missing: " + (", ".join(sorted(links)) or "none found"))

    # 5. Banned wording in every published text file
    banned_problems = 0
    for name in PUBLISHED:
        path = root / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for pattern, label in ((r"chartered", "'chartered'"), (r"Leadership Programme[^\n<]{0,200}£2,500", "a price on the organisational programme")):
            if re.search(pattern, text, re.I):
                bad(f"Banned wording: {label} appears in {name}")
                banned_problems += 1
    if not banned_problems:
        ok("No 'chartered' and no organisational programme price in the published files")

    # 6. No em-dashes in copy
    parser = Visible()
    parser.feed(page)
    copy = "\n".join(parser.parts) + "\n" + "\n".join(strings(docs)) + "\n" + llms
    dash_problems = 0
    if EMDASH in copy or re.search(r"&mdash;|&#8212;|&#x2014;", page, re.I):
        where = [n for n, t in (("visible copy or meta text", "\n".join(parser.parts)),
                                ("JSON-LD", "\n".join(strings(docs))), ("llms.txt", llms)) if EMDASH in t]
        if re.search(r"&mdash;|&#8212;|&#x2014;", page, re.I):
            where.append("index.html (entity)")
        bad("Em-dash found in " + ", ".join(where or ["copy"]))
        dash_problems += 1
    if not dash_problems:
        ok("No em-dashes in copy, meta text, JSON-LD or llms.txt")

    return problems, passed, skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    ap.add_argument("--hook", action="store_true")
    args = ap.parse_args()
    if args.hook:
        try:
            event = json.load(sys.stdin)
        except ValueError:
            return 0
        edited = (event.get("tool_input") or {}).get("file_path", "")
        if pathlib.Path(edited).name not in WATCHED:
            return 0
    problems, passed, skipped = run_checks(pathlib.Path(args.root))
    if args.hook:
        if problems:
            sys.stderr.write("check-site found problems after this edit:\n" +
                             "\n".join("  FAIL " + p for p in problems) + "\n")
            return 2
        return 0
    for p in passed:
        print("PASS", p)
    for p in skipped:
        print("SKIP", p)
    for p in problems:
        print("FAIL", p)
    print(f"{len(passed)} passed, {len(problems)} failed" + (f", {len(skipped)} skipped" if skipped else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
