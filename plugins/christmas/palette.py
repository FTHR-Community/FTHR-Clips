"""Winter outdoors and lamplit interiors, with readable secondary text."""
from core.theme_manager import DEFAULT_COLORS

INDOOR = {**DEFAULT_COLORS,
    'BG': '#251d19', 'SURFACE_1': '#2e241e', 'SURFACE_2': '#382c24',
    'SURFACE_3': '#44352a', 'SHELL_BG': '#211a16', 'SHELL_BG_2': '#30251e',
    'SHELL_DIVIDER': '#78624c', 'CARD_BG': '#382c24', 'CARD_BG_HI': '#44352a',
    'CARD_BORDER': '#78624c', 'HAIRLINE': '#5e4d3e', 'BORDER': '#78624c',
    'BORDER_HI': '#d4b38b', 'TEXT': '#fff5e5', 'TEXT_DIM': '#e2ceb4',
    'TEXT_MUTED': '#cbb99f', 'TEXT_GHOST': '#cbb99f', 'ACCENT': '#f2c17b',
    'ACCENT_DIM': '#e9b86d', 'ACCENT_SOFT': '#493722', 'ERROR': '#ffb0a4',
    'ERROR_SOFT': '#502c28', 'WARNING': '#ffcf84', 'SUCCESS': '#b5d9b0',
    'DELETE': '#88453d'}
OUTDOOR = {**INDOOR,
    'BG': '#102331', 'SURFACE_1': '#142b3b', 'SURFACE_2': '#1c3546',
    'SURFACE_3': '#254456', 'SHELL_BG': '#102635', 'SHELL_BG_2': '#193242',
    'SHELL_DIVIDER': '#66899b', 'CARD_BG': '#1c3546', 'CARD_BG_HI': '#254456',
    'CARD_BORDER': '#66899b', 'HAIRLINE': '#3b5a6d', 'BORDER': '#66899b',
    'BORDER_HI': '#b7dfec', 'TEXT': '#f3fbff', 'TEXT_DIM': '#d0e3ed',
    'TEXT_MUTED': '#b6cedc', 'TEXT_GHOST': '#b6cedc', 'ACCENT': '#a8e4ef',
    'ACCENT_DIM': '#a8e4ef', 'ACCENT_SOFT': '#274956'}

CAPTURE = {'CAPTURE_CARD_BG': OUTDOOR['BG'],
    'CAPTURE_CARD_ACCENT': OUTDOOR['ACCENT'], 'CAPTURE_CARD_TEXT': OUTDOOR['TEXT'],
    'CAPTURE_CARD_DIVIDER': OUTDOOR['BORDER'], 'CAPTURE_CARD_STATS_DIM': OUTDOOR['TEXT_DIM'],
    'CAPTURE_CARD_PROGRESS_TRACK': OUTDOOR['SURFACE_2'],
    'CAPTURE_CARD_PROGRESS_FILL': OUTDOOR['ACCENT']}
