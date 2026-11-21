"""Synthetic names: vendors, banks, product groups, item descriptions and service items.

Serves the assignment's synthetic-data rule (no real company, person, email
address or phone number; ASCII only) and test-set specification rule D2 (a
fresh world for each seed). A vendor or bank name joins a coined stem to a
trade word. A stem joins a start syllable to an ending; the two lists were
chosen so that the joins are not English words or known company names, and
their 720 joins make it unlikely that two worlds share a vendor name. Within a
world the identifier registry keeps every stem and item description unique.
Kestrel Lab Supply and Northway Fasteners, the vendors of the accepted
storyboard, are reserved for the demo world: no draw produces them.
"""

from dataclasses import dataclass

from evals.world.ids import ITEM_DESCRIPTION, NAME_STEM, IdentifierRegistry
from evals.world.rng import Stream

RESERVED_VENDOR_NAMES = ("Kestrel Lab Supply", "Northway Fasteners")

STEM_STARTS = (
    "Ald",
    "Brask",
    "Bryn",
    "Cald",
    "Creld",
    "Dorr",
    "Drav",
    "Eld",
    "Fyr",
    "Gald",
    "Gresk",
    "Hesk",
    "Holv",
    "Ilv",
    "Jorv",
    "Kald",
    "Lorr",
    "Mald",
    "Nyr",
    "Orv",
    "Pell",
    "Quarr",
    "Rusk",
    "Sarn",
    "Tolv",
    "Ulr",
    "Varr",
    "Wend",
    "Yarr",
    "Zell",
)
STEM_ENDINGS = (
    "amere",
    "anor",
    "arrick",
    "aston",
    "avel",
    "eford",
    "elden",
    "emont",
    "enby",
    "endale",
    "erith",
    "esby",
    "estow",
    "ethorn",
    "evale",
    "ewick",
    "imore",
    "inger",
    "ivane",
    "olby",
    "orrow",
    "ourne",
    "umber",
    "ystone",
)
BANK_KINDS = ("Trust Bank", "Savings Bank", "Commerce Bank", "Mutual Bank", "Cooperative Bank")


@dataclass(frozen=True)
class ItemKind:
    """A kind of item and the sizes it comes in."""

    name: str
    sizes: tuple[str, ...]


@dataclass(frozen=True)
class ProductGroup:
    """A product group: its base unit, vendor trade words, item kinds and grades."""

    name: str
    base_uom: str
    trades: tuple[str, ...]
    kinds: tuple[ItemKind, ...]
    grades: tuple[str, ...]


