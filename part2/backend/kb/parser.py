"""Parse the HMO-services HTML pages into structured records.

Each page has: an <h2> category, intro paragraphs, a <ul> of "service: description", one
table of services x HMO with every cell holding "<strong>tier:</strong> benefit<br>" lines,
and two contact lists (phone + extension; phone + URL).

Meaning comes from the HTML structure, never from file names (which contain typos such as
"dentel" and "pragrency"). Text is kept exactly as written, including values that look
inconsistent across tiers; only whitespace is collapsed.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag

from shared.text import normalize_he

HMOS = ("מכבי", "מאוחדת", "כללית")
TIERS = ("זהב", "כסף", "ארד")
_EXTENSION_RE = re.compile(r"שלוחה\s*(\d+)")
_PHONE_RE = re.compile(r"\*?\d[\d-]{3,}\*?")


class KnowledgeBaseError(ValueError):
    """The HTML does not have the expected structure."""


@dataclass(frozen=True)
class BenefitRecord:
    category: str
    service: str
    service_description: str
    hmo: str
    tier: str
    benefit: str

    @property
    def id(self) -> str:
        return f"{self.category}|{self.service}|{self.hmo}|{self.tier}"


@dataclass(frozen=True)
class ContactInfo:
    category: str
    hmo: str
    phones: str  # as written, e.g. "3555* או 1-700-50-53-53 שלוחה 1"
    extension: str
    url: str


@dataclass
class Category:
    name: str
    intro: str
    source_file: str
    services: dict[str, str] = field(default_factory=dict)  # service -> description
    benefits: list[BenefitRecord] = field(default_factory=list)
    contacts: dict[str, ContactInfo] = field(default_factory=dict)  # hmo -> contact


def _text(node: Tag | NavigableString) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ") if isinstance(node, Tag) else str(node)).strip()


def _hmo_of(text: str) -> str | None:
    head = normalize_he(text.split(":", 1)[0])
    return next((h for h in HMOS if h == head), None)


def _parse_cell(cell: Tag) -> dict[str, str]:
    """`<strong>זהב:</strong> חינם<br><strong>כסף:</strong> ...` -> {"זהב": "חינם", ...}."""
    out: dict[str, str] = {}
    current: str | None = None
    parts: list[str] = []
    for node in cell.children:
        if isinstance(node, Tag) and node.name == "strong":
            if current:
                out[current] = " ".join(parts).strip()
            current, parts = _text(node).rstrip(":").strip(), []
        elif isinstance(node, Tag) and node.name == "br":
            continue
        else:
            text = _text(node)
            if text:
                parts.append(text)
    if current:
        out[current] = " ".join(parts).strip()
    return out


def _parse_table(table: Tag, category: str, services: dict[str, str]) -> list[BenefitRecord]:
    rows = table.find_all("tr")
    header = [_text(th) for th in rows[0].find_all(["th", "td"])]
    hmo_columns = {i: h for i, h in enumerate(header) if h in HMOS}
    if set(hmo_columns.values()) != set(HMOS):
        raise KnowledgeBaseError(f"{category}: table header {header} does not list all HMOs")
    records = []
    for row in rows[1:]:
        cells = row.find_all("td")
        service = _text(cells[0])
        for i, hmo in hmo_columns.items():
            tiers = _parse_cell(cells[i])
            if set(tiers) != set(TIERS):
                raise KnowledgeBaseError(f"{category}/{service}/{hmo}: expected tiers {TIERS}, got {list(tiers)}")
            records += [
                BenefitRecord(category, service, services.get(service, ""), hmo, tier, tiers[tier]) for tier in TIERS
            ]
    return records


def _parse_contacts(soup: BeautifulSoup, category: str) -> dict[str, ContactInfo]:
    phones: dict[str, str] = {}
    urls: dict[str, tuple[str, str]] = {}
    for h3 in soup.find_all("h3"):
        ul = h3.find_next_sibling("ul")
        if ul is None:
            continue
        for li in ul.find_all("li", recursive=False):
            hmo = _hmo_of(_text(li))
            if hmo is None:
                continue
            link = li.find("a")
            if link is not None:  # "for more details" list: phone + URL
                phone_match = _PHONE_RE.search(_text(li).split(":", 1)[1])
                urls[hmo] = (phone_match.group() if phone_match else "", link.get("href", "").strip())
            else:  # booking list: phones with extension
                phones[hmo] = _text(li).split(":", 1)[1].strip()
    contacts = {}
    for hmo in HMOS:
        phone_text = phones.get(hmo, "")
        ext = _EXTENSION_RE.search(phone_text)
        main_phone, url = urls.get(hmo, ("", ""))
        contacts[hmo] = ContactInfo(category, hmo, phone_text or main_phone, ext.group(1) if ext else "", url)
    return contacts


def parse_html(html: str, source_file: str = "") -> Category:
    soup = BeautifulSoup(html, "html.parser")
    h2 = soup.find("h2")
    table = soup.find("table")
    if h2 is None or table is None:
        raise KnowledgeBaseError(f"{source_file}: missing <h2> category or services table")
    name = _text(h2)
    intro = " ".join(_text(p) for p in table.find_all_previous("p")[::-1])
    service_list = table.find_previous("ul")
    services = {}
    for li in service_list.find_all("li") if service_list else []:
        service, _, description = _text(li).partition(":")
        services[service.strip()] = description.strip()
    category = Category(name=name, intro=intro, source_file=source_file, services=services)
    category.benefits = _parse_table(table, name, services)
    category.contacts = _parse_contacts(soup, name)
    return category


def load_knowledge_base(directory: Path) -> list[Category]:
    files = sorted(directory.glob("*.html"))
    if not files:
        raise KnowledgeBaseError(f"No HTML files in {directory}")
    return [parse_html(f.read_text(encoding="utf-8"), f.name) for f in files]
