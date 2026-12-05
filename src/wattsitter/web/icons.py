"""The app's icons: Lucide's shapes (ISC licence), drawn inline so they take the text colour.
Templates call `icon("power")`; the design system lists which icon means what."""

from markupsafe import Markup, escape

PATHS = {
    "home": '<path d="M3 11l9-7 9 7v9a1 1 0 01-1 1h-5v-6h-6v6H4a1 1 0 01-1-1z"/>',
    "plan": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/>'
    '<circle cx="12" cy="12" r="1"/>',
    "ask": '<path d="M4 5h16v11H9l-5 4z"/>',
    "moon": '<path d="M12 3a6 6 0 009 9 9 9 0 11-9-9z"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0116 0"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>',
    "shield": '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
    "activity": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "chart": '<path d="M3 3v16a2 2 0 002 2h16"/><path d="M18 17V9M13 17V5M8 17v-3"/>',
    "log": '<path d="M15 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V7z"/>'
    '<path d="M14 2v4a2 2 0 002 2h4M10 9H8M16 13H8M16 17H8"/>',
    "phone": '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
    "bell": '<path d="M6 8a6 6 0 0112 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10 21a2 2 0 004 0"/>',
    "settings": '<path d="M12.2 2h-.4a2 2 0 00-2 2v.2a2 2 0 01-1 1.7l-.4.3'
    "a2 2 0 01-2 0l-.2-.1a2 2 0 00-2.7.7"
    "l-.2.4a2 2 0 00.7 2.7l.2.1a2 2 0 011 1.7v.5a2 2 0 01-1 1.7l-.2.1a2 2 0 00-.7 2.7"
    "l.2.4a2 2 0 002.7.7l.2-.1a2 2 0 012 0l.4.3a2 2 0 011 1.7v.2a2 2 0 002 2h.4a2 2 0 002-2"
    "v-.2a2 2 0 011-1.7l.4-.3a2 2 0 012 0l.2.1a2 2 0 002.7-.7l.2-.4a2 2 0 00-.7-2.7"
    "l-.2-.1a2 2 0 01-1-1.7v-.5a2 2 0 011-1.7l.2-.1a2 2 0 00.7-2.7l-.2-.4a2 2 0 00-2.7-.7"
    'l-.2.1a2 2 0 01-2 0l-.4-.3a2 2 0 01-1-1.7V4a2 2 0 00-2-2z"/><circle cx="12" cy="12" r="3"/>',
    "undo": '<path d="M4 12a8 8 0 1 0 3-6.2"/><path d="M4 4v5h5"/>',
    "alert": '<path d="M12 8v5M12 17h.01"/><circle cx="12" cy="12" r="9"/>',
    "down": '<path d="M3 7l6 6 4-4 8 8"/><path d="M15 17h6v-6"/>',
    "devices": '<path d="M9 3v5M15 3v5"/><path d="M6 8h12v4a6 6 0 01-12 0z"/><path d="M12 18v3"/>',
    "power": '<path d="M12 3v9"/><path d="M6.5 7a8 8 0 1011 0"/>',
    "check": '<path d="M5 12l5 5 9-10"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "goal": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/>'
    '<circle cx="12" cy="12" r="1"/>',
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
    "power-off": '<path d="M12 3v9"/><path d="M6.5 7a8 8 0 1011 0"/><path d="M4 4l16 16"/>',
    "grip": '<circle cx="9" cy="6" r="1"/><circle cx="15" cy="6" r="1"/>'
    '<circle cx="9" cy="12" r="1"/><circle cx="15" cy="12" r="1"/>'
    '<circle cx="9" cy="18" r="1"/><circle cx="15" cy="18" r="1"/>',
    "pencil": '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "arrow-up": '<path d="M12 19V5M6 11l6-6 6 6"/>',
    "arrow-down": '<path d="M12 5v14M6 13l6 6 6-6"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 018 0v4"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
    "lines": '<path d="M4 6h16M4 12h16M4 18h10"/>',
    "coins": '<circle cx="8" cy="8" r="6"/><path d="M18.09 10.37A6 6 0 1110.34 18"/>'
    '<path d="M7 6h1v4M16.71 13.88l.7.71-2.82 2.82"/>',
    "leaf": '<path d="M11 20A7 7 0 019.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 '
    '0 5.5-4.78 10-10 10z"/>'
    '<path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"/>',
    "fridge": '<path d="M5 6a4 4 0 014-4h6a4 4 0 014 4v14a2 2 0 01-2 2H7a2 2 0 01-2-2z"/>'
    '<path d="M5 10h14M15 7v6"/>',
    "fan": '<path d="M10.83 16.38a6.08 6.08 0 01-8.62-7l5.41 1.45a6.08 6.08 0 017-8.62l-1.45 5.41'
    'a6.08 6.08 0 018.62 7l-5.41-1.45a6.08 6.08 0 01-7 8.62z"/><path d="M12 12v.01"/>',
    "router": '<rect x="2" y="14" width="20" height="8" rx="2"/>'
    '<path d="M6 18h.01M10 18h.01M15 10v4"/>'
    '<path d="M17.84 7.17a4 4 0 00-5.66 0M20.66 4.34a8 8 0 00-11.31 0"/>',
    "pot": '<path d="M2 12h20M20 12v8a2 2 0 01-2 2H6a2 2 0 01-2-2v-8M4 8l16-4"/>'
    '<path d="M8.86 6.78l-.45-1.81a2 2 0 011.45-2.43l1.94-.48a2 2 0 012.43 1.46l.45 1.8"/>',
    "table": '<rect x="3" y="4" width="18" height="16" rx="2"/>'
    '<path d="M3 10h18M3 15h18M9 10v10"/>',
}


def icon(name: str, cls: str = "i", label: str = "") -> Markup:
    """One icon as inline SVG. Hidden from screen readers (the word beside it says it),
    unless it has its own label because no word stands beside it."""
    say = f'role="img" aria-label="{escape(label)}"' if label else 'aria-hidden="true"'
    return Markup(f'<svg class="{cls}" viewBox="0 0 24 24" {say}>{PATHS[name]}</svg>')
