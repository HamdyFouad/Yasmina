"""Seed the curated 40-supplier tissue directory.

This script is intentionally limited to the supplier directory. It refuses to
run when suppliers already exist so it cannot silently duplicate or overwrite
the master data. Clear the supplier directory first (see
``docs/SUPPLIER_RESET.md``) and then run::

    python scripts/seed_tissue_suppliers.py

The dataset contains 39 active suppliers and the inactive
``WEPA Poland Office (Rzeszów)`` row. Locations, websites and product
categories are stored in the supplier master data; every supplier gets one
primary sales contact.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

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

__all__ = ["SUPPLIERS", "main", "seed"]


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
    contact_name: str = "Sales",
    contact_role: str = "Sales",
    contact_email: str | None = None,
    contact_phone: str | None = None,
) -> SupplierInput:
    """Build one supplier with a primary contact."""

    return SupplierInput(
        name=name,
        email=email,
        phone=phone,
        website=website,
        product_categories=categories,
        street=street,
        postal_code=postal_code,
        city=city,
        country_code=country_code,
        notes=notes,
        is_active=is_active,
        contacts=(
            SupplierContactInput(
                name=contact_name,
                role=contact_role,
                email=contact_email if contact_email is not None else email,
                phone=contact_phone if contact_phone is not None else phone,
                is_primary=True,
            ),
        ),
    )


SUPPLIERS: tuple[SupplierInput, ...] = (
    _supplier(
        "ABENA",
        "DK",
        email="abena@abena.de",
        phone="+49 34956 3540",
        website="https://www.abena.de/geschaeftskunden/papier/",
        categories=("Paper towels", "Waste bags", "Hygiene paper"),
        notes="Danish group with German sales; tissue and waste-bag range.",
    ),
    _supplier(
        "ARCTIC PAPER KOSTRZYN",
        "PL",
        email="bill.cunningham@arcticpaper.com",
        phone="+48 605 409 218",
        website="https://www.arcticpaper.com",
        city="Kostrzyn nad Odrą",
        categories=("Offset paper", "Packaging paper"),
        notes="Offset and packaging papers; not a hygiene-tissue producer.",
    ),
    _supplier(
        "DANO TISSUE s.c.",
        "PL",
        phone="+48 886 553 031",
        website="https://www.poland-export.com",
        categories=("Hygiene paper", "Sanitary paper"),
        notes="Directory listing; verify export terms before use.",
    ),
    _supplier(
        "Duni",
        "SE",
        email="service@duni.de",
        phone="+49 5461 820",
        website="https://de.duni.com",
        categories=("Napkins", "Food service"),
        notes="Swedish food-service napkins with German sales.",
    ),
    _supplier(
        "Ekoryza",
        "PL",
        phone="+48 694 079 493",
        website="https://www.poland-export.com",
        categories=("Hygiene paper", "Sanitary paper"),
        notes="Directory listing; verify export terms before use.",
    ),
    _supplier(
        "Essity / Tork",
        "SE",
        email="torkmaster@essity.com",
        phone="+49 621 7784700",
        website="https://www.torkglobal.com/de/de/distributor-finder",
        categories=("Paper towels", "Toilet paper", "Napkins"),
        notes="Swedish group; Tork professional hygiene range.",
    ),
    _supplier(
        "F.P.H.U. FORPAP",
        "PL",
        phone="+48 50 761 30 22",
        website="https://www.poland-export.com",
        categories=("Hygiene paper",),
        notes="Directory listing; verify export terms before use.",
    ),
    _supplier(
        "Fabryka Papieru KACZORY",
        "PL",
        phone="+48 67 284 21 28",
        website="https://www.poland-export.com",
        categories=("Hygiene paper",),
        notes="Directory listing; verify export terms before use.",
    ),
    _supplier(
        "FLESZ Sp. z o.o.",
        "PL",
        phone="+48 22 423 88 66",
        website="https://www.poland-export.com",
        categories=("Hygiene paper",),
        notes="Directory listing; verify export terms before use.",
    ),
    _supplier(
        "Franz Mensch",
        "DE",
        email="verkauf@franz-mensch.de",
        phone="+49 8241 96330",
        website="https://www.franz-mensch.de",
        city="Buchloe",
        categories=("Paper towels", "Waste bags", "Hygiene paper"),
        notes="German distributor; tissue and waste bags.",
    ),
    _supplier(
        "Fripa",
        "DE",
        email="info@fripa.de",
        phone="+49 9371 5020",
        website="https://www.fripa.de",
        city="Miltenberg",
        categories=("Paper towels", "Toilet paper", "Paper rolls"),
        notes="German tissue manufacturer; hand towels, toilet paper and rolls.",
    ),
    _supplier(
        "Gomà-Camps",
        "ES",
        email="info@gomacamps.com",
        phone="+34 977 876800",
        website="https://www.gomacamps.com",
        city="La Riba",
        categories=("Hygiene paper", "Napkins"),
        notes="Spanish tissue and napkin manufacturer.",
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
        categories=("Tissue", "Tissue paper"),
        notes="Lithuanian group with Poland operations; tissue producer.",
    ),
    _supplier(
        "GTP GROUP",
        "PL",
        phone="+48 78 444 1481",
        website="https://www.paperindex.com/profile/gtp-group",
        categories=("Tissue", "Trading"),
        notes="Trading and stocklot paper supplier.",
    ),
    _supplier(
        "GŁUCHOŁASKIE ZAKŁADY PAPIERNICZE (GZP)",
        "PL",
        email="sprzedaz@gzp.com.pl",
        phone="+48 14 6458715",
        website="https://www.gzp.com.pl",
        street="ul. Niedomicka 45",
        postal_code="33-132",
        city="Niedomice",
        categories=("Paper towels", "Toilet paper", "Facial tissues", "Tissue"),
        notes="Polish tissue manufacturer; ELFI and LINTEO brands.",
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
        categories=("Facial tissues", "Toilet paper", "Napkins", "Tissue"),
        notes="German-owned (MBB SE), AHA brand; private label available.",
        contact_name="Tomasz Molczyk",
        contact_role="Export",
        contact_email="tomasz.molczyk@hanketissue.com.pl",
    ),
    _supplier(
        "Herrmann Betriebshygiene",
        "DE",
        email="info@herrmann-hygiene.de",
        phone="+49 2161 9022360",
        website="https://www.herrmann-hygiene.de",
        city="Mönchengladbach",
        categories=("Paper towels", "Waste bags", "Hygiene paper"),
        notes="German hygiene distributor; tissue and waste bags.",
    ),
    _supplier(
        "HUCHTEMEIER PAPIER (Poland Office)",
        "PL",
        email="info@huchtemeier.com",
        phone="+49 231 4494 0",
        website="https://www.huchtemeier.com",
        categories=("Paper reels", "Napkins"),
        notes="German company with a Poland office; parent reels and napkins.",
    ),
    _supplier(
        "hygi.de",
        "DE",
        email="info@hygi.de",
        phone="+49 2504 8899888",
        website="https://www.hygi.de",
        city="Telgte",
        categories=("Paper towels", "Waste bags", "Hygiene paper"),
        notes="German online distributor; tissue and waste bags.",
    ),
    _supplier(
        "HyPaFol",
        "DE",
        email="service@hypafol.de",
        phone="+49 8761 630520",
        website="https://hypafol.de",
        categories=("Paper towels", "Waste bags", "Hygiene paper"),
        notes="German tissue and waste-bag supplier.",
    ),
    _supplier(
        "igefa / CLEAN and CLEVER",
        "DE",
        email="info@igefa.de",
        phone="+49 4321 55900",
        website="https://www.igefa.de",
        city="Neumünster",
        categories=("Paper towels", "Waste bags", "Hygiene paper"),
        notes="German wholesaler; tissue and waste bags.",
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
        categories=("V-fold towels", "Paper rolls", "Napkins", "Toilet paper"),
        notes="Polish tissue manufacturer; V-fold, rolls, napkins and toilet paper.",
    ),
    _supplier(
        "METSÄ TISSUE (Poland)",
        "PL",
        email="marketing.cee@metsagroup.com",
        phone="+48 77 541 91 00",
        website="https://www.metsagroup.com/metsatissue",
        categories=("Tissue paper", "Greaseproof paper"),
        notes="Finnish group with Poland operations; tissue and greaseproof paper.",
    ),
    _supplier(
        "Nordvlies",
        "DE",
        email="info@nordvlies.de",
        phone="+49 4532 50500",
        website="https://nordvlies.de",
        city="Bargteheide",
        categories=("Paper towels", "Tissue rolls"),
        notes="German tissue rolls and towel supplier.",
    ),
    _supplier(
        "NT PAPER",
        "PL",
        email="bogacki.wojciech@gmail.com",
        phone="+48 606 25 33 00",
        website="https://ntpaper.pl",
        categories=("Tissue", "Trading", "Premium paper"),
        notes="Trading company serving Poland, Germany and Switzerland.",
        contact_name="Wojciech Bogacki",
        contact_role="Sales",
        contact_email="bogacki.wojciech@gmail.com",
    ),
    _supplier(
        "P.H.U. DEMPAP",
        "PL",
        phone="+48 660 418 141",
        website="https://www.paperindex.com/profile/p-h-u-dempap",
        city="Szczecin",
        categories=("Tissue paper",),
        notes="Tissue paper supplier; directory listing.",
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
        categories=("Toilet paper", "Kitchen towels", "AFH"),
        notes="Polish tissue producer; Puffi brand for the German market.",
    ),
    _supplier(
        "PAPSTAR",
        "DE",
        website="https://papstar.com/de/sortiment",
        categories=("Napkins", "Food service"),
        notes="German food-service and napkin supplier.",
    ),
    _supplier(
        "POL-MAK SP. Z O.O.",
        "PL",
        email="sekretariat@pol-mak.com.pl",
        phone="+48 61 654 55 50",
        website="https://www.pol-mak.com",
        street="ul. Stefana Batorego 93",
        postal_code="62-080",
        city="Batorowo",
        categories=("Napkins", "Tableware", "Decorated napkins", "Private label"),
        notes=(
            "Polish decorative products and napkins; SEPMRE V-fold production in Iława; "
            "private label available."
        ),
        contact_name="Krzys",
        contact_role="Export",
        contact_email="krzys@pol-mak.com.pl",
    ),
    _supplier(
        "ppd Paperproducts Design",
        "DE",
        email="info@ppd.de",
        phone="+49 2225 99350",
        website="https://paperproductsdesign.de/private-label/",
        city="Meckenheim",
        categories=("Napkins", "Private label", "Food service"),
        notes="German private-label napkins and printed hospitality products.",
    ),
    _supplier(
        "RAJA / RAJAPACK",
        "DE",
        website="https://www.rajapack.de",
        categories=("Paper towels", "Waste bags", "Hygiene paper"),
        notes="French group with German sales; tissue and waste bags.",
    ),
    _supplier(
        "Renova",
        "PT",
        phone="+351 249 830200",
        website="https://renovaonline.net",
        categories=("Hygiene paper", "Professional paper"),
        notes="Portuguese tissue producer; professional range.",
    ),
    _supplier(
        "SOFIDEL POLAND Sp. z o.o.",
        "PL",
        email="info@sofidelamerica.com",
        phone="+48 23 674 3100",
        website="https://www.sofidel.com",
        street="ul. Mleczarska 31",
        postal_code="06-400",
        city="Ciechanów",
        categories=("Tissue reels", "Consumer tissue", "Private label"),
        notes="Italian group with Poland operations; Regina and Softis brands.",
    ),
    _supplier(
        "Tissue24 / Ruhrfalz",
        "DE",
        email="info@tissue24.com",
        phone="+49 231 84163610",
        website="https://www.tissue24.com",
        city="Dortmund",
        categories=("Paper towels", "Toilet paper", "Paper rolls"),
        notes="German tissue distributor; folded towels, toilet paper and rolls.",
    ),
    _supplier(
        "Tobi-Paper",
        "DE",
        email="info@tobi-paper.de",
        phone="+49 212 25300556",
        website="https://www.tobi-paper.de",
        city="Solingen",
        categories=("Paper towels", "Toilet paper", "Paper rolls"),
        notes="German tissue supplier; towels, toilet paper and rolls.",
    ),
    _supplier(
        "Vajda-Papír / Ooops!",
        "HU",
        email="export@vajdapapir.hu",
        phone="+36 1 2839390",
        website="https://www.vajdapapir.hu",
        city="Budapest",
        categories=("Hygiene paper", "Professional tissue"),
        notes="Hungarian tissue producer; Ooops! professional range.",
    ),
    _supplier(
        "VELVET CARE (Private Label Tissue)",
        "PL",
        email="kontakt@velvetcare.com",
        phone="+48 46 811 58 91",
        website="https://www.velvetcare.com",
        city="Rawa Mazowiecka",
        categories=("Toilet paper", "Paper towels", "Facial tissues", "Private label"),
        notes="Polish private-label tissue producer; Kimberly-Clark partner.",
    ),
    _supplier(
        "WEPA Poland Office (Rzeszów)",
        "PL",
        email="info@wepa.pl",
        phone="+48 17 8642280",
        website="https://www.wepa.pl",
        street="ul. Magazynowa 1A",
        postal_code="35-105",
        city="Rzeszów",
        categories=("Hygiene paper", "Professional tissue"),
        notes="Inactive: source notes no tissue supply and no transport to Germany.",
        is_active=False,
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
        categories=("Hygiene paper", "Professional tissue"),
        notes="German company with a Poland factory; professional hygiene paper.",
    ),
    _supplier(
        "Zeus Packaging / Jasmine",
        "EU",
        website="https://global.zeuspackaging.com",
        categories=("Hygiene paper", "Professional tissue", "Private label"),
        notes="European group; professional and private-label tissue.",
    ),
)


async def seed(*, dry_run: bool = False) -> dict[str, object]:
    """Insert the curated supplier set and return a summary."""

    summary: dict[str, object] = {
        "total": len(SUPPLIERS),
        "active": sum(1 for supplier in SUPPLIERS if supplier.is_active),
        "inactive": sum(1 for supplier in SUPPLIERS if not supplier.is_active),
        "with_contacts": sum(1 for supplier in SUPPLIERS if supplier.contacts),
        "countries": {},
    }
    country_counts: dict[str, int] = {}
    for supplier in SUPPLIERS:
        country_counts[supplier.country_code] = country_counts.get(supplier.country_code, 0) + 1
    summary["countries"] = dict(sorted(country_counts.items()))

    if dry_run:
        return summary

    settings = get_settings()
    factory = get_session_factory(settings)
    try:
        async with factory() as session:
            repository = SupplierRepository(session)
            if await repository.count_suppliers() > 0:
                raise SystemExit("Supplier directory is not empty. Clear it before running this seed.")
            created = await repository.create_suppliers(SUPPLIERS)
            await AuditService(session).append(
                event_type=AuditEventType.SYSTEM_MIGRATION,
                actor="system:seed_tissue_suppliers",
                entity_type="supplier_directory",
                entity_id="curated-tissue-40",
                payload={
                    "action": "seed_tissue_suppliers",
                    "total": len(created),
                    "active": sum(1 for supplier in SUPPLIERS if supplier.is_active),
                    "inactive": sum(1 for supplier in SUPPLIERS if not supplier.is_active),
                    "countries": summary["countries"],
                },
            )
            summary["created"] = len(created)
            summary["supplier_ids"] = [str(supplier.id) for supplier in created]
    finally:
        await dispose_engine()
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="validate and print the seed summary")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    args = parser.parse_args()

    summary = asyncio.run(seed(dry_run=args.dry_run))
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(
            f"Seeded {summary['total']} tissue suppliers: "
            f"{summary['active']} active, {summary['inactive']} inactive, "
            f"{summary['with_contacts']} contacts."
        )
        print("Countries: " + json.dumps(summary["countries"], ensure_ascii=False))
        if args.dry_run:
            print("Dry run only; no rows were written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
