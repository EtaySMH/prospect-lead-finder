"""Business-website roster crawler.

Visits pages you list (e.g. a brokerage's public "Our Agents" page), follows
same-site links that look like roster/profile pages, and extracts person
names that appear together with a phone number in the same card/block.
Only numbers the site itself publishes are taken. A number is tied to a
person only when it sits in a block containing exactly one person name;
otherwise it goes to Rejected as 'unmatched'."""
import json
import re
from collections import deque
from urllib.parse import urljoin, urldefrag, urlparse

from bs4 import BeautifulSoup

from .. import names, phones
from ..fetcher import Blocked
from .base import Source

FOLLOW = re.compile(r"agent|team|roster|people|staff|realtor|associate|directory|profile|our-?people|member|broker|advisor", re.I)
SKIP = re.compile(r"\.(pdf|jpe?g|png|gif|zip|docx?|xlsx?|mp4|svg)$|login|signin|sign-in|account|cart|wp-admin|mailto:|javascript:", re.I)
NAME_HINT = re.compile(r"name|agent|title|heading|person|member", re.I)
LOC_RE = re.compile(r"([A-Z][A-Za-z .'-]+),\s*([A-Z]{2})\s+(\d{5})(?:-\d{4})?")


class WebsiteRoster(Source):
    type = "website_roster"
    label = "Business website roster"
    quality = "business-site"
    description = "Crawls public agent/staff pages you list and pairs each published phone with the person in the same card."
    param_help = {
        "start_urls": "List of public roster/profile page URLs",
        "category": "Prospect category to assign (e.g. Realtor / Real Estate Agent)",
        "occupation": "Occupation label",
        "state": "Default state if page doesn't show one",
        "max_pages_per_site": "Page cap per site (default from settings)",
        "follow_links": "true to follow roster-looking links on the same site",
        "only_match_existing": "true = keep only people already in the database (e.g. from DBPR)",
    }

    def run(self, ctx):
        maxp = int(self.params.get("max_pages_per_site") or ctx.settings.get("max_pages_per_site", 40))
        follow = self.params.get("follow_links", True)
        for start in self.params.get("start_urls", []):
            if ctx.stopped():
                return
            yield from self._crawl_site(ctx, start, maxp, follow)

    def _crawl_site(self, ctx, start, maxp, follow):
        host = urlparse(start).netloc
        q, seen, pages = deque([(start, 0)]), {start}, 0
        reported_unmatched = set()
        while q and pages < maxp:
            if ctx.stopped():
                return
            url, depth = q.popleft()
            try:
                r = ctx.fetcher.get(url)
            except Blocked as e:
                ctx.log(f"  skipped: {e}")
                if "robots" not in str(e):
                    return
                continue
            except InterruptedError:
                return
            except Exception as e:
                ctx.log(f"  error fetching {url}: {e}")
                continue
            pages += 1
            if "html" not in r.headers.get("Content-Type", "html"):
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            found = self._group(self.extract(soup, url))
            ctx.log(f"  {url} -> {len(found)} name/phone pair(s)")
            for rec in found:
                if rec.get("_unmatched"):
                    k = rec["phones"][0]["raw"]
                    if k in reported_unmatched:
                        continue
                    reported_unmatched.add(k)
                elif self.params.get("only_match_existing"):
                    sp = names.split_name(rec["raw_name"])
                    if not sp or not ctx.db.q("SELECT 1 FROM prospects WHERE person_key=? LIMIT 1",
                                              (names.person_key(sp[0], sp[2]),)):
                        continue
                ctx.counters["fetched"] += 1
                yield rec
            if follow and depth < 2:
                for a in soup.find_all("a", href=True):
                    nxt = urldefrag(urljoin(url, a["href"]))[0]
                    if urlparse(nxt).netloc != host or nxt in seen or SKIP.search(nxt):
                        continue
                    if FOLLOW.search(nxt) or FOLLOW.search(a.get_text(" ", strip=True)):
                        seen.add(nxt)
                        q.append((nxt, depth + 1))

    @staticmethod
    def _group(recs):
        """One record per person per page, holding all of that person's numbers."""
        out, by_name = [], {}
        for r in recs:
            if r.get("_unmatched"):
                out.append(r); continue
            k = r["raw_name"].lower()
            if k in by_name:
                tgt = by_name[k]
                have = {re.sub(r"\D", "", p["raw"])[-10:] for p in tgt["phones"]}
                tgt["phones"] += [p for p in r["phones"] if re.sub(r"\D", "", p["raw"])[-10:] not in have]
                for f in ("city", "state", "zip"):
                    tgt[f] = tgt.get(f) or r.get(f)
            else:
                by_name[k] = r; out.append(r)
        return out

    # ------------------------------------------------------------ extraction
    def extract(self, soup, url):
        site = self._site_name(soup, url)
        emitted = set()
        # 1) Structured data (schema.org JSON-LD)
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(s.string or "")
            except Exception:
                continue
            for obj in _walk(data):
                t = obj.get("@type")
                t = " ".join(t) if isinstance(t, list) else (t or "")
                if any(x in t for x in ("Person", "RealEstateAgent")) and obj.get("name") and obj.get("telephone"):
                    if names.split_name(obj["name"]):
                        key = (obj["name"].lower(), re.sub(r"\D", "", str(obj["telephone"]))[-10:])
                        if key in emitted:
                            continue
                        emitted.add(key)
                        addr = obj.get("address") or {}
                        if isinstance(addr, list):
                            addr = addr[0] if addr else {}
                        yield self._rec(obj["name"], str(obj["telephone"]), "unknown", "high", url, site,
                                        addr.get("addressLocality") if isinstance(addr, dict) else None,
                                        addr.get("addressRegion") if isinstance(addr, dict) else None,
                                        addr.get("postalCode") if isinstance(addr, dict) else None)
        # 2) Visual cards: phone + exactly one person name in the same block
        for el, raw in self._phone_elements(soup):
            card, person = self._card_for(el)
            digits = re.sub(r"\D", "", raw)[-10:]
            if person is None:
                ctx_txt = el.get_text(" ", strip=True) if hasattr(el, "get_text") else ""
                if phones.label_type(ctx_txt[: ctx_txt.find(raw)] if raw in ctx_txt else ctx_txt) == "fax":
                    continue
                yield {"raw_name": None, "_unmatched": True, "business_name": site, "source_url": url,
                       "phones": [{"raw": raw, "status": "publicly-listed", "match_confidence": "low"}]}
                continue
            key = (person.lower(), digits)
            if key in emitted:
                continue
            emitted.add(key)
            text = card.get_text(" ", strip=True)
            ptype = self._label(text, digits, el)
            if ptype == "fax":
                continue
            loc = LOC_RE.search(text)
            yield self._rec(person, raw, ptype, "high", url, site,
                            loc.group(1) if loc else None, loc.group(2) if loc else None, loc.group(3) if loc else None)

    def _rec(self, name, raw, ptype, conf, url, site, city, state, zipc):
        return {
            "raw_name": name, "business_name": site, "brokerage": site, "website": f"{urlparse(url).scheme}://{urlparse(url).netloc}",
            "city": city, "state": state or self.params.get("state"), "zip": zipc,
            "category": self.params.get("category"), "occupation": self.params.get("occupation"),
            "source_url": url,
            "phones": [{"raw": raw, "type": ptype, "type_basis": "label on source page" if ptype != "unknown" else None,
                        "status": "publicly-listed", "match_confidence": conf, "source_url": url}],
        }

    def _phone_elements(self, soup):
        out, seen_ids = [], set()
        for a in soup.select('a[href^="tel:"]'):
            out.append((a, a["href"][4:]))
            seen_ids.add(id(a.parent))
        for t in soup.find_all(string=phones.PHONE_RE):
            if t.parent.name in ("script", "style") or id(t.parent) in seen_ids or t.find_parent("a", href=re.compile("^tel:")):
                continue
            for raw, _, _ in phones.find_phones(str(t)):
                out.append((t.parent, raw))
        return out

    def _card_for(self, el):
        """Climb to the smallest ancestor block that contains a person name.
        Return (card, name) if exactly one distinct person name is in it."""
        node = el
        for _ in range(7):
            node = node.parent
            if node is None or node.name in ("body", "html", "[document]"):
                return None, None
            text = node.get_text(" ", strip=True)
            if len(text) > 1500:
                return None, None
            cands = set()
            for c in node.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "strong", "b", "span", "div", "p", "a"]):
                own = c.get_text(" ", strip=True)
                if not own or len(own) > 50:
                    continue
                is_heading = c.name in ("h1", "h2", "h3", "h4", "h5", "h6", "strong", "b")
                hinted = NAME_HINT.search(" ".join(c.get("class", [])) + " " + (c.get("itemprop") or ""))
                if (is_heading or hinted) and names.is_plausible_person_text(own):
                    cands.add(" ".join(own.split()))
            if len(cands) == 1:
                return node, cands.pop()
            if len(cands) > 1:
                return None, None  # ambiguous block: don't guess
        return None, None

    def _label(self, card_text, digits, el):
        # find the number in the card text and look at the words just before it
        flat = card_text
        for m in phones.PHONE_RE.finditer(flat):
            if "".join(m.groups()) == digits:
                return phones.label_type(flat[max(0, m.start() - 25):m.start()])
        return phones.label_type(el.get_text(" ", strip=True) if hasattr(el, "get_text") else "")

    def _site_name(self, soup, url):
        og = soup.find("meta", property="og:site_name")
        if og and og.get("content"):
            return og["content"].strip()
        t = soup.title.get_text(strip=True) if soup.title else ""
        parts = re.split(r"\s[|\-–—]\s", t)
        return (parts[-1] if len(parts) > 1 else t)[:80] or urlparse(url).netloc


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)
