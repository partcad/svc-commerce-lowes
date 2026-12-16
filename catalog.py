#
# svc-commerce-lowes, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Lowe's categories as PartCAD packages: in each, its products of brands PartCAD has the parts of.

A PartCAD 'basic' repository plugin. Each top-level department Lowe's files
such products under is a dependency of //pub/svc/commerce/lowes - ``hardware``
- served by an enrich of this plugin that names it ('department'), and its
child packages are Lowe's categories below it, as lowes.com has them:

    //pub/svc/commerce/lowes/hardware/structural-hardware/joist-hangers:lus26z

A category with no narrower one lists the products lowes.com lists in it, of
every brand there is a mapping for (catalog/<brand>.json), as they are listed
today - asked of lowes.com and kept for a day - and each one is a part of type
'alias' of the brand's own part of it, with the SKU Lowe's sells it under (the
product ID its page's address ends with):

    lus26z -> //pub/svc/commerce/simpson-strong-tie/us:LUS26

so that 'pc supply quote' of the brand's part finds Lowe's as a place to buy
it. A product of no such brand, or one that is not one of the brand's parts, is
not listed. A product's name is its model number, as a part's name ('lus26z');
naming one needs no request, and searching is answered from the mapping.

What is kept here is what does not change from one day to the next: the
categories (catalog/categories.json) and which of a brand's parts each product
Lowe's sells of it is, by product ID (catalog/<brand>.json). lowes.com turns
automated clients away from where this package was written, so the mapping was
made from its product pages as a web search lists them, and is kept by hand;
where lowes.com turns this plugin away too, a category says so and lists
nothing.

PartCAD runs this script once per key (via runpy), with the key in
``request["key"]``; the answer goes in ``output``.
"""

import glob
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

# When this plugin's answers stopped meaning what they meant before. PartCAD
# keys everything it keeps of this package's answers on it, so raise it with
# any change to what is answered - here or in catalog/.
#
# v1: Lowe's categories, its Simpson Strong-Tie products as aliases.
CACHE_VERSION = 1

HERE = os.path.dirname(os.path.abspath(globals().get("__file__") or "."))
CATALOG = os.path.join(HERE, "catalog")
SITE = "https://www.lowes.com"
USER_AGENT = "Mozilla/5.0 (compatible; PartCAD-lowes/%d; +https://github.com/partcad/svc-commerce-lowes)" % (
    CACHE_VERSION
)
PROVIDER = "//pub/svc/commerce/lowes:lowes"
VENDOR = "lowes"
# Products to a page of a listing, and the most pages one is read from.
PAGE = 24
MAX_PAGES = 10
DAY = 24 * 3600
DEFAULT_LIMIT = 20
MAX_LIMIT = 100

PACK_LABEL = re.compile(r"\((\d[\d,]*)[- ](?:Qty|Pack|Count|Piece|Pieces|Box|Pk)\)", re.IGNORECASE)
PACK_WORDS = re.compile(r"(\d[\d,]*)[- ](?:Pack|Count|Pieces)\b", re.IGNORECASE)
PRODUCT_LINK = re.compile(r"""href=["']((?:https://www\.lowes\.com)?/pd/[^"'?#]*/(\d+))(?:[?#][^"']*)?["']""")
# What a product sold under a code of the store's own is of the brand's part.
WHAT_IT_IS = {
    "pack": "a pack",
    "finish": "another finish",
    "pack+finish": "a pack in another finish",
}

if "request" not in globals():
    request = {"api": "caps"}


class NotFound(Exception):
    pass


# --- what is kept here ----------------------------------------------------------------


def read(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def brands():
    """The brands there is a mapping for: [{brand, id, path, source, products}]."""
    return [
        read(path)
        for path in sorted(glob.glob(os.path.join(CATALOG, "*.json")))
        if os.path.basename(path) != "categories.json"
    ]


def department(name):
    for node in read(os.path.join(CATALOG, "categories.json"))["departments"]:
        if node["slug"] == name:
            return node
    raise NotFound("lowes: Lowe's has no department '%s' here" % name)


def category(root, subfolder):
    node, names = root, [root["name"]]
    for slug in [s for s in subfolder.split("/") if s]:
        for child in node["children"]:
            if child["slug"] == slug:
                node = child
                names.append(child["name"])
                break
        else:
            raise NotFound("lowes: Lowe's has no category '%s' in %s" % (slug, " > ".join(names)))
    return node, names


def slug(model):
    """A part's name for a model number: 'BCS2-2/4Z' -> 'bcs2-2-4z'."""
    return re.sub(r"[^a-z0-9-]+", "-", model.strip().lower().replace("/", "-").replace(".", "-")).strip("-")


# --- lowes.com ----------------------------------------------------------------------------


def cache_dir():
    base = os.environ.get("PARTCAD_LOWES_CATALOG_CACHE")
    if not base:
        base = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "partcad-lowes")
    return base


