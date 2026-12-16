#
# svc-commerce-lowes, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Tests of catalog.py: Lowe's categories, and its products of a brand PartCAD has the parts of.

lowes.com is a fake here: listing pages that link to their products and name
them in their structured data, as lowes.com's do, and a refusal from its bot
protection. The categories and the mapping are the package's own.
"""

import io
import json
import pathlib
import runpy
import urllib.error
import urllib.parse
import urllib.request

import pytest

PACKAGE = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = PACKAGE / "catalog.py"
HANGERS = "structural-hardware/joist-hangers"
LISTING = "/pl/structural-hardware/joist-hangers/simpson-strong-tie/4294711039-4294965588"


def page(products):
    """A listing page: a link to each product, and its name in the page's structured data."""
    links = "".join(
        '<a href="/pd/%s/%s?idProductFound=false">%s</a>' % (slug, pid, name) for pid, slug, name in products
    )
    items = [
        {"@type": "Product", "name": name, "url": "%s/pd/%s/%s" % ("https://www.lowes.com", slug, pid)}
        for pid, slug, name in products
    ]
    ld = json.dumps({"@context": "https://schema.org", "@type": "ItemList", "itemListElement": items})
    return '<html><script type="application/ld+json">%s</script>%s</html>' % (ld, links)


class FakeLowes:
    def __init__(self):
        self.requested = []
        self.refuse = False
        first = [
            ("1187273", "Simpson-Strong-Tie-LUS26-2-x-6-Double-Shear-Hanger", "Simpson Strong-Tie LUS 2-in x 6-in"),
            ("1203779", "Simpson-Strong-Tie-LUS26Z-Double-Shear-Hanger-Z-Max", "LUS 2-in x 6-in ZMAX Joist Hanger"),
            # Not a product of the mapping.
            ("9999999", "Some-Other-Hanger", "Some other hanger"),
        ] + [("8%06d" % n, "Filler-%d" % n, "Filler %d" % n) for n in range(21)]
        second = [
            ("1002550288", "Simpson-Strong-Tie-A35-2-Pack", "A35 ZMAX Framing Angle (2-Pack)"),
            # Drawn as DTT2Z, a part Simpson Strong-Tie's index refuses: no part here either.
            ("1002708646", "Simpson-Strong-Tie-DTT-2-Pack", "DTT 2-in x 4-in ZMAX Deck Tension Tie (2-Pack)"),
        ]
        self.pages = {LISTING: page(first), LISTING + "?offset=24": page(second)}

    def urlopen(self, request, timeout=None):
        url = request.full_url
        self.requested.append(url)
        if self.refuse:
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b"<TITLE>Access Denied</TITLE>"))
        path = url[len("https://www.lowes.com") :]
        if path not in self.pages:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
        return io.BytesIO(self.pages[path].encode("utf-8"))


@pytest.fixture
def site(monkeypatch, tmp_path):
    fake = FakeLowes()
    monkeypatch.setenv("PARTCAD_LOWES_CATALOG_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(urllib.request, "urlopen", fake.urlopen)
    return fake


@pytest.fixture
def ask(site):
    def ask(key, subfolder="", department="hardware", send_query=True):
        request = {"key": "%s/%s" % (subfolder, key) if subfolder else key, "parameters": {"department": department}}
        if send_query:
            functions = runpy.run_path(str(SCRIPT), run_name="__main__")
            request["query"] = dict(functions["query_of"](key), subfolder=subfolder)
        return runpy.run_path(str(SCRIPT), init_globals={"request": request}, run_name="get")["output"]["result"]

    return ask


def test_the_categories_are_lowes_s(ask):
    assert ask("deps") == ["structural-hardware"]
    assert ask("deps", "structural-hardware") == [
        "angles-brackets-braces",
        "base-cap-hardware",
        "joist-hangers",
        "straps-ties",
    ]
    meta = ask("meta", HANGERS)
    assert meta["url"] == "https://www.lowes.com/pl/structural-hardware/joist-hangers/4294711039"
    assert meta["suppliers"] == {"//pub/svc/commerce/lowes:lowes": {}}


def test_a_category_lists_the_brand_s_products_that_are_its_parts(ask, site):
    parts = ask("objects/part", HANGERS)
    assert list(parts) == ["lus26", "lus26z", "a35"]
    assert parts["lus26"] == {
        "type": "alias",
        "source": "//pub/svc/commerce/simpson-strong-tie/us:LUS26",
        "desc": "Simpson Strong-Tie LUS 2-in x 6-in",
        "vendor": "lowes",
        "sku": "1187273",
        "count_per_sku": 1,
        "url": "https://www.lowes.com/pd/Simpson-Strong-Tie-LUS26-2-x-6-Double-Shear-Hanger/1187273",
    }
    assert parts["lus26z"]["desc"] == (
        "Simpson Strong-Tie LUS 2-in x 6-in ZMAX Joist Hanger (drawn as LUS26, of which it is another finish)"
    )
    assert parts["a35"]["count_per_sku"] == 2 and parts["a35"]["source"].endswith(":A35")
    assert [urllib.parse.urlsplit(u).query for u in site.requested] == ["", "offset=24"]


def test_naming_and_searching_ask_nothing(ask, site):
    lus = ask("objects/part/lus26z")
    assert lus["sku"] == "1203779" and lus["source"].endswith(":LUS26")
    assert lus["desc"] == "Simpson Strong-Tie LUS26Z (drawn as LUS26, of which it is another finish)"
    assert list(ask("search/part?q=LUS2&limit=3", HANGERS)) == ["lus210z", "lus24", "lus24-2"]
    assert ask("objects/part/nothing") is None
    assert site.requested == []


def test_when_lowes_com_turns_the_plugin_away(ask, site, capsys):
    site.refuse = True
    assert ask("objects/part", HANGERS) is None
    assert "its bot protection does not answer this plugin from here" in capsys.readouterr().err


def test_a_partcad_that_sends_the_key_alone(ask):
    assert ask("deps", "structural-hardware", send_query=False)[2] == "joist-hangers"
    assert "lus26" in ask("objects/part", HANGERS, send_query=False)


def test_every_mapped_product_is_a_part_of_the_index_the_mapping_names():
    mapping = json.loads((PACKAGE / "catalog" / "simpson-strong-tie.json").read_text(encoding="utf-8"))
    index = PACKAGE.parent / "svc-commerce-simpson-strong-tie" / "catalogs" / "us.json"
    if not index.exists():
        pytest.skip("no checkout of svc-commerce-simpson-strong-tie beside this one")
    index = json.loads(index.read_text(encoding="utf-8"))
    codes = {p["code"] for p in mapping["products"].values()}
    assert codes <= set(index["parts"])
    # Nor one the index refuses: the catalogue leaves it out, and an alias of it would name nothing.
    assert not codes & set(index.get("refused") or {}), "take the products of refused parts out of the mapping"
