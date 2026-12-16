"""Seed/update the curated supplier directory idempotently.

``SUPPLIERS`` keeps the hand-curated 40-supplier tissue list (44 source rows
collapse to 40 because POL-MAK, HANKE and GZP have multiple department rows
which become secondary contacts). The tracked CSV ``data/suppliers_seed.csv``
contains the cleaned 74-supplier public B2B directory (tissue and waste-bag
suppliers); :func:`load_seed_suppliers` merges both sources by supplier name,
with the built-in tissue entries keeping their richer contacts and the CSV
adding the remaining suppliers. Personal contact columns are intentionally not
part of the tracked CSV.

The script can be run repeatedly. It updates matching supplier names in place,
creates missing suppliers and reconciles their contacts, so it never duplicates
the directory. It records one ``SYSTEM_MIGRATION`` audit event with the
created/updated counts.

Examples::

    python scripts/seed_tissue_suppliers.py --dry-run --json
    python scripts/seed_tissue_suppliers.py
    python scripts/seed_tissue_suppliers.py --file data/suppliers_seed.csv
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.config import get_settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import AuditEventType
from src.repositories.master_data_repository import (
    SupplierContactInput,
    SupplierInput,
    SupplierRepository,
)
from src.services.audit_service import AuditService

__all__ = [
    "DEFAULT_CSV",
    "SUPPLIERS",
    "load_seed_suppliers",
    "load_supplier_csv",
    "main",
    "seed",
]

DEFAULT_CSV = _ROOT / "data" / "suppliers_seed.csv"
CSV_COLUMNS = (
    "name",
    "legal_name",
    "email",
    "phone",
    "website",
    "product_categories",
    "street",
    "postal_code",
    "city",
    "country_code",
    "payment_terms",
    "delivery_days",
    "notes",
    "is_active",
)


def _contact(
    name: str,
    role: str,
    *,
    email: str | None = None,
    phone: str | None = None,
    is_primary: bool = False,
) -> SupplierContactInput:
    return SupplierContactInput(
        name=name,
        role=role,
        email=email,
        phone=phone,
        is_primary=is_primary,
    )


def _supplier(
    name: str,
    country_code: str,
    *,
    categories: tuple[str, ...],
    email: str | None = None,
    phone: str | None = None,
    website: str | None = None,
    street: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    notes: str | None = None,
    is_active: bool = True,
    contacts: tuple[SupplierContactInput, ...] | None = None,
    legal_name: str | None = None,
    payment_terms: str | None = None,
    delivery_days: int | None = None,
) -> SupplierInput:
    """Build one supplier and add a generic primary contact when none is given."""

    if contacts is None:
        contacts = (
            _contact(
                "Sales",
                "Sales",
                email=email,
                phone=phone,
                is_primary=True,
            ),
        )
    return SupplierInput(
        name=name,
        legal_name=legal_name,
        email=email,
        phone=phone,
        website=website,
        product_categories=categories,
        street=street,
        postal_code=postal_code,
        city=city,
        country_code=country_code,
        payment_terms=payment_terms,
        delivery_days=delivery_days,
        notes=notes,
        is_active=is_active,
        contacts=contacts,
    )


SUPPLIERS: tuple[SupplierInput, ...] = (
    _supplier(
        "SOFIDEL POLAND Sp. z o.o.",
        "PL",
        email="info@sofidelamerica.com",
        phone="+48 23 674 3100",
        website="https://www.sofidel.com",
        street="ul. Mleczarska 31",
        postal_code="06-400",
        city="Ciechanów",
        categories=("tissue_reels", "private_label"),
        notes=(
            "Products: Tissue reels, Regina, Softis brands. Export DE: Yes. "
            "Italian global company, Consumer market."
        ),
    ),
    _supplier(
        "GŁUCHOŁASKIE ZAKŁADY PAPIERNICZE (GZP)",
        "PL",
        email="zbyt@gzp.com.pl",
        phone="+48 77 4391 911",
        website="https://www.gzp.com.pl",
        street="ul. Gen. Andersa 32",
        postal_code="48-340",
        city="Głuchołazy",
        categories=("paper_towels", "toilet_paper", "facial_tissues"),
        notes=(
            "Products: Paper towels, toilet paper, tissues; ELFI, LINTEO brands. "
            "Export DE: Yes. Biggest Polish manufacturer, 5600 tons/month. "
            "Niedomice plant: ul. Niedomicka 45, 33-132 Niedomice; No answer."
        ),
        contacts=(
            _contact(
                "Head Office Sales",
                "Sales",
                email="zbyt@gzp.com.pl",
                phone="+48 77 4391 911",
                is_primary=True,
            ),
            _contact(
                "Niedomice Sales Department",
                "Sales · ul. Niedomicka 45, 33-132 Niedomice",
                email="sprzedaz@gzp.com.pl",
                phone="+48 14 6458715",
            ),
        ),
    ),
    _supplier(
        "HANKE TISSUE Sp. z o.o.",
        "PL",
        email="hanke.tissue@hanketissue.com.pl",
        phone="+48 95 713 1300",
        website="https://www.hanketissue.pl",
        street="ul. Fabryczna 1",
        postal_code="66-470",
        city="Kostrzyn nad Odrą",
        categories=("facial_tissues", "toilet_paper", "napkins"),
        notes=(
            "Products: Facial tissues, toilet paper, napkins; all tissue products. "
            "Export DE: Yes. German owned (MBB SE), AHA brand. Outreach: called 2 phone "
            "numbers and email sent to 3 emails; direct export contact."
        ),
        contacts=(
            _contact(
                "Hanke Sales",
                "Sales",
                email="hanke.tissue@hanketissue.com.pl",
                phone="+48 95 713 1300",
                is_primary=True,
            ),
            _contact(
                "Łukasz Węsierski",
                "AFH Sales",
                email="lukasz.wesierski.afh@hanketissue.pl",
            ),
            _contact(
                "Tomasz Molczyk",
                "Export Department",
                email="tomasz.molczyk@hanketissue.com.pl",
                phone="+48 95 713 1320",
            ),
        ),
    ),
    _supplier(
        "PAPER PRODUCTS Sp. z o.o.",
        "PL",
        email="sales@paperproducts.pl",
        phone="+48 32 647 81 00",
        website="https://www.paperproducts.pl",
        street="ul. Kolejowa 2",
        postal_code="32-312",
        city="Jaroszowiec",
        categories=("toilet_paper", "paper_towels", "hygiene_paper"),
        notes=(
            "Products: Toilet paper, kitchen towels, AFH. Export DE: Yes. "
            "No answer. Puffi brand for German market."
        ),
    ),
    _supplier(
        "POL-MAK SP. Z O.O.",
        "PL",
        email="sekretariat@pol-mak.com.pl",
        phone="+48 61 654 55 10",
        website="https://www.pol-mak.com",
        street="ul. Stefana Batorego 93",
        postal_code="62-080",
        city="Batorowo",
        categories=("napkins", "tableware", "private_label"),
        notes=(
            "Products: Decorative napkins, cups, plates; all decorative products. "
            "Export DE: Yes. Largest European decorative products, 220M pcs/month. "
            "Direct export contact, 70+ countries. Outreach: phone call and email sent. "
            "For placing orders use order@pol-mak.com.pl."
        ),
        contacts=(
            _contact(
                "Head Office Sales",
                "Sales",
                email="sekretariat@pol-mak.com.pl",
                phone="+48 61 654 55 10",
                is_primary=True,
            ),
            _contact(
                "Export Department",
                "Export",
                email="sekretariat@pol-mak.com.pl",
                phone="+48 61 654 55 50",
            ),
            _contact(
                "Export Orders",
                "Orders",
                email="order@pol-mak.com.pl",
                phone="+48 61 654 55 51",
            ),
        ),
    ),
    _supplier(
        "LAMIX Fabryka Papieru",
        "PL",
        email="lamix@lamix.pl",
        phone="+48 95 751 70 09",
        website="https://www.lamix.pl",
        street="ul. Papiernicza 1",
        postal_code="66-460",
        city="Witnica",
        categories=("paper_towels", "napkins", "toilet_paper"),
        notes=(
            "Products: V-fold towels, rolls, napkins, toilet paper. Export DE: Yes. "
            "Outreach: call tomorrow in the morning. Major exporter."
        ),
    ),
    _supplier(
        "GRIGEO TISSUE Sp. z o.o.",
        "PL",
        email="tissue.PL@grigeo.com",
        phone="+370 5 243 5801",
        website="https://www.grigeo.com",
        street="ul. Niedomicka 45",
        postal_code="33-132",
        city="Niedomice",
        categories=("tissue_reels", "hygiene_paper"),
        notes=(
            "Products: Tissue paper products. Export DE: Yes. Outreach: Call tomorrow, "
            "sent email. Lithuanian company, Poland operations."
        ),
    ),
    _supplier(
        "VELVET CARE (Private Label Tissue)",
        "PL",
        email="kontakt@velvetcare.com",
        phone="+48 46 811 58 91",
        website="https://www.velvetcare.com",
        city="Rawa Mazowiecka",
        categories=("toilet_paper", "paper_towels", "facial_tissues", "private_label"),
        notes=(
            "Products: Toilet paper, towels, facial tissues. Export DE: Yes. "
            "Most recognized brand in Poland, Kimberly-Clark partner."
        ),
    ),
    _supplier(
        "WEPA PROFESSIONAL PIECHOWICE S.A.",
        "PL",
        email="information@wepa.eu",
        phone="+48 75 754 78 00",
        website="https://www.wepa.eu",
        street="ul. Tysiąclecia 49",
        postal_code="58-573",
        city="Piechowice",
        categories=("hygiene_paper", "paper_towels"),
        notes="Products: Professional hygiene paper. Export DE: Yes. German company with Poland factory.",
    ),
    _supplier(
        "WEPA Poland Office (Rzeszów)",
        "PL",
        email="info@wepa.pl",
        phone="+48 17 8642280",
        website="https://info.wepa.pl",
        street="ul. Magazynowa 1A",
        postal_code="35-105",
        city="Rzeszów",
        categories=("hygiene_paper",),
        notes=(
            "Products: All WEPA products. Export DE: Yes. Outreach: no tissues, "
            "no transport to germany. WEPA Poland sales office. Inactive because the "
            "outreach note states no tissues and no transport to Germany."
        ),
        is_active=False,
    ),
    _supplier(
        "METSÄ TISSUE (Poland)",
        "PL",
        email="marketing.cee@metsagroup.com",
        phone="+48 77 541 91 00",
        website="https://www.metsagroup.com/metsatissue",
        categories=("tissue_reels", "packaging_paper"),
        notes=(
            "Products: Tissue papers, greaseproof papers. Export DE: Yes. "
            "Finnish company, major European supplier."
        ),
    ),
    _supplier(
        "P.H.U. DEMPAP",
        "PL",
        phone="+48 660 418 141",
        website="https://www.paperindex.com/profile/p-h-u-dempap",
        city="Szczecin",
        categories=("hygiene_paper",),
        notes=(
            "Products: Tissue paper. Export DE: Yes. Outreach: Via website. Established position in industry."
        ),
    ),
    _supplier(
        "HUCHTEMEIER PAPIER (Poland Office)",
        "PL",
        email="info@huchtemeier.com",
        phone="+49 231 4494 0",
        website="https://www.huchtemeier.com",
        categories=("tissue_reels", "napkins"),
        notes=(
            "Products: Tissue parent reels, napkins. Export DE: Yes. International "
            "network, acquired by Grigeo 2025. German phone +49 231 4494 0; Poland office."
        ),
    ),
    _supplier(
        "ARCTIC PAPER KOSTRZYN",
        "PL",
        email="bill.cunningham@arcticpaper.com",
        phone="+48 605 409 218",
        website="https://www.arcticpaper.com",
        city="Kostrzyn nad Odrą",
        categories=("graphical_paper", "packaging_paper"),
        notes=(
            "Products: Offset paper, packaging papers. Export DE: Yes. Graphical Paper. "
            "Largest offset producer in Poland, 315K tons. Contact Maciej Kadziszewski "
            "for paper enquiries."
        ),
        contacts=(
            _contact(
                "Bill Cunningham",
                "Sales",
                email="bill.cunningham@arcticpaper.com",
                phone="+48 605 409 218",
                is_primary=True,
            ),
            _contact(
                "Maciej Kadziszewski",
                "Sales",
                email="maciej.kadziszewski@arcticpaper.com",
            ),
        ),
    ),
    _supplier(
        "NT PAPER",
        "PL",
        email="bogacki.wojciech@gmail.com",
        phone="+48 606 25 33 00",
        website="https://ntpaper.pl",
        categories=("stocklot_trading",),
        notes=(
            "Products: Stock, siderun, premium paper. Export DE: Yes. Trading company, "
            "serves Poland, Germany, Switzerland."
        ),
    ),
    _supplier(
        "GTP GROUP",
        "PL",
        phone="+48 78 444 1481",
        website="https://www.paperindex.com/profile/gtp-group",
        categories=("stocklot_trading",),
        notes=(
            "Products: Stocklot, excess production papers. Export DE: Yes. "
            "Outreach: Via website. Trading company."
        ),
    ),
    _supplier(
        "DANO TISSUE s.c.",
        "PL",
        phone="+48 886 553 031",
        website="https://www.poland-export.com",
        categories=("hygiene_paper",),
        notes=(
            "Products: Hygiene and sanitary articles. Export DE: Likely. "
            "Outreach: Via Poland-Export directory. Listed in Poland-Export directory."
        ),
    ),
    _supplier(
        "F.P.H.U. FORPAP",
        "PL",
        phone="+48 50 761 30 22",
        website="https://www.poland-export.com",
        categories=("hygiene_paper",),
        notes=(
            "Products: Hygiene and sanitary articles. Export DE: Likely. "
            "Outreach: Via Poland-Export directory. Listed in Poland-Export directory."
        ),
    ),
    _supplier(
        "Fabryka Papieru KACZORY",
        "PL",
        phone="+48 67 284 21 28",
        website="https://www.poland-export.com",
        categories=("hygiene_paper",),
        notes=(
            "Products: Hygiene and sanitary articles. Export DE: Likely. "
            "Outreach: Via Poland-Export directory. Listed in Poland-Export directory."
        ),
    ),
    _supplier(
        "FLESZ Sp. z o.o.",
        "PL",
        phone="+48 22 423 88 66",
        website="https://www.poland-export.com",
        categories=("hygiene_paper",),
        notes=(
            "Products: Hygiene and sanitary articles. Export DE: Likely. "
            "Outreach: Via Poland-Export directory. Listed in Poland-Export directory."
        ),
    ),
    _supplier(
        "Ekoryza",
        "PL",
        phone="+48 694 079 493",
        website="https://www.poland-export.com",
        categories=("hygiene_paper",),
        notes=(
            "Products: Hygiene and sanitary articles. Export DE: Likely. "
            "Outreach: Via Poland-Export directory. Listed in Poland-Export directory."
        ),
    ),
    _supplier(
        "Fripa",
        "DE",
        email="info@fripa.de",
        phone="+49 9371 5020",
        website="https://www.fripa.de/impressum/",
        city="Miltenberg",
        categories=("paper_towels", "toilet_paper"),
        notes=(
            "Products: Hand towels, toilet paper, rolls. Export DE: German sales / "
            "confirm terms. اطلب حساب موزع وأسعار البالتات"
        ),
    ),
    _supplier(
        "Tissue24 / Ruhrfalz",
        "DE",
        email="info@tissue24.com",
        phone="+49 231 84163610",
        website="https://www.tissue24.com/impressum/",
        city="Dortmund",
        categories=("paper_towels", "toilet_paper"),
        notes=(
            "Products: Folded towels, toilet paper, rolls. Export DE: German sales / "
            "confirm terms. مرجع لمقارنة سعر البالتة الجاهزة"
        ),
    ),
    _supplier(
        "Tobi-Paper",
        "DE",
        email="info@tobi-paper.de",
        phone="+49 212 25300556",
        website="https://www.tobi-paper.de/",
        city="Solingen",
        categories=("paper_towels", "toilet_paper"),
        notes=(
            "Products: Paper towels, toilet paper, rolls. Export DE: German sales / "
            "confirm terms. راجع شمول الشحن حسب الصنف والطلب"
        ),
    ),
    _supplier(
        "Essity / Tork",
        "DE",
        email="torkmaster@essity.com",
        phone="+49 621 7784700",
        website="https://www.torkglobal.com/de/de/distributor-finder",
        categories=("paper_towels", "toilet_paper", "napkins"),
        notes=(
            "Products: Hand towels, toilet paper, restaurant napkins. Export DE: German "
            "sales / confirm terms. HQ Sweden. طابق كود المنتج مع موزع المناديل لدى العميل"
        ),
    ),
    _supplier(
        "PAPSTAR",
        "DE",
        website="https://papstar.com/de/sortiment",
        categories=("napkins",),
        notes=(
            "Products: Napkins for restaurants. Export DE: German sales / confirm terms. "
            "أنسب إذا استهدفت المطاعم والكافيهات"
        ),
    ),
    _supplier(
        "Herrmann Betriebshygiene",
        "DE",
        email="info@herrmann-hygiene.de",
        phone="+49 2161 9022360",
        website="https://www.herrmann-hygiene.de/content/kontakt",
        city="Mönchengladbach",
        categories=("paper_towels",),
        notes=(
            "Products: Paper towels. Export DE: German sales / confirm terms. "
            "اطلب عينات وكمية تجربة قبل البالتة"
        ),
    ),
    _supplier(
        "ppd Paperproducts Design",
        "DE",
        email="info@ppd.de",
        phone="+49 2225 99350",
        website="https://paperproductsdesign.de/private-label/",
        city="Meckenheim",
        categories=("napkins", "private_label"),
        notes=(
            "Products: Printed napkins and hospitality. Export DE: German sales / confirm "
            "terms. للمطاعم والهدايا والعلامة الخاصة؛ تصنيع ألماني"
        ),
    ),
    _supplier(
        "Zeus Packaging / Jasmine",
        "IE",
        website="https://global.zeuspackaging.com/verpackungsloesungen/tissue-produktion/?lang=de",
        categories=("hygiene_paper", "private_label"),
        notes=(
            "Products: Hygiene paper for professional and domestic use. Export DE: To be "
            "confirmed. European group; ask about German office and Jasmine/private label. "
            "اسأل عن مكتب ألمانيا وأصناف Jasmine والعلامة الخاصة"
        ),
    ),
    _supplier(
        "Duni",
        "DE",
        email="service@duni.de",
        phone="+49 5461 820",
        website="https://de.duni.com/en/napkins",
        categories=("napkins",),
        notes=(
            "Products: Napkins for restaurants and hospitality. Export DE: German sales / "
            "confirm terms. HQ Sweden. قناة ألمانية. ركز على السفرة عند استهداف المطاعم "
            "(FAQ: https://de.duni.com/en/faq)"
        ),
    ),
    _supplier(
        "Vajda-Papír / Ooops!",
        "HU",
        email="export@vajdapapir.hu",
        phone="+36 1 2839390",
        website="https://www.vajdapapir.hu/contact/hungary-headquarters",
        city="Budapest",
        categories=("hygiene_paper", "paper_towels"),
        notes=(
            "Products: Professional hygiene paper from Ooops! line. Export DE: To be "
            "confirmed. جهة تصدير واضحة؛ أكد أسعار وشحن ألمانيا "
            "(Catalog: https://vajdapapir.hu/dynamic/catalogue/Ooops_Professional_Katalogus_2022.pdf)"
        ),
    ),
    _supplier(
        "Gomà-Camps",
        "ES",
        email="info@gomacamps.com",
        phone="+34 977 876800",
        website="https://www.gomacamps.com/wp-content/uploads/2025/10/GOMA-CAMPS-FactSheet-2025.pdf",
        city="La Riba",
        categories=("hygiene_paper", "napkins"),
        notes=(
            "Products: Hygiene paper and professional napkins. Export DE: To be confirmed. "
            "يتعامل عبر موزعين؛ أكد أهلية الحساب والتصدير لألمانيا"
        ),
    ),
    _supplier(
        "Renova",
        "PT",
        phone="+351 249 830200",
        website="https://renovaonline.net/",
        categories=("hygiene_paper",),
        notes=(
            "Products: Hygiene paper and professional solutions. Export DE: To be "
            "confirmed. اطلب قسم Professional؛ تكلفة التسليم لألمانيا تحتاج عرضاً"
        ),
    ),
    _supplier(
        "Nordvlies",
        "DE",
        email="info@nordvlies.de",
        phone="+49 4532 50500",
        website="https://nordvlies.de/kontakt/",
        city="Bargteheide",
        categories=("paper_towels", "hygiene_paper"),
        notes=(
            "Products: Paper towels and tissue rolls. Export DE: German sales / confirm "
            "terms. قناة ألمانية. حدد الورق لأن لديه أيضاً أقمشة غير منسوجة"
        ),
    ),
    _supplier(
        "Franz Mensch",
        "DE",
        email="verkauf@franz-mensch.de",
        phone="+49 8241 96330",
        website="https://www.franz-mensch.de/unternehmen/service/kataloge",
        city="Buchloe",
        categories=("paper_towels",),
        notes=(
            "Products: Paper towels. Export DE: German sales / confirm terms. "
            "قناة ألمانية. اطلب حساب تاجر وأسعار البالتات"
        ),
    ),
    _supplier(
        "igefa / CLEAN and CLEVER",
        "DE",
        email="info@igefa.de",
        phone="+49 4321 55900",
        website="https://www.igefa.de/markenwelt/clean-and-clever",
        city="Neumünster",
        categories=("paper_towels", "hygiene_paper"),
        notes=(
            "Products: Paper towels. Export DE: German sales / confirm terms. "
            "قناة ألمانية. اسأل صراحة عن شروط إعادة البيع"
        ),
    ),
    _supplier(
        "ABENA",
        "DE",
        email="abena@abena.de",
        phone="+49 34956 3540",
        website="https://www.abena.de/geschaeftskunden/papier/",
        categories=("paper_towels", "waste_bags"),
        notes=(
            "Products: Paper towels and waste management (Abfallmanagement). Export DE: "
            "German sales / confirm terms. HQ Denmark. قناة ألمانية. اطلب قسم "
            "Geschäftskunden وعرض إعادة البيع"
        ),
    ),
    _supplier(
        "HyPaFol",
        "DE",
        email="service@hypafol.de",
        phone="+49 8761 630520",
        website="https://hypafol.de/kontakt/",
        categories=("paper_towels",),
        notes=(
            "Products: Paper towels. Export DE: German sales / confirm terms. "
            "للعينات والشراء الأولي. قارن أسعار الكميات بهامش إعادة البيع"
        ),
    ),
    _supplier(
        "hygi.de",
        "DE",
        email="info@hygi.de",
        phone="+49 2504 8899888",
        website="https://www.hygi.de/",
        city="Telgte",
        categories=("paper_towels",),
        notes=(
            "Products: Paper towels. Export DE: German sales / confirm terms. "
            "مرجع سعر وعينات؛ سعر الموقع ليس بالضرورة سعر موزع"
        ),
    ),
    _supplier(
        "RAJA / RAJAPACK",
        "DE",
        website="https://www.rajapack.de/arbeitsschutz-hygiene/waschraumhygiene_C6060.html",
        categories=("paper_towels", "waste_bags"),
        notes=(
            "Products: Paper towels and waste bags (Müllsäcke). Export DE: German sales / "
            "confirm terms. French group. قناة ألمانية. قارن خصومات الكميات وتكلفة الشحن"
        ),
    ),
)


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_categories(raw: Any) -> tuple[str, ...]:
    text = _clean_text(raw)
    if text is None:
        return ()
    categories: list[str] = []
    for item in text.replace(",", ";").replace("|", ";").split(";"):
        normalized = item.strip().lower().replace(" ", "_").replace("-", "_")
        if normalized and normalized not in categories:
            categories.append(normalized)
    return tuple(categories)


def _parse_bool(raw: Any, *, default: bool = True) -> bool:
    text = _clean_text(raw)
    if text is None:
        return default
    lowered = text.casefold()
    if lowered in {"1", "true", "yes", "y", "active"}:
        return True
    if lowered in {"0", "false", "no", "n", "inactive"}:
        return False
    raise ValueError(f"invalid boolean value {text!r}")


def _parse_delivery_days(raw: Any) -> int | None:
    text = _clean_text(raw)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"invalid delivery_days value {text!r}") from exc


def load_supplier_csv(path: Path | None = None) -> tuple[SupplierInput, ...]:
    """Parse ``data/suppliers_seed.csv`` into validated supplier inputs.

    The CSV deliberately contains public company data only (no personal contact
    columns). Each supplier gets a generic primary ``Sales`` contact built from
    the public company e-mail/phone unless a richer built-in contact list exists.
    """

    source = Path(path) if path is not None else DEFAULT_CSV
    if not source.is_file():
        raise FileNotFoundError(f"supplier seed CSV not found: {source}")
    suppliers: list[SupplierInput] = []
    seen: set[str] = set()
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or "name" not in reader.fieldnames:
            raise ValueError(f"supplier seed CSV is missing the required 'name' column: {source}")
        for line_number, row in enumerate(reader, start=2):
            name = _clean_text(row.get("name"))
            if name is None:
                if any(_clean_text(value) for value in row.values()):
                    raise ValueError(f"supplier seed CSV row {line_number} is missing a name")
                continue
            key = name.casefold()
            if key in seen:
                raise ValueError(f"duplicate supplier name {name!r} in {source}")
            seen.add(key)
            country = (_clean_text(row.get("country_code")) or "").upper()
            if len(country) != 2:
                raise ValueError(
                    f"supplier {name!r} has invalid country_code {row.get('country_code')!r} "
                    f"in row {line_number}"
                )
            categories = _parse_categories(row.get("product_categories"))
            if not categories:
                raise ValueError(f"supplier {name!r} is missing product_categories")
            suppliers.append(
                _supplier(
                    name,
                    country,
                    categories=categories,
                    email=_clean_text(row.get("email")),
                    phone=_clean_text(row.get("phone")),
                    website=_clean_text(row.get("website")),
                    street=_clean_text(row.get("street")),
                    postal_code=_clean_text(row.get("postal_code")),
                    city=_clean_text(row.get("city")),
                    notes=_clean_text(row.get("notes")),
                    is_active=_parse_bool(row.get("is_active")),
                    legal_name=_clean_text(row.get("legal_name")),
                    payment_terms=_clean_text(row.get("payment_terms")),
                    delivery_days=_parse_delivery_days(row.get("delivery_days")),
                )
            )
    return tuple(suppliers)


def load_seed_suppliers(path: Path | None = None) -> tuple[SupplierInput, ...]:
    """Merge the built-in tissue list with the tracked CSV directory.

    Built-in suppliers stay authoritative for their curated contacts/fields,
    while CSV entries add any missing suppliers and can extend categories (for
    example waste-bag coverage discovered in the updated workbook).
    """

    source = Path(path) if path is not None else DEFAULT_CSV
    merged: dict[str, SupplierInput] = {supplier.name.strip().casefold(): supplier for supplier in SUPPLIERS}
    if source.is_file():
        for imported in load_supplier_csv(source):
            key = imported.name.strip().casefold()
            existing = merged.get(key)
            if existing is None:
                merged[key] = imported
                continue
            categories = tuple(dict.fromkeys((*existing.product_categories, *imported.product_categories)))
            if categories != existing.product_categories:
                merged[key] = replace(existing, product_categories=categories)
    return tuple(merged.values())


async def seed(*, dry_run: bool = False, path: Path | None = None) -> dict[str, object]:
    """Upsert the curated supplier set and return a summary."""

    source = Path(path) if path is not None else DEFAULT_CSV
    suppliers = load_seed_suppliers(source)
    summary: dict[str, object] = {
        "file": str(source),
        "total": len(suppliers),
        "active": sum(1 for supplier in suppliers if supplier.is_active),
        "inactive": sum(1 for supplier in suppliers if not supplier.is_active),
        "with_contacts": sum(1 for supplier in suppliers if supplier.contacts),
        "countries": {},
    }
    country_counts: dict[str, int] = {}
    for supplier in suppliers:
        country_counts[supplier.country_code] = country_counts.get(supplier.country_code, 0) + 1
    summary["countries"] = dict(sorted(country_counts.items()))

    if dry_run:
        return summary

    settings = get_settings()
    factory = get_session_factory(settings)
    try:
        async with factory() as session:
            repository = SupplierRepository(session)
            created_views, created_count = await repository.upsert_suppliers(suppliers)
            await AuditService(session).append(
                event_type=AuditEventType.SYSTEM_MIGRATION,
                actor="system:seed_tissue_suppliers",
                entity_type="supplier_directory",
                entity_id="curated-supplier-directory",
                payload={
                    "action": "seed_tissue_suppliers",
                    "total": len(created_views),
                    "created": created_count,
                    "updated": len(created_views) - created_count,
                    "active": sum(1 for supplier in suppliers if supplier.is_active),
                    "inactive": sum(1 for supplier in suppliers if not supplier.is_active),
                    "countries": summary["countries"],
                    "source_file": source.name,
                },
            )
            summary["created"] = created_count
            summary["updated"] = len(created_views) - created_count
            summary["supplier_ids"] = [str(supplier.id) for supplier in created_views]
    finally:
        await dispose_engine()
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_CSV,
        help=f"supplier CSV to import (default: {DEFAULT_CSV.relative_to(_ROOT)})",
    )
    parser.add_argument("--dry-run", action="store_true", help="validate and print the seed summary")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    args = parser.parse_args(argv)
    path: Path = args.file
    if not path.is_file() and path != DEFAULT_CSV:
        print(f"error: supplier seed CSV not found: {path}", file=sys.stderr)
        return 2
    try:
        summary = asyncio.run(seed(dry_run=args.dry_run, path=path))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(
            f"Seeded {summary['total']} suppliers: "
            f"{summary['active']} active, {summary['inactive']} inactive, "
            f"{summary['with_contacts']} with contacts."
        )
        print("Countries: " + json.dumps(summary["countries"], ensure_ascii=False))
        if args.dry_run:
            print("Dry run only; no rows were written.")
        else:
            print(f"Created {summary['created']}, updated {summary['updated']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
