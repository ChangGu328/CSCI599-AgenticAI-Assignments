"""Synthetic names: vendors, banks, product groups, item descriptions and service items.

Serves the assignment's synthetic-data rule (no real company, person, email
address or phone number; ASCII only), test-set specification rule D2 (a fresh
world for each seed) and rule H3 with P49 (no class cue in a task input, a
task identifier or a task record). A vendor or bank name joins a coined stem to
a trade word. A stem joins a start syllable to an ending; the two lists were
chosen so that the joins are not English words or known company names, and
their 720 joins make it unlikely that two worlds share a vendor name. Within a
world the identifier registry keeps every stem and item description unique.
Kestrel Lab Supply and Northway Fasteners, the vendors of the accepted
storyboard, are reserved for the demo world: no draw produces them.

Vendor, bank and item names are printed on invoices and stored in task
records, so the vocabulary keeps two kinds of word out:

- class cues, out of every pool: no name of a class of specification Section
  6 (Clean, Duplicate, Volume tier and the others) or its designation C01 to
  C12, no exception code of 3.4.1 and no variant id of 6.0, in any letter
  case, as a word or as a phrase with spaces, hyphens or underscores between
  its words;
- words that read as a pack factor next to a pack unit, out of the item
  descriptions: no count ("100 count") and no container word (box, case,
  pack, bag, roll, carton, tube, bottle, vial and the like), so that no
  description of an item billed in a pack unit (class C10 and the sequences)
  suggests a conversion factor.

A description is "<kind> <size> <grade>": the kind first, so that a reader can
tell the kind by the description's start (classes/sequences.py does). Sizes
are mostly dimensions, whose digits the near-duplicate rule masks. No size of
a weighed (KG) item states a weight and no size of a measured (M) item states
a length in meters (its sizes are forms, diameters, cross-sections and cable
types), which would read as the content of a bag or a roll.

Drawing is total (ids.DrawOrder): every vendor takes the descriptions of a
group in its own order, drawn from its stream, skipping those another item
holds, so a draw fails, with ids.WorldDrawError, only when every description
of the group is taken. Each group holds at least three times the largest
demand measured with 40 vendors that all sell a second group, and more than
the most that 40 vendors can ever take (4 main catalogs of at most 12 items
and 36 second catalogs of at most 6), so no world of 40 vendors exhausts one.
"""

from dataclasses import dataclass
from functools import cache, cached_property

from evals.world.ids import ITEM_DESCRIPTION, NAME_STEM, DrawOrder, IdentifierRegistry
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

    def descriptions(self) -> tuple[str, ...]:
        """Every item description of the group, "<kind> <size> <grade>", in table order."""
        return self._descriptions

    @cached_property
    def _descriptions(self) -> tuple[str, ...]:
        # Composed once per group: every vendor's catalog draw walks them.
        return tuple(
            f"{kind.name} {size} {grade}" for kind in self.kinds for size in kind.sizes for grade in self.grades
        )


def _sizes(unit: str, *values: str) -> tuple[str, ...]:
    """Sizes that share a unit, such as ("10 uL", "20 uL")."""
    return tuple(f"{value} {unit}" for value in values)


def _named(prefix: str, *values: str) -> tuple[str, ...]:
    """Sizes that share a leading word, such as ("size S", "size M")."""
    return tuple(f"{prefix} {value}" for value in values)


