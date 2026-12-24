"""Loading the parts `subsystems` in factory.yaml names: `builtin`, `off`, or `package.module:function` of another."""

from __future__ import annotations

import importlib
import importlib.util


class BadPart(RuntimeError):
    pass


def problem(part: str, name: str) -> str | None:
    """Why it can't be loaded, without opening anything."""
    if name == "off":
        return None
    if name == "builtin":
        if importlib.util.find_spec(f"swf_{part}") is None:
            return f"subsystems.{part}: swf-{part} is not installed. Install it, or say `{part}: off`"
        return None
    module, _, make = name.partition(":")
    if not (module and make):
        return f"subsystems.{part}: {name!r} is not builtin, off, or package.module:function"
    try:
        found = getattr(importlib.import_module(module), make, None)
    except Exception as e:  # noqa: BLE001 - somebody else's code
        return f"subsystems.{part}: {module} can't be loaded ({type(e).__name__}: {e})"
    return None if callable(found) else f"subsystems.{part}: {module} has no function {make!r}"


def get(part: str, f, does: type, ours=None):
    """A part that keeps nothing between calls: made once for each factory definition. None when it is off."""
    name = getattr(f.spec.subsystems, part)
    if name == "off":
        return None
    kept = vars(f).setdefault("_parts", {})
    if kept.get(part, ("",))[0] != name:
        if why := problem(part, name):
            raise BadPart(why)
        if name == "builtin":
            made = ours(f) if ours else make(part, f"swf_{part}:make", f.spec, does)
        else:
            made = make(part, name, f.spec, does)
        kept[part] = (name, made)
    return kept[part][1]


def make(part: str, name: str, settings, does: type):
    module, _, fn = name.partition(":")
    made = getattr(importlib.import_module(module), fn)(settings)
    if not isinstance(made, does):
        raise BadPart(f"subsystems.{part}: what {name} gives does not do what a {part} part does")
    return made