def fetch(path):
    """The page at 'path' on lowes.com, from a cache of a day; NotFound where lowes.com turns it away."""
    url = SITE + path
    cached = os.path.join(cache_dir(), "pages", hashlib.sha256(url.encode("utf-8")).hexdigest())
    if os.path.exists(cached) and time.time() - os.path.getmtime(cached) < DAY:
        with open(cached, "r", encoding="utf-8") as f:
            return f.read()
    html = None
    for attempt in range(2):
        try:
            answer = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=30)
            with answer:
                html = answer.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                raise NotFound(
                    "lowes: lowes.com turned %s away (HTTP %d): its bot protection does not answer this plugin "
                    "from here; try again later, or from another network" % (url, e.code)
                )
            if e.code < 500:
                raise NotFound("lowes: %s: HTTP %d" % (url, e.code))
        except Exception:  # a reset, a timeout: try again
            pass
        time.sleep(1 + attempt)
    if html is None:
        raise NotFound("lowes: %s could not be fetched" % url)
    if "Access Denied" in html[:2000]:
        raise NotFound("lowes: lowes.com turned %s away: its bot protection answered instead" % url)
    try:
        os.makedirs(os.path.dirname(cached), exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=os.path.dirname(cached))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(html)
        os.replace(temporary, cached)
    except OSError:
        pass  # a cache that cannot be written costs a request, not the answer
    return html


def titles_in(html):
    """{product ID: name} of the products a page's structured data names."""
    titles = {}
    for match in re.finditer(r"""<script\b[^>]*application/ld\+json[^>]*>(.*?)</script>""", html, re.S | re.I):
        try:
            document = json.loads(match.group(1))
        except ValueError:
            continue
        stack = [document]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                stack.extend(node.values())
                url, name = node.get("url") or node.get("@id"), node.get("name")
                found = re.search(r"/pd/[^?#]*/(\d+)", url) if isinstance(url, str) else None
                if found and isinstance(name, str):
                    titles.setdefault(found.group(1), name)
    return titles


def products_in(html):
    """[(product ID, its page, its name or None)] of the products a page of lowes.com links to, in its order."""
    titles = titles_in(html)
    found, seen = [], set()
    for link, product_id in PRODUCT_LINK.findall(html):
        if product_id not in seen:
            seen.add(product_id)
            found.append((product_id, link if link.startswith("https://") else SITE + link, titles.get(product_id)))
    return found


def listing(node, brand):
    """A brand's products in a category, as lowes.com lists them, page by page."""
    address = "/pl/%s/%s/%s-%s" % (node["path"], brand["path"], node["id"], brand["id"])
    found, seen = [], set()
    for number in range(MAX_PAGES):
        page = products_in(fetch(address if not number else "%s?offset=%d" % (address, number * PAGE)))
        new = [p for p in page if p[0] not in seen]
        if not new:
            break
        seen.update(p[0] for p in new)
        found.extend(new)
        if len(page) < PAGE:
            break
    return found


# --- what PartCAD is answered -------------------------------------------------------------


def count_of(title, known):
    for pattern in (PACK_LABEL, PACK_WORDS):
        match = pattern.search(title or "")
        if match:
            return int(match.group(1).replace(",", ""))
    return int(known.get("count") or 1)


def alias(brand, product_id, known, page=None, title=None):
    model = known.get("model") or known["code"]
    desc = title or "%s %s" % (brand["brand"], model)
    if brand["brand"].lower() not in desc.lower():
        desc = "%s %s" % (brand["brand"], desc)
    if known.get("as") in WHAT_IT_IS:
        desc += " (drawn as %s, of which it is %s)" % (known["code"], WHAT_IT_IS[known["as"]])
    config = {
        "type": "alias",
        "source": "%s:%s" % (brand["source"], known["code"]),
        "desc": desc,
        "vendor": VENDOR,
        "sku": str(product_id),
        "count_per_sku": count_of(title, known),
    }
    if page:
        config["url"] = page
    return slug(model), config