PRODUCT_GROUPS = (
    ProductGroup(
        "Fasteners",
        "EA",
        ("Fasteners", "Fixings"),
        (
            ItemKind("Hex bolt", ("M5", "M6", "M8", "M10", "M12", "M14", "M16", "M20", "M24")),
            ItemKind("Socket cap screw", ("M3", "M4", "M5", "M6", "M8", "M10", "M12", "M16")),
            ItemKind("Flat washer", ("M4", "M5", "M6", "M8", "M10", "M12", "M16", "M20")),
            ItemKind("Nylon lock nut", ("M4", "M5", "M6", "M8", "M10", "M12", "M16")),
            ItemKind("Threaded rod", ("M6", "M8", "M10", "M12", "M16", "M20")),
            ItemKind("Wing nut", ("M4", "M5", "M6", "M8", "M10", "M12")),
            ItemKind("Hex nut", ("M4", "M5", "M6", "M8", "M10", "M12", "M16", "M20")),
            ItemKind("Spring washer", ("M4", "M5", "M6", "M8", "M10", "M12", "M16")),
            ItemKind("Countersunk screw", ("M3", "M4", "M5", "M6", "M8", "M10")),
            ItemKind("Coach screw", ("M6", "M8", "M10", "M12")),
        ),
        ("zinc plated", "stainless A2", "stainless A4", "black oxide", "hot-dip galvanized", "yellow zinc"),
    ),
    ProductGroup(
        "Laboratory consumables",
        "EA",
        ("Lab Supply", "Scientific Supply"),
        (
            ItemKind("Nitrile gloves", _named("size", "XS", "S", "M", "L", "XL", "XXL")),
            ItemKind("Pipette tips", _sizes("uL", "10", "20", "50", "100", "200", "300", "1000", "5000")),
            ItemKind("Petri dishes", _sizes("mm", "35", "55", "60", "90", "100", "150")),
            ItemKind("Filter papers", _sizes("mm", "42", "55", "70", "90", "110", "125", "150", "185")),
            ItemKind("Syringe filters", _sizes("mm", "13", "25", "30", "33")),
            ItemKind("Serological pipettes", _sizes("mL", "1", "2", "5", "10", "25", "50")),
            ItemKind("Transfer pipettes", _sizes("mL", "1", "3", "5", "7")),
            ItemKind("Microscope slides", _sizes("mm", "25 x 75", "26 x 76", "50 x 75")),
            ItemKind("Cover slips", _sizes("mm", "18 x 18", "22 x 22", "24 x 50", "24 x 60")),
            ItemKind("Inoculation loops", _sizes("uL", "1", "10")),
        ),
        (
            "sterile",
            "non-sterile",
            "low retention",
            "gamma irradiated",
            "RNase free",
            "pyrogen free",
            "lab grade",
            "economy grade",
        ),
    ),
    ProductGroup(
        "Packaging",
        "EA",
        ("Packaging", "Carton Works"),
        (
            ItemKind("Stretch film", _sizes("um", "12", "15", "17", "20", "23", "30")),
            ItemKind("Packing tape", _sizes("mm", "24", "36", "48", "50", "72", "75")),
            ItemKind("Shipping label", (*_sizes("mm", "100 x 50", "100 x 100", "100 x 150", "100 x 200"), "A5", "A6")),
            ItemKind("Air cushion", _sizes("mm", "200 x 100", "200 x 150", "200 x 200", "400 x 200")),
            ItemKind("Bubble wrap", _sizes("mm", "300", "500", "750", "1000", "1200", "1500")),
            ItemKind("Edge protector", _sizes("mm", "35 x 35", "50 x 50", "60 x 60", "75 x 75")),
            ItemKind("Strapping band", _sizes("mm", "9", "12", "13", "16", "19")),
            ItemKind("Corrugated sheet", _sizes("mm", "600 x 400", "800 x 600", "1000 x 800", "1200 x 800")),
            ItemKind("Kraft paper", _sizes("mm", "500", "750", "900", "1200")),
            ItemKind("Foam sheet", _sizes("mm", "2", "3", "5", "10")),
            ItemKind("Shrink film", _sizes("um", "15", "19", "25", "38")),
        ),
        ("brown", "white", "clear", "black", "recycled", "heavy duty", "anti-static", "printed"),
    ),
    ProductGroup(
        "Safety wear",
        "EA",
        ("Safety Supply", "Protective Wear"),
        (
            ItemKind("Safety glasses", ("clear lens", "tinted lens", "anti-fog lens", "amber lens", "mirror lens")),
            ItemKind("Ear plugs", _sizes("dB", "SNR 28", "SNR 31", "SNR 33", "SNR 35", "SNR 37")),
            ItemKind("Cut-resistant gloves", _named("size", "6", "7", "8", "9", "10", "11")),
            ItemKind("Hi-vis vest", _named("size", "S", "M", "L", "XL", "XXL", "3XL")),
            ItemKind("Dust mask", ("FFP1", "FFP2", "FFP3")),
            ItemKind("Hard hat", ("standard", "vented", "short peak", "full brim")),
            ItemKind("Safety boots", _named("size", "38", "39", "40", "41", "42", "43", "44", "45", "46", "47")),
            ItemKind("Disposable coverall", _named("size", "S", "M", "L", "XL", "XXL", "3XL")),
            ItemKind("Face shield", _sizes("mm", "200", "250", "300")),
            ItemKind("Work gloves", _named("size", "7", "8", "9", "10", "11")),
        ),
        ("yellow", "orange", "white", "blue", "black", "grey", "green", "red"),
    ),
    ProductGroup(
        "Abrasives",
        "EA",
        ("Abrasives", "Surface Finishing"),
        (
            ItemKind("Sanding disc", _sizes("mm", "50", "75", "115", "125", "150", "180", "225")),
            ItemKind("Flap disc", _sizes("mm", "100", "115", "125", "150", "180")),
            ItemKind("Cutting wheel", _sizes("mm", "76", "100", "115", "125", "180", "230", "300")),
            ItemKind("Sanding belt", _sizes("mm", "50 x 686", "75 x 457", "75 x 533", "100 x 610", "100 x 915")),
            ItemKind("Abrasive sheet", _sizes("mm", "70 x 125", "93 x 230", "115 x 280", "230 x 280")),
            ItemKind("Wire brush", _sizes("mm", "50", "75", "100", "125", "150")),
            ItemKind("Grinding wheel", _sizes("mm", "100", "125", "150", "200", "250")),
            ItemKind("Fibre disc", _sizes("mm", "100", "115", "125", "180")),
            ItemKind("Sanding sponge", _sizes("mm", "70 x 100", "98 x 120", "100 x 125")),
            ItemKind("Polishing mop", _sizes("mm", "75", "100", "150")),
        ),
        ("P40", "P60", "P80", "P120", "P180", "P240", "P320", "fine", "coarse"),
    ),
    ProductGroup(
        "Fluid fittings",
        "EA",
        ("Fluid Fittings", "Valve Supply"),
        (
            ItemKind("Elbow fitting", _sizes("in", "1/8", "1/4", "3/8", "1/2", "3/4", "1")),
            ItemKind("Ball valve", _sizes("in", "1/4", "3/8", "1/2", "3/4", "1", "1-1/4", "1-1/2", "2")),
            ItemKind("Hose clamp", _sizes("mm", "8-12", "10-16", "12-20", "16-25", "20-32", "25-40", "32-50")),
            ItemKind("Tee fitting", _sizes("in", "1/4", "3/8", "1/2", "3/4", "1")),
            ItemKind("Quick coupler", _sizes("in", "1/8", "1/4", "3/8", "1/2")),
            ItemKind("Pipe nipple", _sizes("in", "1/4", "3/8", "1/2", "3/4", "1")),
            ItemKind("Check valve", _sizes("in", "1/4", "1/2", "3/4", "1")),
            ItemKind("Pipe reducer", _sizes("in", "1/2 x 1/4", "3/4 x 1/2", "1 x 3/4")),
            ItemKind("Hose barb", _sizes("mm", "6", "8", "10", "12", "16")),
            ItemKind("Union fitting", _sizes("in", "1/4", "1/2", "3/4", "1")),
        ),
        (
            "brass",
            "stainless steel",
            "nickel plated",
            "zinc plated",
            "carbon steel",
            "PVC",
            "bronze",
            "galvanized steel",
        ),
    ),
    ProductGroup(
        "Electrical supplies",
        "EA",
        ("Electrical Supply", "Wiring Goods"),
        (
            ItemKind("Cable tie", _sizes("mm", "100", "150", "200", "250", "300", "370", "450")),
            ItemKind("Terminal block", _sizes("mm2", "2.5", "4", "6", "10", "16")),
            ItemKind("Heat shrink tubing", _sizes("mm", "1.6", "2.4", "3.2", "4.8", "6.4", "9.5", "12.7")),
            ItemKind("Ceramic fuse", _sizes("A", "1", "2", "4", "5", "6", "10", "13", "16", "20")),
            ItemKind("Circuit breaker", _sizes("A", "6", "10", "16", "20", "25", "32", "40")),
            ItemKind("Wire ferrule", _sizes("mm2", "0.5", "0.75", "1", "1.5", "2.5", "4", "6")),
            ItemKind("Crimp terminal", _sizes("mm2", "1.5", "2.5", "4", "6")),
            ItemKind("Cable gland", ("M12", "M16", "M20", "M25", "M32", "M40")),
            ItemKind("Wire connector", _sizes("mm2", "0.5", "1.5", "2.5", "4")),
            ItemKind("Toggle switch", _sizes("A", "3", "6", "10", "15")),
        ),
        ("black", "white", "grey", "red", "blue", "yellow", "green"),
    ),
    ProductGroup(
        "Cleaning supplies",
        "EA",
        ("Cleaning Supply", "Janitorial Supply"),
        (
            ItemKind("Floor cleaner", (*_sizes("mL", "500", "750"), *_sizes("L", "1", "2", "5", "10", "20"))),
            ItemKind("Microfiber cloth", _sizes("cm", "30 x 30", "32 x 32", "40 x 40", "40 x 50", "50 x 60")),
            ItemKind("Waste liner", _sizes("L", "30", "50", "60", "80", "120", "240")),
            ItemKind("Hand soap", (*_sizes("mL", "250", "300", "500"), *_sizes("L", "1", "5"))),
            ItemKind("Paper towels", _sizes("mm", "200 x 230", "230 x 250", "250 x 330")),
            ItemKind("Degreaser spray", (*_sizes("mL", "400", "500", "750"), "1 L")),
            ItemKind("Glass cleaner", (*_sizes("mL", "500", "750"), *_sizes("L", "1", "5"))),
            ItemKind("Disinfectant wipes", _sizes("cm", "15 x 20", "20 x 20", "20 x 30")),
            ItemKind("Mop head", _sizes("g", "250", "300", "350", "400", "450")),
            ItemKind("Scouring sponge", _sizes("mm", "70 x 100", "95 x 150", "100 x 150")),
            ItemKind("Surface sanitizer", (*_sizes("mL", "500", "750"), *_sizes("L", "1", "5"))),
            ItemKind("Bleach solution", _sizes("L", "1", "2", "5")),
            ItemKind("Air freshener", _sizes("mL", "250", "300", "400")),
        ),
        ("unscented", "citrus", "lavender", "pine", "industrial", "eco label", "hospital grade", "concentrated"),
    ),
    ProductGroup(
        "Bulk chemicals",
        "KG",
        ("Chemical Supply", "Process Materials"),
        (
            ItemKind("Sodium bicarbonate", ("powder", "granules", "crystals", "micronized")),
            ItemKind("Citric acid", ("anhydrous", "monohydrate", "granules", "fine powder")),
            ItemKind("Absorbent granules", ("fine", "medium", "coarse")),
            ItemKind("Silica gel", ("beads", "crystals", "granules", "powder")),
            ItemKind("Calcium chloride", ("flakes", "pellets", "prills", "powder")),
            ItemKind("Activated carbon", ("powder", "pellets", "granules", "extruded")),
            ItemKind("Sodium chloride", ("fine", "coarse", "granules", "pellets")),
            ItemKind("Magnesium sulfate", ("anhydrous", "heptahydrate", "monohydrate")),
            ItemKind("Sodium carbonate", ("light", "dense", "granules")),
            ItemKind("Potassium chloride", ("powder", "crystals", "granules")),
            ItemKind("Calcium carbonate", ("powder", "granules", "chips")),
            ItemKind("Zeolite", ("powder", "granules", "pellets", "beads")),
            ItemKind("Bentonite", ("powder", "granules")),
            ItemKind("Urea", ("prills", "granules", "crystals")),
            ItemKind("Sodium sulfate", ("anhydrous", "decahydrate", "powder")),
            ItemKind("Ammonium sulfate", ("crystals", "granules", "powder")),
        ),
        (
            "technical grade",
            "food grade",
            "reagent grade",
            "industrial grade",
            "pharmaceutical grade",
            "agricultural grade",
            "laboratory grade",
            "feed grade",
        ),
    ),
    ProductGroup(
        "Tubing and cable",
        "M",
        ("Cable Goods", "Tubing Supply"),
        (
            ItemKind("PVC tubing", _sizes("mm", "4", "6", "8", "10", "12", "16", "19", "25")),
            ItemKind("Silicone tubing", _sizes("mm", "2", "3", "4", "6", "8", "10")),
            ItemKind("Copper wire", _sizes("mm2", "0.75", "1", "1.5", "2.5", "4", "6", "10")),
            ItemKind("Braided hose", _sizes("mm", "6", "10", "13", "19", "25")),
            ItemKind("Data cable", ("Cat5e", "Cat6", "Cat6A", "Cat7")),
            ItemKind("Polyethylene tubing", _sizes("mm", "4", "6", "8", "10", "12")),
            ItemKind("Coaxial cable", ("RG6", "RG11", "RG58", "RG59")),
            ItemKind("Flexible conduit", _sizes("mm", "16", "20", "25", "32")),
            ItemKind("Nylon tubing", _sizes("mm", "4", "6", "8", "10")),
            ItemKind("Speaker cable", _sizes("mm2", "0.75", "1.5", "2.5", "4")),
            ItemKind("Garden hose", _sizes("mm", "13", "16", "19")),
        ),
        ("clear", "black", "blue", "red", "white", "grey", "green", "yellow"),
    ),
)


