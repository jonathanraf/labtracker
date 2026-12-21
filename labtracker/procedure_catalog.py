"""Which ADA procedure codes become lab cases, and how.

Categories match the user's scope (fixed prosthodontics + removable). Toggle each one with
[sync.categories] in config.toml. Each category also carries a default `restoration` label
and `due_days` offset so an auto-created case starts with sensible values; the lab tech
can still edit anything.

Add or remove codes here as you need them — this is the single source of truth. Keep codes
upper-case and without dots: "D2740", not "d.2740".
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class MaterialOption:
    key: str                 # stable id, used in form values
    label: str               # shown in UI and stored in `material` column
    custom_text: bool = False  # True → render a text input next to the choice
    sent_out: bool = False     # True → this case is going to a 3rd-party lab


# Material lists ------------------------------------------------------------
# Changes here immediately take effect in the new-case form (via embedded JSON) and in the
# procedure_code → material mapping used by the OD sync.

CROWN_VENEER_MATERIALS: tuple[MaterialOption, ...] = (
    MaterialOption("zirconia",           "Zirconia"),
    MaterialOption("lithium_disilicate", "Lithium disilicate (e.max)"),
    MaterialOption("cast_gold",          "Cast gold"),
    MaterialOption("pfm_semi",           "PFM (semi-precious)"),
    MaterialOption("custom",             "Custom", custom_text=True),
)

DENTURE_MATERIALS: tuple[MaterialOption, ...] = (
    MaterialOption("resin_milled_mono",    "Resin · milled monolithic"),
    MaterialOption("resin_milled_split",   "Resin · milled (split file)"),
    MaterialOption("resin_printed_mono",   "Resin · printed monolithic"),
    MaterialOption("resin_printed_split",  "Resin · printed (split file)"),
    MaterialOption("cast_sent_out",        "Cast — sent to 3rd-party lab", sent_out=True),
)

GUARD_MATERIALS: tuple[MaterialOption, ...] = (
    MaterialOption("in_office",   "In-office"),
    MaterialOption("sent_to_lab", "Sent to lab", sent_out=True),
)


@dataclass(frozen=True)
class Category:
    key: str              # matches [sync.categories] toggles in TOML
    label: str            # human name shown in UI
    restoration: str      # default `restoration` on the auto-created case
    due_days: int         # default due date = today + due_days
    codes: frozenset[str]
    materials: tuple[MaterialOption, ...] = ()  # empty = freeform (no filter)


# --- Fixed prosthodontics ---------------------------------------------------

CROWNS = Category(
    key="crowns",
    label="Crowns & veneers",
    restoration="Crown",
    due_days=14,
    codes=frozenset({
        # Resin-based indirect
        "D2710", "D2712",
        # Resin with metal
        "D2720", "D2721", "D2722",
        # Porcelain / ceramic
        "D2740",
        # Porcelain fused to metal
        "D2750", "D2751", "D2752", "D2753",
        # Full-cast metal
        "D2780", "D2781", "D2782", "D2783",
        "D2790", "D2791", "D2792", "D2794",
        # Provisional (lab-made)
        "D2799",
        # Veneers (lab-fabricated)
        "D2961", "D2962",
        # Implant-supported crowns
        "D6058", "D6059", "D6060", "D6061", "D6062", "D6063", "D6064", "D6065",
        "D6066", "D6067", "D6068", "D6069", "D6070", "D6071", "D6072", "D6073",
        "D6074", "D6075", "D6076", "D6077", "D6094",
    }),
    materials=CROWN_VENEER_MATERIALS,
)

BRIDGES = Category(
    key="bridges",
    label="Bridges / FPDs",
    restoration="Bridge",
    due_days=21,
    codes=frozenset({
        # Pontics
        "D6210", "D6211", "D6212", "D6214", "D6240", "D6241", "D6242",
        "D6245", "D6250", "D6251", "D6252",
        # Maryland / resin-bonded retainers
        "D6545", "D6548", "D6549",
        # Retainer crowns (bridge abutments)
        "D6740",
        "D6750", "D6751", "D6752", "D6753",
        "D6780", "D6781", "D6782", "D6783", "D6784",
        "D6790", "D6791", "D6792", "D6793", "D6794",
        # Implant-supported FPD retainers
        "D6075", "D6076", "D6077", "D6194",
    }),
    materials=CROWN_VENEER_MATERIALS,  # bridges use the same material set as crowns
)

# --- Removable --------------------------------------------------------------

DENTURES = Category(
    key="dentures",
    label="Complete dentures",
    restoration="Denture",
    due_days=28,
    codes=frozenset({
        "D5110", "D5120",          # complete upper / lower
        "D5130", "D5140",          # immediate complete upper / lower
        # Overdentures
        "D5863", "D5864", "D5865", "D5866",
    }),
    materials=DENTURE_MATERIALS,
)

PARTIALS = Category(
    key="partials",
    label="Partial dentures",
    restoration="Partial",
    due_days=28,
    codes=frozenset({
        # Acrylic
        "D5211", "D5212", "D5213", "D5214",
        # Cast metal framework
        "D5221", "D5222", "D5223", "D5224",
        "D5225", "D5226", "D5227", "D5228",
        # Flexible-base
        "D5281", "D5282", "D5283", "D5284", "D5286",
        # Interim partials
        "D5820", "D5821",
        # Rebases / relines (sent to lab)
        "D5710", "D5711", "D5720", "D5721",
        "D5730", "D5731", "D5740", "D5741",
        "D5750", "D5751", "D5760", "D5761",
    }),
    materials=DENTURE_MATERIALS,  # partials use the same resin / cast choices as dentures
)

OCCLUSAL_GUARDS = Category(
    key="occlusal_guards",
    label="Occlusal guards",
    restoration="Night guard",
    due_days=14,
    codes=frozenset({
        "D9941",           # fabrication of athletic mouthguard
        "D9944",           # hard appliance, full arch
        "D9945",           # soft appliance, full arch
        "D9946",           # hard appliance, partial arch
        "D7880",           # occlusal orthotic (TMJ)
    }),
    materials=GUARD_MATERIALS,
)

STENTS = Category(
    key="stents",
    label="Stents",
    restoration="Stent",
    due_days=10,
    codes=frozenset({
        "D5982",           # surgical stent
        "D5986",           # fluoride gel carrier
        "D5987",           # commissure splint
        "D5988",           # surgical splint
        "D5992",           # adjust/reline periodontal stent
        "D7991",           # coronoidectomy (uses surgical stent)
    }),
    materials=GUARD_MATERIALS,
)

RETAINERS = Category(
    key="retainers",
    label="Orthodontic retainers",
    restoration="Retainer",
    due_days=10,
    codes=frozenset({
        "D8210", "D8220",      # ortho appliances (generic)
        "D8680",               # orthodontic retention (set of)
        "D8681",               # removable retainer, by prosthodontist
        "D8692",               # replacement retainer
        "D8693",               # rebonding or recementing of ortho retainer
        "D8694",               # repair of fixed retainer
    }),
    materials=GUARD_MATERIALS,
)

ALL_CATEGORIES: tuple[Category, ...] = (
    CROWNS, BRIDGES,
    DENTURES, PARTIALS, OCCLUSAL_GUARDS, STENTS, RETAINERS,
)

CATEGORIES_BY_KEY: dict[str, Category] = {c.key: c for c in ALL_CATEGORIES}


def code_to_category(code: str, enabled_keys: set[str]) -> Category | None:
    """Return the first enabled category this ADA code belongs to, or None."""
    code = (code or "").strip().upper()
    if not code:
        return None
    for cat in ALL_CATEGORIES:
        if cat.key in enabled_keys and code in cat.codes:
            return cat
    return None


def all_enabled_codes(enabled_keys: set[str]) -> list[str]:
    """Flat sorted list of every ADA code the enabled categories cover. Used for the OD query."""
    codes: set[str] = set()
    for cat in ALL_CATEGORIES:
        if cat.key in enabled_keys:
            codes |= cat.codes
    return sorted(codes)


# --- Restoration ↔ category mapping for the manual form --------------------
# The new-case form lets the user pick a restoration (one). Each restoration string here maps
# to the category whose materials show below it.
RESTORATION_TO_CATEGORY: dict[str, Category] = {
    "Crown":            CROWNS,
    "Veneer":           CROWNS,
    "Bridge":           BRIDGES,
    "Inlay / onlay":    CROWNS,
    "Denture":          DENTURES,
    "Partial":          PARTIALS,
    "Night guard":      OCCLUSAL_GUARDS,
    "Stent":            STENTS,
    "Retainer":         RETAINERS,
}

RESTORATION_ORDER: tuple[str, ...] = tuple(RESTORATION_TO_CATEGORY.keys())


def materials_for_restoration(restoration: str) -> tuple[MaterialOption, ...]:
    cat = RESTORATION_TO_CATEGORY.get(restoration)
    return cat.materials if cat else ()


def materials_json() -> dict:
    """Shape consumed by the new-case form's JS: {restoration: [{key,label,custom_text,sent_out}, ...]}."""
    out = {}
    for r, c in RESTORATION_TO_CATEGORY.items():
        out[r] = [
            {"key": m.key, "label": m.label, "custom": m.custom_text, "sent_out": m.sent_out}
            for m in c.materials
        ]
    return out


# --- Arch inference from OD ToothNum / ToothRange --------------------------
# Open Dental uses the Universal Numbering System: teeth 1–16 are the maxillary (upper) arch,
# 17–32 are the mandibular (lower). Occlusal-guard procedures often leave ToothNum blank and
# fill ToothRange like "1-16" or "17-32"; appliances for an arch use these codes too.

def arch_from_od(tooth_num: str | None, tooth_range: str | None) -> str:
    """'Upper' / 'Lower' from OD ToothNum or ToothRange, or '' if unclear."""
    def _bucket(n: int) -> str:
        if 1 <= n <= 16:
            return "Upper"
        if 17 <= n <= 32:
            return "Lower"
        return ""

    for src in (tooth_num, tooth_range):
        if not src:
            continue
        first = str(src).strip().split("-")[0].strip()
        try:
            n = int(first)
        except ValueError:
            continue
        a = _bucket(n)
        if a:
            return a
    return ""
