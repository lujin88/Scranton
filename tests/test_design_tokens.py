"""The design system checks itself (docs/design-system.md, "Checks").

Lu, 2026-11-19: the Activity answer box shipped with its own font size, a bordered field and
outlined buttons, and she was the one who noticed. What can be counted is counted here; the
numbers may only go down."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
CSS = (STATIC / "design-system.css").read_text("utf-8")

# What was already there on 2026-11-19. Lower these when you remove one; never raise them.
RAW_FONT_SIZES = 20      # pixel sizes outside the tokens (16px on phones, a few display numbers)
HEAVY_WEIGHTS = 2        # font-weight 700 (the avatar initial, the toast link)
OUTLINED_BUTTONS = 0     # a button rule with its own "border: 1px solid"


def test_every_token_used_is_defined():
    defined = set()
    for f in STATIC.glob("*.css"):
        defined |= set(re.findall(r"(--ds-[a-z0-9-]+)\s*:", f.read_text("utf-8")))
    used = re.findall(r"var\((--ds-[a-z0-9-]+)\s*(,[^)]*)?\)", CSS)
    missing = sorted({name for name, fallback in used if name not in defined and not fallback})
    assert missing == [], f"used but never defined (they draw nothing): {missing}"


def test_no_new_sizes_weights_or_outlined_buttons():
    raw = re.findall(r"font-size:\s*\d+(?:\.\d+)?px", CSS)
    assert len(raw) <= RAW_FONT_SIZES, f"{len(raw)} raw pixel font sizes; use --ds-fs-xs/sm/md/lg/xl"
    heavy = re.findall(r"font-weight:\s*(?:[789]00|bold)", CSS)
    assert len(heavy) <= HEAVY_WEIGHTS, f"{len(heavy)} weights above 600; the system has 400, 500, 600"
    outlined = re.findall(r"[^\n{}]*button[^{]*\{[^}]*border:\s*1px solid[^}]*\}", CSS)
    assert len(outlined) <= OUTLINED_BUTTONS, f"outlined button: {outlined[0][:80]} … use .sc-btn"


def test_type_box_is_not_the_settings_field():
    # .sc-field is the labelled form field in Settings (scranton.css); the composer-style box is .sc-typebox
    js = "".join(p.read_text("utf-8") for p in STATIC.glob("scranton-nav.js"))
    assert "sc-typebox" in js and 'class="sc-field' not in js


# ---- Design check (Lu, 12-03: "靠自动检查拦错，不靠提醒"; Emil Kowalski's linter idea) ----
# Every CSS file is scanned for five kinds of drift. What was there on 12-04 is in
# tests/design_lint_baseline.json; anything not in it fails here, with how to fix it. Removing an
# old one is always fine: run `python3 tests/test_design_tokens.py --update` to shrink the list.
import json
import sys
from collections import Counter

BASELINE = Path(__file__).resolve().parent / "design_lint_baseline.json"
SPACE_OK = {0, 1, 2, 4, 6, 8, 10, 12, 14, 16, 24, 32, 48}
RADIUS_OK = {0, 8, 10, 14, 16, 18, 999}
FIX = {
    "color": "a colour written out: use a --ds-* token (add one in design-system.css :root if none fits)",
    "space": "spacing off the scale 4·8·12·16·24·32·48 (+6·10·14 for controls): use var(--ds-…)",
    "radius": "radius off the scale: --ds-r-control 8 · row 10 · card 14 · dialog 16 · bubble 18 · pill",
    "font": "pixel font size: use --ds-fs-xs/sm/md/lg/xl",
    "important": "!important: fix the order or the selector instead (three style files fight already)",
}
_PX = re.compile(r"(-?\d+(?:\.\d+)?)px")


def design_findings() -> Counter:
    found = Counter()
    for f in sorted(STATIC.glob("*.css")):
        css = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), f.read_text("utf-8"), flags=re.S)
        for line in css.splitlines():
            t = " ".join(line.split())
            if not t or ":" not in t:
                continue
            for decl in t.split(";"):
                if ":" not in decl or decl.strip().startswith("--"):
                    continue          # a token being defined is where raw values belong
                prop, _, val = decl.partition(":")
                prop = prop.strip().split("{")[-1].strip().lower()
                val = val.strip().rstrip("}").strip()
                kinds = []
                if re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\((?!\s*var\()|\bhsla?\(", val) and prop not in ("content",):
                    kinds.append("color")
                if prop.startswith(("padding", "margin", "gap", "row-gap", "column-gap")):
                    if any(abs(float(n)) not in SPACE_OK for n in _PX.findall(val)):
                        kinds.append("space")
                if prop.startswith("border") and "radius" in prop:
                    if any(abs(float(n)) not in RADIUS_OK for n in _PX.findall(val)):
                        kinds.append("radius")
                if prop == "font-size" and _PX.search(val):
                    kinds.append("font")
                if "!important" in val:
                    kinds.append("important")
                for k in kinds:
                    found[f"{f.name} | {k} | {prop}: {val}"] += 1
    return found


def test_no_new_design_drift():
    base = Counter(json.loads(BASELINE.read_text("utf-8")))
    new = design_findings() - base
    msg = "\n".join(f"  {k}  ×{n}\n    → {FIX[k.split(' | ')[1]]}" for k, n in sorted(new.items())[:20])
    assert not new, f"{sum(new.values())} new design-system slips:\n{msg}"


if __name__ == "__main__" and "--update" in sys.argv:
    cur = design_findings()
    old = Counter(json.loads(BASELINE.read_text("utf-8"))) if BASELINE.exists() else Counter()
    if old and cur - old and "--force" not in sys.argv:
        sys.exit("refusing: that would add new slips to the list (fix them, or --force if Lu agreed)")
    BASELINE.write_text(json.dumps(dict(sorted(cur.items())), ensure_ascii=False, indent=0) + "\n", "utf-8")
    print(f"{sum(cur.values())} kept (was {sum(old.values())})")
