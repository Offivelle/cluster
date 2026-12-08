"""Plug-ins: other people's packages that add pages, routes, engines or tools.

A plug-in is an installed Python package that declares an entry point in the
group "orchard.plugins" pointing at ``register(app, context)``. A plug-in that
fails to load is listed with its error and never stops the service.
"""

from __future__ import annotations

from importlib.metadata import entry_points

GROUP = "orchard.plugins"


def load_all(app, context: dict) -> list[dict]:
    loaded = []
    for point in entry_points(group=GROUP):
        try:
            point.load()(app, context)
            loaded.append({"name": point.name, "value": point.value, "loaded": True, "error": None})
        except Exception as err:  # reported on the page, never fatal
            loaded.append({"name": point.name, "value": point.value, "loaded": False,
                           "error": f"{type(err).__name__}: {err}"})
    return loaded