PRODUCT_GROUPS = (
    ProductGroup(
        "Fasteners",
        "EA",
        ("Fasteners", "Fixings"),
        (
            ItemKind("Hex bolt", ("M5", "M6", "M8", "M10", "M12")),
            ItemKind("Socket cap screw", ("M4", "M5", "M6", "M8")),
            ItemKind("Flat washer", ("M6", "M8", "M10", "M12")),
            ItemKind("Nylon lock nut", ("M5", "M6", "M8", "M10")),
            ItemKind("Threaded rod", ("M8", "M10", "M12")),
            ItemKind("Wing nut", ("M5", "M6", "M8")),
        ),
        ("zinc plated", "stainless A2", "stainless A4", "black oxide", "hot-dip galvanized"),
    ),
    ProductGroup(
        "Laboratory consumables",
        "EA",
        ("Lab Supply", "Scientific Supply"),
        (
            ItemKind("Nitrile gloves", ("size S", "size M", "size L", "size XL")),
            ItemKind("Pipette tips", ("10 uL", "200 uL", "1000 uL")),
            ItemKind("Centrifuge tubes", ("15 mL", "50 mL")),
            ItemKind("Petri dishes", ("60 mm", "90 mm", "150 mm")),
            ItemKind("Sample vials", ("2 mL", "4 mL", "20 mL")),
            ItemKind("Filter papers", ("70 mm", "110 mm", "150 mm")),
        ),
        ("sterile", "non-sterile", "low retention", "certified clean"),
    ),
    ProductGroup(
        "Packaging",
        "EA",
        ("Packaging", "Carton Works"),
        (
            ItemKind("Corrugated box", ("300 x 200 x 150 mm", "400 x 300 x 200 mm", "600 x 400 x 400 mm")),
            ItemKind("Mailer bag", ("A4", "A3", "C5")),
            ItemKind("Stretch film", ("450 mm", "500 mm")),
            ItemKind("Packing tape", ("48 mm", "72 mm")),
            ItemKind("Pallet label", ("100 x 150 mm", "A5")),
            ItemKind("Void fill pillow", ("200 x 100 mm", "200 x 200 mm")),
        ),
        ("brown", "white", "recycled", "heavy duty"),
    ),
    ProductGroup(
        "Safety wear",
        "EA",
        ("Safety Supply", "Protective Wear"),
        (
            ItemKind("Safety glasses", ("clear lens", "tinted lens", "anti-fog lens")),
            ItemKind("Ear plugs", ("corded", "uncorded")),
            ItemKind("Cut-resistant gloves", ("size 8", "size 9", "size 10")),
            ItemKind("Hi-vis vest", ("size M", "size L", "size XL")),
            ItemKind("Dust mask", ("FFP2", "FFP3")),
            ItemKind("Hard hat", ("standard", "vented")),
        ),
        ("yellow", "orange", "white", "blue"),
    ),
    ProductGroup(
        "Abrasives",
        "EA",
        ("Abrasives", "Surface Finishing"),
        (
            ItemKind("Sanding disc", ("125 mm", "150 mm")),
            ItemKind("Flap disc", ("115 mm", "125 mm")),
            ItemKind("Cutting wheel", ("115 mm", "230 mm")),
            ItemKind("Sanding belt", ("75 x 533 mm", "100 x 610 mm")),
            ItemKind("Abrasive sheet", ("230 x 280 mm",)),
            ItemKind("Wire brush", ("75 mm", "100 mm")),
        ),
        ("P40", "P80", "P120", "P240", "fine", "coarse"),
    ),
    ProductGroup(
        "Fluid fittings",
        "EA",
        ("Fluid Fittings", "Valve Supply"),
        (
            ItemKind("Elbow fitting", ("1/4 in", "1/2 in", "3/4 in")),
            ItemKind("Ball valve", ("1/2 in", "1 in")),
            ItemKind("Hose clamp", ("16-25 mm", "25-40 mm")),
            ItemKind("Tee fitting", ("1/2 in", "3/4 in")),
            ItemKind("Quick coupler", ("1/4 in", "3/8 in")),
            ItemKind("Pipe nipple", ("1/2 in", "1 in")),
        ),
        ("brass", "stainless steel", "nickel plated", "zinc plated"),
    ),
    ProductGroup(
        "Electrical supplies",
        "EA",
        ("Electrical Supply", "Wiring Goods"),
        (
            ItemKind("Cable tie", ("100 mm", "200 mm", "300 mm")),
            ItemKind("Terminal block", ("4 pole", "12 pole")),
            ItemKind("Heat shrink sleeve", ("3 mm", "6 mm", "12 mm")),
            ItemKind("Cartridge fuse", ("5 A", "10 A", "16 A")),
            ItemKind("Junction box", ("IP55", "IP65")),
            ItemKind("Wire ferrule", ("0.75 mm2", "1.5 mm2", "2.5 mm2")),
        ),
        ("black", "white", "grey", "red"),
    ),
    ProductGroup(
        "Cleaning supplies",
        "EA",
        ("Cleaning Supply", "Janitorial Supply"),
        (
            ItemKind("Floor cleaner", ("1 L", "5 L")),
            ItemKind("Microfiber cloth", ("30 x 30 cm", "40 x 40 cm")),
            ItemKind("Trash bag", ("60 L", "120 L")),
            ItemKind("Hand soap", ("500 mL", "1 L")),
            ItemKind("Paper towel roll", ("2 ply", "3 ply")),
            ItemKind("Degreaser spray", ("400 mL", "750 mL")),
            ItemKind("Glass cleaner", ("500 mL", "5 L")),
            ItemKind("Disinfectant wipes", ("100 count", "200 count")),
            ItemKind("Toilet tissue roll", ("2 ply", "3 ply")),
        ),
        ("unscented", "citrus", "industrial", "eco label"),
    ),
    ProductGroup(
        "Bulk chemicals",
        "KG",
        ("Chemical Supply", "Process Materials"),
        (
            ItemKind("Sodium bicarbonate", ("powder", "granular")),
            ItemKind("Citric acid", ("anhydrous", "monohydrate")),
            ItemKind("Absorbent granules", ("fine", "coarse")),
            ItemKind("Silica gel", ("beads", "crystals")),
            ItemKind("Calcium chloride", ("flakes", "pellets")),
            ItemKind("Activated carbon", ("powder", "pellets")),
            ItemKind("Sodium chloride", ("fine", "coarse")),
            ItemKind("Magnesium sulfate", ("anhydrous", "heptahydrate")),
        ),
        ("technical grade", "food grade", "reagent grade", "industrial grade"),
    ),
    ProductGroup(
        "Tubing and cable",
        "M",
        ("Cable Goods", "Tubing Supply"),
        (
            ItemKind("PVC tubing", ("6 mm", "10 mm", "16 mm")),
            ItemKind("Silicone tubing", ("4 mm", "8 mm")),
            ItemKind("Copper wire", ("1.5 mm2", "2.5 mm2", "4 mm2")),
            ItemKind("Braided hose", ("13 mm", "19 mm")),
            ItemKind("Data cable", ("Cat6", "Cat6A")),
            ItemKind("Polyethylene tubing", ("8 mm", "12 mm")),
        ),
        ("clear", "black", "blue", "red"),
    ),
)


