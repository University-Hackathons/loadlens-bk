"""Locale-independent keys and trusted notification templates."""

from typing import Literal

from pydantic import BaseModel

Language = Literal["en", "si", "ta"]


def locale(value: str) -> Language:
    """Defensive fallback for stored preferences. API inputs use Language directly."""
    if value == "si":
        return "si"
    if value == "ta":
        return "ta"
    return "en"


class Message(BaseModel):
    key: str
    parameters: dict[str, int | str]
    language: Language
    text: str


# Keep these operational. Health and heat advice require separate native and domain review.
TEMPLATES: dict[str, dict[Language, str]] = {
    "notifications.push": {
        "en": "Open LoadLens to view an update.",
        "si": "යාවත්කාලීනයක් බැලීමට LoadLens විවෘත කරන්න.",
        "ta": "புதிய தகவலைப் பார்க்க LoadLens ஐத் திறக்கவும்.",
    },
    "notifications.wellness_reminder": {
        "en": "Complete today's wellness check-in.",
        "si": "අද ඔබේ සුවතා සටහන සම්පූර්ණ කරන්න.",
        "ta": "இன்றைய நலப் பதிவை நிறைவு செய்யவும்.",
    },
    "notifications.training_reminder": {
        "en": "Record your training session.",
        "si": "ඔබේ පුහුණු සැසිය සටහන් කරන්න.",
        "ta": "உங்கள் பயிற்சி அமர்வைப் பதிவு செய்யவும்.",
    },
    "notifications.session_update": {
        "en": "Your training schedule has changed.",
        "si": "ඔබේ පුහුණු කාලසටහන වෙනස් වී ඇත.",
        "ta": "உங்கள் பயிற்சி அட்டவணை மாறியுள்ளது.",
    },
    "notifications.red_flag": {
        "en": "Review a new priority flag on the squad dashboard.",
        "si": "කණ්ඩායම් පුවරුවේ නව ප්‍රමුඛතා සලකුණ පරීක්ෂා කරන්න.",
        "ta": "அணியின் முகப்பில் உள்ள புதிய முன்னுரிமைக் குறியைப் பார்க்கவும்.",
    },
    "notifications.pain_report": {
        "en": "An athlete shared a new report with you.",
        "si": "ක්‍රීඩකයෙකු ඔබ සමඟ නව වාර්තාවක් බෙදාගෙන ඇත.",
        "ta": "ஒரு விளையாட்டு வீரர் உங்களுடன் புதிய அறிக்கையைப் பகிர்ந்துள்ளார்.",
    },
    "notifications.weekly_summary": {
        "en": "Training sessions logged by the squad for the week of {week_start} — {count}",
        "si": "{week_start} සිට සතිය තුළ කණ්ඩායම සටහන් කළ පුහුණු සැසි ගණන — {count}",
        "ta": "{week_start} தொடங்கும் வாரத்தில் அணி பதிவு செய்த பயிற்சி அமர்வுகள் — {count}",
    },
    "notifications.weekly_summary_unavailable": {
        "en": "Your weekly squad summary is unavailable.",
        "si": "ඔබේ කණ්ඩායමේ සතිපතා සාරාංශය ලබා ගත නොහැක.",
        "ta": "உங்கள் அணியின் வாராந்திரச் சுருக்கம் கிடைக்கவில்லை.",
    },
}


def render(key: str, language: str, **parameters: int | str) -> Message:
    templates = TEMPLATES[key]
    selected = locale(language)
    if not templates.get(selected):
        selected = "en"
    return Message(
        key=key,
        language=selected,
        parameters=parameters,
        text=templates[selected].format_map(parameters),
    )
