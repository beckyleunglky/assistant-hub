# hub_config.py — config-driven defaults with optional Google Sheet overrides.
#
# Defaults live here (保底). If a "Hub_Config" sheet exists in a system's
# spreadsheet with rows [key, value] (value may be JSON), those keys override
# the defaults. Reading is cached by GasClient's own cache; a missing or
# unreadable config sheet simply falls back to defaults — never fatal.
import copy
import json

CONFIG_SHEET = "Hub_Config"

DEFAULT_CONFIG = {
    # Genie accounting sub_cat values that mean "company prepaid" and should
    # cross-post to Ops Purchasing. Chan can extend via Hub_Config sheet:
    #   prepaid_categories | ["公司預付", "預付", "墊支"]
    "prepaid_categories": ["CF", "公司預付", "預付", "墊支", "company prepaid", "prepaid"],
    # Category aliases: alias (normalised) -> canonical name.
    "category_aliases": {
        "cf": "CF",
        "公司預付": "CF",
        "預付": "CF",
        "墊支": "CF",
        "company prepaid": "CF",
        "prepaid": "CF",
        "飲食": "食",
        "food": "食",
        "transport": "行",
        "交通": "行",
    },
    # Categories whose records carry money amounts / inventory movement.
    "amount_categories": ["accounting", "purchasing", "maintenance"],
    "inventory_categories": ["inventory"],
    # Sheet names per system (overridable per system via Hub_Config).
    "sheets": {
        "genie": {
            "accounting": "accounting", "intake": "intake", "inventory": "Inventory",
            "health": "medical record", "skincare": "skincare",
            "todo": "to-do", "notes": "notes", "tags": "tags",
        },
        "ops": {
            "maintenance": "Maintenance", "purchasing": "Purchasing",
            "inventory": "Inventory", "todo": "to-do", "notes": "notes",
            "tags": "tags",
        },
    },
    # Ops sheet that receives cross-posted prepaid records.
    "crosspost_target_sheet": "Purchasing",
    # Todo: completed items older than this many days are auto-archived
    # (status -> archived) on load.
    "todo_archive_after_days": 30,
}


def normalize_category(value):
    """Normalise a category label for comparison: trim, collapse spaces,
    lower-case latin. Chinese labels are unaffected apart from spacing."""
    s = str(value or "").strip()
    s = " ".join(s.split())
    return s.lower()


def canonical_category(value, config=None):
    cfg = config or DEFAULT_CONFIG
    norm = normalize_category(value)
    aliases = cfg.get("category_aliases") or {}
    # alias keys are stored already-normalised in defaults, but tolerate
    # un-normalised keys coming from the Sheet.
    for alias, canon in aliases.items():
        if normalize_category(alias) == norm:
            return canon
    return str(value or "").strip()


def is_prepaid_category(value, config=None):
    cfg = config or DEFAULT_CONFIG
    canon = canonical_category(value, cfg)
    prepaid = cfg.get("prepaid_categories") or []
    prepaid_canon = {canonical_category(p, cfg) for p in prepaid}
    prepaid_norm = {normalize_category(p) for p in prepaid}
    return canon in prepaid_canon or normalize_category(value) in prepaid_norm


def _deep_merge(base, override):
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(gas_client=None):
    """Return merged config. Sheet overrides are best-effort: any failure
    (no GAS URL, no Hub_Config sheet, bad JSON) falls back to defaults."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if gas_client is None:
        return cfg
    try:
        result = gas_client.read_sheet_result(CONFIG_SHEET)
        if not result.get("ok"):
            return cfg
        rows = result.get("rows") or []
        overrides = {}
        for row in rows[1:] if rows else []:
            if not row or len(row) < 2:
                continue
            key = str(row[0]).strip()
            if not key or key.lower() in ("key", "鍵", "設定"):
                continue
            raw = row[1]
            if isinstance(raw, str):
                raw = raw.strip()
                try:
                    overrides[key] = json.loads(raw)
                    continue
                except (ValueError, TypeError):
                    overrides[key] = raw
            else:
                overrides[key] = raw
        if overrides:
            cfg = _deep_merge(cfg, overrides)
    except Exception:
        return copy.deepcopy(DEFAULT_CONFIG)
    return cfg
