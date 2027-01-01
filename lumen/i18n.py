"""The launcher's language. English text is the key; see `i18n_ar.py`.

Only the TV's own screens are translated. The layout stays left to right in
every language, so the controller's directions always match the screen.
"""

from .i18n_ar import ARABIC

LANGUAGES = {"en": "English", "ar": "العربية"}
_TABLES = {"ar": ARABIC}
_table = {}


def use(language):
    """Switch language. Unknown ones (and English) show the original text."""
    global _table
    _table = _TABLES.get(language, {})


def tr(text, **values):
    """Translate `text`, then fill in its {placeholders}. Text without a
    translation (an app's name, a message from a tool) is returned as it is."""
    text = _table.get(text, text)
    return text.format(**values) if values else text
