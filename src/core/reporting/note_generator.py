"""
src/core/reporting/note_generator.py (後方互換用ラッパー)
"""

from .note_prediction_formatter import (
    format_date_str,
    make_horse_reason_summary,
    make_horse_short_comment,
    format_single_race_prediction_for_note,
    generate_note_prediction_articles,
)
from .note_verification_formatter import (
    extract_verification_highlights,
    generate_note_verification_article,
)