"""The app's icons: Lucide's shapes (ISC licence), drawn inline so they take the text colour.
Templates call `icon("power")`; the design system lists which icon means what."""

from markupsafe import Markup

PATHS = {
    "home": '<path d="M3 11l9-7 9 7v9a1 1 0 01-1 1h-5v-6h-6v6H4a1 1 0 01-1-1z"/>',
    "plan": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/>'
    '<circle cx="12" cy="12" r="1"/>',
    "ask": '<path d="M12 3l2 5 5 2-5 2-2 5-2-5-5-2 5-2z"/>',
    "devices": '<path d="M9 3v5M15 3v5"/><path d="M6 8h12v4a6 6 0 01-12 0z"/><path d="M12 18v3"/>',
    "power": '<path d="M12 3v9"/><path d="M6.5 7a8 8 0 1011 0"/>',
    "check": '<path d="M5 12l5 5 9-10"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "trend": '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
    "bolt": '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/>'
    '<circle cx="12" cy="12" r="3"/>',
    "tv": '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8"/>',
    "monitor": '<rect x="3" y="4" width="18" height="12" rx="1"/><path d="M12 16v4M8 20h8"/>',
    "battery": '<rect x="3" y="7" width="16" height="10" rx="2"/>'
    '<path d="M21 11v2M10 9l-2 3h4l-2 3"/>',
    "bulb": '<path d="M9 18h6M10 21h4"/>'
    '<path d="M12 3a6 6 0 00-4 10.5c1 1 1 2 1 3h6c0-1 0-2 1-3A6 6 0 0012 3z"/>',
    "box": '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>',
    "flame": '<path d="M12 3c3 4 6 6 6 11a6 6 0 01-12 0c0-3 2-5 3-7 1 2 2 3 3 3 0-3-1-5 0-7z"/>',
    "plug": '<path d="M9 3v5M15 3v5"/><path d="M6 8h12v4a6 6 0 01-12 0z"/><path d="M12 18v3"/>',
    "chevron": '<path d="M9 6l6 6-6 6"/>',
}


def icon(name: str, cls: str = "i") -> Markup:
    """One icon as inline SVG, hidden from screen readers (the label beside it says it)."""
    return Markup(f'<svg class="{cls}" viewBox="0 0 24 24" aria-hidden="true">{PATHS[name]}</svg>')
