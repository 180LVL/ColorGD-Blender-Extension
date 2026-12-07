"""Preset categories."""
CATEGORIES = (
    ("NATURAL", "Natural", "Clean, neutral corrections"),
    ("CINEMATIC", "Cinematic", "Feature film looks"),
    ("FILM", "Film", "Analog film emulation"),
    ("MOOD", "Mood", "Atmospheric and dramatic looks"),
    ("COMMERCIAL", "Commercial", "Bright, polished advertising looks"),
    ("BW", "Black & White", "Monochrome looks"),
    ("CREATIVE", "Creative", "Stylised looks"),
    ("CUSTOM", "Custom", "Your own presets"),
)
CATEGORY_KEYS = tuple(c[0] for c in CATEGORIES)
CATEGORY_LABELS = {c[0]: c[1] for c in CATEGORIES}