def parts_of(products, every):
    """{part name: alias} of the products that are a brand's parts."""
    parts = {}
    for product_id, page, title in products:
        for brand in every:
            known = brand.get("products", {}).get(product_id)
            if known:
                name, config = alias(brand, product_id, known, page, title)
                parts.setdefault(name, config)
    return parts


def meta(node, names):
    return {
        "desc": "Lowe's %s: %s"
        % (
            " > ".join(names),
            (
                "its products of %s, each an alias of the brand's own part" % ", ".join(b["brand"] for b in brands())
                if not node["children"]
                else "its categories " + ", ".join(c["slug"] for c in node["children"])
            ),
        ),
        "url": "%s/pl/%s/%s" % (SITE, node["path"], node["id"]),
        "manufacturable": False,
        "objectKinds": ["part"],
        "searchKinds": ["part"],
        "searchScope": "tree",
        "suppliers": {PROVIDER: {}},
    }


def named(name, every):
    """The part a name is, from the mapping alone: the product of the model number it is a slug of."""
    for brand in every:
        for product_id, known in brand.get("products", {}).items():
            if slug(known.get("model") or known["code"]) == name:
                return alias(brand, product_id, known)[1]
    raise NotFound("lowes: '%s' is no product of a brand PartCAD has the parts of" % name)


def found(text, limit, every):
    """A search answered from the mapping: the products whose model number or part holds what was typed."""
    wanted = text.casefold().replace(" ", "")
    hits = {}
    for brand in every:
        for product_id, known in brand.get("products", {}).items():
            model = known.get("model") or known["code"]
            if wanted in model.casefold() or wanted in known["code"].casefold().replace(" ", ""):
                name, config = alias(brand, product_id, known)
                hits.setdefault(name, config)
    ordered = sorted(hits.items(), key=lambda item: (not item[0].startswith(wanted), item[0]))
    return dict(ordered[:limit])


def query_of(key):
    path, _, query = key.partition("?")
    parts = path.split("/")
    if parts[0] in ("meta", "deps"):
        return {"what": parts[0]}
    if parts[0] == "objects" and len(parts) == 2:
        return {"what": "objects", "kind": parts[1]}
    if parts[0] == "objects" and len(parts) >= 3:
        return {"what": "object", "kind": parts[1], "name": "/".join(parts[2:]).split(";")[0]}
    if parts[0] == "search" and len(parts) == 2:
        params = urllib.parse.parse_qs(query)
        limit = params.get("limit", [None])[0]
        return {"what": "search", "kind": parts[1], "text": params.get("q", [""])[0], "limit": int(limit or 0)}
    return {"what": None}


def answer(request):
    key = request.get("key") or ""
    query = request.get("query")
    root = department(str((request.get("parameters") or {}).get("department") or ""))
    if isinstance(query, dict) and "what" in query:
        subfolder = str(query.get("subfolder") or "").strip("/")
    else:
        # A PartCAD that sends the key alone, prefixed with its subfolder.
        node, steps = root, key.split("/")
        while steps and any(child["slug"] == steps[0] for child in node["children"]):
            node = next(child for child in node["children"] if child["slug"] == steps[0])
            steps = steps[1:]
        subfolder = key[: len(key) - len("/".join(steps))].strip("/")
        query = query_of("/".join(steps))
    node, names = category(root, subfolder)
    what = query.get("what")
    every = brands()
    if what == "meta":
        return meta(node, names)
    if what == "deps":
        return [child["slug"] for child in node["children"]]
    if what == "objects":
        if query.get("kind") != "part" or node["children"]:
            return {}
        parts = {}
        for brand in every:
            parts.update(parts_of(listing(node, brand), every))
        return parts
    if what == "object":
        return named(str(query.get("name") or ""), every) if query.get("kind") == "part" else None
    if what == "search":
        text = str(query.get("text") or "").strip()
        if query.get("kind") != "part" or not text:
            return {}
        return found(text, min(int(query.get("limit") or DEFAULT_LIMIT), MAX_LIMIT), every)
    return None


if __name__ == "get":
    try:
        output = {"result": answer(request)}
    except NotFound as e:
        print(str(e), file=sys.stderr)
        output = {"result": None}

elif __name__ == "caps":
    output = {}

elif __name__ != "__main__":
    raise Exception("Unknown API: {}".format(__name__))