# Service items (test-set specification 3.4.3, P51): recurring services billed
# by the month of service (unit MO, vocab.SERVICE_UNITS), in a product group
# of their own that no goods group, tier table or pack size shares. Each of
# the 40 vendors sells one, so the 120 descriptions are three times the demand.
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
    "Forklift rental",
    "Pest control service",
    "Fire extinguisher inspection",
    "Compressor maintenance service",
    "Uniform laundry service",
    "Water treatment service",
)
SERVICE_PLANS = ("standard", "extended", "priority", "basic", "premium", "weekday", "on-call", "essential")


@cache
def service_descriptions() -> tuple[str, ...]:
    """Every service item description, such as "Calibration service, priority plan, per month", in table order."""
    return tuple(f"{kind}, {plan} plan, per month" for kind in SERVICE_KINDS for plan in SERVICE_PLANS)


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


def description_order(group: ProductGroup, stream: Stream) -> DrawOrder:
    """One vendor's order of the group's item descriptions, drawn from the vendor's stream."""
    return DrawOrder(f"the item descriptions of product group {group.name}", group.descriptions(), stream)


def service_description_order(stream: Stream) -> DrawOrder:
    """One vendor's order of the service item descriptions, drawn from the vendor's stream."""
    return DrawOrder("the service item descriptions", service_descriptions(), stream)


def draw_description(order: DrawOrder, registry: IdentifierRegistry) -> str:
    """The next description of the vendor's order that no item of the world holds, claimed for one item.

    Total: a description another item holds is skipped, and ids.WorldDrawError
    means that every description of the order's pool is taken.
    """
    return registry.draw_in_order(ITEM_DESCRIPTION, order)