# Service items (test-set specification 3.4.3, P51): recurring services billed
# by the month of service (unit MO, vocab.SERVICE_UNITS), in a product group
# of their own that no goods group, tier table or pack size shares.
SERVICE_GROUP = "Services"
SERVICE_UOM = "MO"
SERVICE_KINDS = (
    "Preventive maintenance service",
    "Calibration service",
    "Equipment rental",
    "Inventory management service",
    "Dispenser maintenance service",
    "Waste collection service",
    "On-site support service",
    "Stock replenishment service",
    "Instrument inspection service",
    "Cylinder rental",
)
SERVICE_PLANS = ("standard", "extended", "priority", "basic", "site", "premium")


def product_group(name: str) -> ProductGroup:
    """The product group with this name."""
    for group in PRODUCT_GROUPS:
        if group.name == name:
            return group
    raise KeyError(f"no product group named {name!r}")


def _coin_stem(stream: Stream) -> str:
    return stream.choice(STEM_STARTS) + stream.choice(STEM_ENDINGS)


def draw_stem(stream: Stream, registry: IdentifierRegistry) -> str:
    """A coined name stem, unique in this world."""
    return registry.draw(NAME_STEM, stream, _coin_stem)


def vendor_name(stem: str, group: ProductGroup, stream: Stream) -> str:
    """A vendor name: a stem and a trade word of the vendor's main product group."""
    name = f"{stem} {stream.choice(group.trades)}"
    if name in RESERVED_VENDOR_NAMES:
        raise ValueError(f"{name} is reserved for the demo world")
    return name


def bank_name(stem: str, stream: Stream) -> str:
    """A clearly fictional bank name: a coined stem and a kind of bank."""
    return f"{stem} {stream.choice(BANK_KINDS)}"


def initials(stem: str) -> str:
    """Three capital letters from a stem, for part-number and invoice prefixes."""
    return stem[:3].upper()


def draw_item_description(group: ProductGroup, stream: Stream, registry: IdentifierRegistry) -> str:
    """An item description of the group, such as "Hex bolt M8 zinc plated", unique in this world."""

    def make(source: Stream) -> str:
        kind = source.choice(group.kinds)
        return f"{kind.name} {source.choice(kind.sizes)} {source.choice(group.grades)}"

    return registry.draw(ITEM_DESCRIPTION, stream, make)


def draw_service_description(stream: Stream, registry: IdentifierRegistry) -> str:
    """A service item description, such as "Calibration service, priority plan, per month", unique in this world."""

    def make(source: Stream) -> str:
        return f"{source.choice(SERVICE_KINDS)}, {source.choice(SERVICE_PLANS)} plan, per month"

    return registry.draw(ITEM_DESCRIPTION, stream, make)
