from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Mapping

from rapidpy_common.plots import pg

from . import long_core, night_console, operator_dashboard, plot_first, refined_maroon, umn_soft
from .common import DesignHooks
from .umn_soft import resolve_theme

if TYPE_CHECKING:
    from ..app import MainWindow


@dataclass(frozen=True, slots=True)
class DesignSpec:
    number: int
    slug: str
    name: str
    summary: str
    build_ui: Callable[["MainWindow", pg.AxisItem], DesignHooks]
    apply_style: Callable[["MainWindow"], None]
    themes: tuple[str, ...] = ()
    default_theme: str = "light"
    theme_cli_option: str | None = None
    apply_theme: Callable[["MainWindow", str | None], str] | None = None


DESIGNS: dict[int, DesignSpec] = {
    1: DesignSpec(
        number=1,
        slug="refined_maroon",
        name="Refined Maroon",
        summary="UMN maroon and gold liquid-glass look refined with structured sections, compact calibration grid, and balanced plot hierarchy.",
        build_ui=refined_maroon.build_ui,
        apply_style=refined_maroon.apply_style,
    ),
    2: DesignSpec(
        number=2,
        slug="long_core",
        name="Long Core",
        summary="Cream canvas with deep teal top navigation, burnt orange pill actions, rounded glass cards, and soft shadows matching Long Core Control.",
        build_ui=long_core.build_ui,
        apply_style=long_core.apply_style,
    ),
    3: DesignSpec(
        number=3,
        slug="night_console",
        name="Night Console",
        summary="Low-glare dark instrument console for a dim magnetics lab with luminous Okabe-Ito traces, digital meter readouts, and right-hand rack controls.",
        build_ui=night_console.build_ui,
        apply_style=night_console.apply_style,
    ),
    4: DesignSpec(
        number=4,
        slug="plot_first",
        name="Plot First",
        summary="Plot-dominant studio layout with a slim top command toolbar, live telemetry strip, and narrow collapsible settings drawer.",
        build_ui=plot_first.build_ui,
        apply_style=plot_first.apply_style,
    ),
    5: DesignSpec(
        number=5,
        slug="operator_dashboard",
        name="Operator Dashboard",
        summary="At-a-glance mission dashboard featuring a dynamic run-state banner, three per-axis KPI tiles with trend sparklines, and timeline plot below.",
        build_ui=operator_dashboard.build_ui,
        apply_style=operator_dashboard.apply_style,
    ),
    6: DesignSpec(
        number=6,
        slug="umn_soft",
        name="UMN Soft",
        summary="Softened University of Minnesota maroon and gold palette in the Refined Maroon layout with runtime Light and Dark themes.",
        build_ui=umn_soft.build_ui,
        apply_style=umn_soft.apply_style,
        themes=umn_soft.THEMES,
        default_theme=umn_soft.DEFAULT_THEME,
        theme_cli_option=umn_soft.THEME_CLI_OPTION,
        apply_theme=umn_soft.apply_theme,
    ),
}

_BY_SLUG: dict[str, DesignSpec] = {spec.slug: spec for spec in DESIGNS.values()}


def get_design(value: DesignSpec | int | str | None) -> DesignSpec | None:
    """Resolve a design number, slug, or DesignSpec into a DesignSpec or None."""
    if value is None:
        return None
    if isinstance(value, DesignSpec):
        return value
    if isinstance(value, int):
        if value in DESIGNS:
            return DESIGNS[value]
        raise ValueError(f"Unknown VRM design {value!r}; expected 1-{max(DESIGNS)}.")
    raw = str(value).strip().lower()
    if not raw or raw in {"0", "default", "legacy", "none"}:
        return None
    if raw.isdigit():
        num = int(raw)
        if num in DESIGNS:
            return DESIGNS[num]
    if raw in _BY_SLUG:
        return _BY_SLUG[raw]
    valid = ", ".join(f"{n} ({s.slug})" for n, s in DESIGNS.items())
    raise ValueError(f"Unknown VRM design {value!r}; valid designs: {valid}")


def resolve_design(
    cli_value: str | int | None = None,
    env: Mapping[str, str] | None = None,
) -> DesignSpec | None:
    """Resolve design from explicit CLI argument or the VRM_DESIGN environment variable."""
    if cli_value is not None and str(cli_value).strip() != "":
        return get_design(cli_value)
    source = os.environ if env is None else env
    env_val = source.get("VRM_DESIGN")
    if env_val is not None and env_val.strip() != "":
        return get_design(env_val)
    return get_design("umn_soft")


__all__ = ["DESIGNS", "DesignHooks", "DesignSpec", "get_design", "resolve_design", "resolve_theme"]
