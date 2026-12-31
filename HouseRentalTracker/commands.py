from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

import requests

from bot_registry import load_bot_registry, runtime_bot_id
from drive_time import format_drive_time
from poller import Poller
import action_plan
import browser_sites
import stay_text
import free_text
import listing_name
import listing_resolver
import trip_free_text
import listing_questions
import trip_handlers
import trip_parse
import trip_render
import trip_store
from scrape_types import ScrapeResult
from scrapers import ScraperRegistry
from storage import Storage
from chart_parse import parse_chart_command, parse_history_chart
from dialogue_utils import STALE_STEP, append_usage_tip, mobile_blocks, parse_stale_response, stale_prompt_text
from stats_charts import listing_history_chart, listing_price_chart, overview_chart_kinds
from utils import (
    format_availability,
    format_date,
    format_money,
    hostname,
    normalize_url,
    nights_between,
    parse_date,
    yes_no,
)

SUPPORTED_LANGUAGES = {"en", "de"}

USAGE_TIPS = {
    "en": {
        "overview": "Add a rental with: add <link>",
        "add": "Quick add: add <link> 2027-07-01 2027-07-08 4",
        "poll": "Calculate drive times from your town with: drive from <city>",
        "history": "See all rentals with: overview",
    },
    "de": {
        "overview": "Unterkunft hinzufügen: hinzufügen <Link>",
        "add": "Schnell hinzufügen: hinzufügen <Link> 2027-07-01 2027-07-08 4",
        "poll": "Fahrzeit ab deinem Ort berechnen: fahrt von <Stadt>",
        "history": "Alle Unterkünfte anzeigen: übersicht",
    },
}

TEXT = {
    "en": {
        "help": (
            "🏠 Holiday rental watcher – commands\n\n"
            "- ❓ help\n"
            "- 🏠 overview  (also: list, status)\n"
            "- ➕ add  (step by step)\n"
            "- ➕ add <link>\n"
            "- ➕ add <link> <check-in> <check-out> [guests]\n"
            "     e.g. add <link> 2027-07-01 2027-07-08 4\n"
            "- 🗑️ remove <name>\n"
            "- 🕐 history <name>\n"
            "- 🌐 websites\n"
            "- 🌐 add website <domain>\n"
            "- 🚗 drive from <city>\n"
            "- 🔍 check  (check all rentals now)\n"
            "- 📊 stats\n"
            "- 📈 overview chart · overview chart night · history <name> chart\n"
            "🔧 Admin: admin help"
        ),
        "setup_choose_language": (
            "👋 Welcome! First, choose the language for this group:\n"
            "- english\n"
            "- deutsch"
        ),
        "setup_choose_bot": "Which bot should manage this group?\n{options}\nReply with: bot <number>",
        "setup_bot_set": "✅ This group is now managed by {name} (bot {bot_id}).",
        "setup_complete": "🎉 All set! Try for example: add <link> · overview · help",
        "current_language": "Current language: English. Change it with: admin language de",
        "setup_bot_invalid": "Unknown bot. Reply with: bot <number>",
        "overview_header": "🏠 Rental overview:",
        "overview_empty": "🏠 No rentals are being watched yet. Start with: add",
        "overview_line": (
            "{idx}. {label}\n"
            "   - website: {host}\n"
            "   - stay: {check_in} to {check_out} · nights: {nights} · guests: {guests}\n"
            "   - availability: {availability}\n"
            "   - price per night: {night_price}\n"
            "   - total price: {total_price}\n"
            "   - cleaning fee: {cleaning_fee}\n"
            "   - location: {location}\n"
            "   - drive from {origin}: {drive}\n"
            "   - bedrooms/bathrooms: {bedrooms}/{bathrooms}\n"
            "   - rating: {rating}\n"
            "   - last checked: {checked}\n"
            "   - last changed: {changed}"
        ),
        "add_url": "Send me the link to the rental, or cancel.",
        "add_label": "Which name should I save this rental under?\nSuggestion: {suggested}\nReply with a name, or cancel.",
        "add_named": "🏠 Name from the listing: {label}\n(Another name? Reply: name <new name>)",
        "add_renamed": "🏠 Name: {label}",
        "add_check_in": "Check-in date for the price check (e.g. 2027-07-01 or 1.7.2027), or cancel.",
        "add_check_out": "Check-out date (e.g. 2027-07-08 or 8.7.2027), or cancel.",
        "add_guests": "How many guests? Reply with a number, or cancel.",
        "add_confirm": (
            "Add '{label}'?\n"
            "- {url}\n"
            "- {check_in} to {check_out}, {guests} guest(s)\n"
            "- website: {host} ({adapter})\n"
            "Reply: yes, no or cancel. Another name: name <new name>"
        ),
        "added": "✅ Rental added: {label}.",
        "price_later": "⏳ '{label}': I read price and availability on this website slowly, one stay at a time. You'll get them {when}.",
        "price_paused": "⚠️ I can't check '{label}' on its website right now. Here is the link: {url}",
        "at_today": "around {time}",
        "at_tomorrow": "tomorrow around {time}",
        "at_day": "on {day} around {time}",
        "already_exists": "A rental called '{label}' already exists.",
        "removed": "🗑️ Rental removed: {label}.",
        "not_found": "⚠️ The rental '{label}' was not found.",
        "cancelled": "↩️ Cancelled.",
        "confirm_expected": "Please reply with yes, no or cancel.",
        "invalid_url": "That does not look like a valid link.",
        "unsupported_site": "I don't know this website yet. Add it with: add website <domain>",
        "invalid_date": "I could not read that date. Write it like 2027-07-01 or 1.7.2027.",
        "invalid_guests": "The number of guests must be between 1 and 30.",
        "invalid_checkout": "The check-out date must be after the check-in date.",
        "website_added": "Website added: {host}",
        "website_usage": "Usage: add website <domain>, e.g. add website casamundo.de",
        "websites_header": "Supported and added websites:",
        "websites_line": "- {adapter}: {name}",
        "drive_set": "🚗 Drive times are now calculated from {name}.",
        "drive_usage": "Usage: drive from <city>, e.g. drive from Stuttgart",
        "drive_geocode_failed": "I could not find that place.",
        "poll_started": "🔍 Checking all rentals now…",
        "poll_done": "✅ Check finished: {changed} change(s).",
        "poll_no_changes": "✅ No changes found.",
        "poll_unreadable": "⚠️ '{label}': the website could not be read right now. The last known values stay.",
        "unreadable_notice": (
            "⚠️ '{label}' could not be read in the last {n} checks. The values shown are from {checked}.\n"
            "If the listing is gone, remove it with: remove {label}"
        ),
        "poll_first": (
            "🆕 First check of '{label}' for these dates:\n"
            "- availability: {availability}\n"
            "- price per night: {night_price}\n"
            "- total price: {total_price}"
        ),
        "poll_same": (
            "✅ '{label}' checked now, no change:\n"
            "- availability: {availability}\n"
            "- price per night: {night_price}\n"
            "- total price: {total_price}"
        ),
        "poll_change": (
            "📢 Change for '{label}':\n"
            "- availability: {availability}\n"
            "- price per night: {night_price}\n"
            "- total price: {total_price}"
        ),
        "history_header": "🕐 History of '{label}':",
        "history_line": "{idx}. {changed_at}: {availability} · per night {night_price} · total {total_price}",
        "history_empty": "There is no history for '{label}' yet.",
        "language_set_en": "This chat's language is now English.",
        "language_set_de": "This chat's language is now German.",
        "language_usage": "Usage: admin language en or admin language de",
        "admin_help": "🔧 Admin commands:\n- 🌐 admin language de\n- 🔍 admin check\n- 🗑️ admin delete group",
        "admin_only": "In groups, put admin in front of this command, e.g.: admin language de",
        "unexpected_error": "⚠️ Something went wrong while handling your command.",
        "unknown": "I don't know that command.\n\n{help}",
        "usage_remove": "Usage: remove <name>",
        "usage_history": "Usage: history <name>",
        "user_stats_header": "📊 Your rental stats:",
        "user_stats_line": "- rentals you added: {added}\n- rentals in this group: {total}",
        "user_stats_empty": "You have not added any rentals yet. Try: add <link>",
        "chart_empty": "📈 Not enough data for a chart yet.",
        "chart_unknown": "📈 Unknown chart. Try: overview chart or overview chart night",
        "chart_suggest_overview": "💡 Also available:\n• overview chart night\n• history <name> chart",
        "chart_suggest_night": "💡 Also available:\n• overview chart\n• history <name> chart",
        "chart_suggest_history": "💡 Also available:\n• overview chart\n• overview chart night",
    },
    "de": {
        "help": (
            "🏠 Ferienunterkünfte beobachten – Befehle\n\n"
            "- ❓ hilfe\n"
            "- 🏠 übersicht  (auch: liste, status)\n"
            "- ➕ hinzufügen  (Schritt für Schritt)\n"
            "- ➕ hinzufügen <Link>\n"
            "- ➕ hinzufügen <Link> <Anreise> <Abreise> [Gäste]\n"
            "     z.B. hinzufügen <Link> 2027-07-01 2027-07-08 4\n"
            "- 🗑️ entfernen <Name>\n"
            "- 🕐 verlauf <Name>\n"
            "- 🌐 webseiten\n"
            "- 🌐 webseite hinzufügen <Domain>\n"
            "- 🚗 fahrt von <Stadt>\n"
            "- 🔍 prüfen  (alle Unterkünfte jetzt prüfen)\n"
            "- 📊 statistik\n"
            "- 📈 übersicht diagramm · übersicht diagramm nacht · verlauf <Name> diagramm\n"
            "🔧 Admin: admin hilfe"
        ),
        "setup_choose_language": (
            "👋 Willkommen! Wähle zuerst die Sprache für diese Gruppe:\n"
            "- deutsch\n"
            "- english"
        ),
        "setup_choose_bot": "Welcher Bot soll diese Gruppe betreuen?\n{options}\nAntworte mit: bot <Nummer>",
        "setup_bot_set": "✅ Diese Gruppe wird jetzt von {name} betreut (bot {bot_id}).",
        "setup_complete": "🎉 Alles eingerichtet! Probier zum Beispiel: hinzufügen <Link> · übersicht · hilfe",
        "current_language": "Aktuelle Sprache: Deutsch. Ändern mit: admin sprache englisch",
        "setup_bot_invalid": "Diesen Bot gibt es nicht. Antworte mit: bot <Nummer>",
        "overview_header": "🏠 Übersicht der Unterkünfte:",
        "overview_empty": "🏠 Es werden noch keine Unterkünfte beobachtet. Starte mit: hinzufügen",
        "overview_line": (
            "{idx}. {label}\n"
            "   - Webseite: {host}\n"
            "   - Zeitraum: {check_in} bis {check_out} · Nächte: {nights} · Gäste: {guests}\n"
            "   - Verfügbarkeit: {availability}\n"
            "   - Preis pro Nacht: {night_price}\n"
            "   - Gesamtpreis: {total_price}\n"
            "   - Reinigungsgebühr: {cleaning_fee}\n"
            "   - Ort: {location}\n"
            "   - Fahrt ab {origin}: {drive}\n"
            "   - Schlafzimmer/Bäder: {bedrooms}/{bathrooms}\n"
            "   - Bewertung: {rating}\n"
            "   - zuletzt geprüft: {checked}\n"
            "   - zuletzt geändert: {changed}"
        ),
        "add_url": "Schick mir den Link zur Unterkunft – oder abbrechen.",
        "add_label": "Unter welchem Namen soll ich die Unterkunft speichern?\nVorschlag: {suggested}\nAntworte mit einem Namen oder mit abbrechen.",
        "add_named": "🏠 Name aus dem Inserat: {label}\n(Anderer Name? Antworte: name <neuer Name>)",
        "add_renamed": "🏠 Name: {label}",
        "add_check_in": "Anreisedatum für die Preisabfrage (z.B. 1.7.2027 oder 2027-07-01) – oder abbrechen.",
        "add_check_out": "Abreisedatum (z.B. 8.7.2027 oder 2027-07-08) – oder abbrechen.",
        "add_guests": "Wie viele Gäste? Antworte mit einer Zahl oder mit abbrechen.",
        "add_confirm": (
            "'{label}' hinzufügen?\n"
            "- {url}\n"
            "- {check_in} bis {check_out}, Gäste: {guests}\n"
            "- Webseite: {host} ({adapter})\n"
            "Antworte: ja, nein oder abbrechen. Anderer Name: name <neuer Name>"
        ),
        "added": "✅ Unterkunft hinzugefügt: {label}.",
        "price_later": "⏳ '{label}': Preis und Verfügbarkeit lese ich auf dieser Webseite langsam, eine Abfrage nach der anderen. Du bekommst sie {when}.",
        "price_paused": "⚠️ '{label}' kann ich auf der Webseite gerade nicht prüfen. Hier ist der Link: {url}",
        "at_today": "gegen {time} Uhr",
        "at_tomorrow": "morgen gegen {time} Uhr",
        "at_day": "am {day} gegen {time} Uhr",
        "already_exists": "Eine Unterkunft mit dem Namen '{label}' gibt es schon.",
        "removed": "🗑️ Unterkunft entfernt: {label}.",
        "not_found": "⚠️ Die Unterkunft '{label}' wurde nicht gefunden.",
        "cancelled": "↩️ Abgebrochen.",
        "confirm_expected": "Bitte antworte mit ja, nein oder abbrechen.",
        "invalid_url": "Das sieht nicht nach einem gültigen Link aus.",
        "unsupported_site": "Diese Webseite kenne ich noch nicht. Füge sie hinzu mit: webseite hinzufügen <Domain>",
        "invalid_date": "Das Datum konnte ich nicht lesen. Schreib es z.B. so: 1.7.2027 oder 2027-07-01.",
        "invalid_guests": "Die Anzahl der Gäste muss zwischen 1 und 30 liegen.",
        "invalid_checkout": "Die Abreise muss nach der Anreise liegen.",
        "website_added": "Webseite hinzugefügt: {host}",
        "website_usage": "So geht's: webseite hinzufügen <Domain>, z.B. webseite hinzufügen casamundo.de",
        "websites_header": "Unterstützte und hinzugefügte Webseiten:",
        "websites_line": "- {adapter}: {name}",
        "drive_set": "🚗 Fahrzeiten werden jetzt ab {name} berechnet.",
        "drive_usage": "So geht's: fahrt von <Stadt>, z.B. fahrt von Stuttgart",
        "drive_geocode_failed": "Diesen Ort konnte ich nicht finden.",
        "poll_started": "🔍 Prüfe jetzt alle Unterkünfte …",
        "poll_done": "✅ Prüfung abgeschlossen: {changed} Änderung(en).",
        "poll_no_changes": "✅ Keine Änderungen gefunden.",
        "poll_first": (
            "🆕 Erste Prüfung von '{label}' für diese Daten:\n"
            "- Verfügbarkeit: {availability}\n"
            "- Preis pro Nacht: {night_price}\n"
            "- Gesamtpreis: {total_price}"
        ),
        "poll_unreadable": "⚠️ '{label}': Die Webseite ließ sich gerade nicht lesen. Die letzten bekannten Werte bleiben.",
        "unreadable_notice": (
            "⚠️ '{label}' ließ sich bei den letzten {n} Prüfungen nicht lesen. Die Werte sind vom {checked}.\n"
            "Gibt es das Inserat nicht mehr, entferne es mit: entfernen {label}"
        ),
        "poll_same": (
            "✅ '{label}' gerade geprüft, keine Änderung:\n"
            "- Verfügbarkeit: {availability}\n"
            "- Preis pro Nacht: {night_price}\n"
            "- Gesamtpreis: {total_price}"
        ),
        "poll_change": (
            "📢 Änderung bei '{label}':\n"
            "- Verfügbarkeit: {availability}\n"
            "- Preis pro Nacht: {night_price}\n"
            "- Gesamtpreis: {total_price}"
        ),
        "history_header": "🕐 Verlauf von '{label}':",
        "history_line": "{idx}. {changed_at}: {availability} · pro Nacht {night_price} · gesamt {total_price}",
        "history_empty": "Für '{label}' gibt es noch keinen Verlauf.",
        "language_set_en": "Die Sprache für diesen Chat ist jetzt Englisch.",
        "language_set_de": "Die Sprache für diesen Chat ist jetzt Deutsch.",
        "language_usage": "So geht's: admin sprache deutsch oder admin sprache englisch",
        "admin_help": "🔧 Admin-Befehle:\n- 🌐 admin sprache englisch\n- 🔍 admin prüfen\n- 🗑️ admin gruppe löschen",
        "admin_only": "In Gruppen bitte admin vor diesen Befehl schreiben, z.B.: admin sprache englisch",
        "unexpected_error": "⚠️ Beim Verarbeiten deines Befehls ist etwas schiefgelaufen.",
        "unknown": "Diesen Befehl kenne ich nicht.\n\n{help}",
        "usage_remove": "So geht's: entfernen <Name>",
        "usage_history": "So geht's: verlauf <Name>",
        "user_stats_header": "📊 Deine Statistik:",
        "user_stats_line": "- von dir hinzugefügt: {added}\n- Unterkünfte in dieser Gruppe: {total}",
        "user_stats_empty": "Du hast noch keine Unterkunft hinzugefügt. Probier: hinzufügen <Link>",
        "chart_empty": "📈 Für ein Diagramm gibt es noch nicht genug Daten.",
        "chart_unknown": "📈 Dieses Diagramm gibt es nicht. Probier: übersicht diagramm oder übersicht diagramm nacht",
        "chart_suggest_overview": "💡 Außerdem:\n• übersicht diagramm nacht\n• verlauf <Name> diagramm",
        "chart_suggest_night": "💡 Außerdem:\n• übersicht diagramm\n• verlauf <Name> diagramm",
        "chart_suggest_history": "💡 Außerdem:\n• übersicht diagramm\n• übersicht diagramm nacht",
    },
}


def _text(language: str, key: str, **kwargs) -> str:
    template = TEXT.get(language, TEXT["en"]).get(key, TEXT["en"].get(key, key))
    return template.format(**kwargs)


def _with_usage_tip(
    storage: Storage,
    scope_id: str,
    sender: str,
    language: str,
    command_key: str,
    reply: str,
) -> str:
    count = storage.bump_command_usage(scope_id, sender, command_key)
    tip = USAGE_TIPS.get(language, USAGE_TIPS["en"]).get(command_key)
    return append_usage_tip(reply, tip, count)


def _format_user_stats(storage: Storage, scope_id: str, sender: str, language: str) -> str:
    stats = storage.user_stats(scope_id, sender)
    if stats["added_count"] == 0:
        return _text(language, "user_stats_empty")
    return _text(language, "user_stats_header") + "\n\n" + _text(
        language,
        "user_stats_line",
        added=stats["added_count"],
        total=stats["group_total"],
    )


def _chart_reply(reply: str, attachments: list[str]) -> dict:
    return {"reply": reply, "attachments": attachments}


def _listing_dicts(rows) -> list[dict]:
    return [dict(row) for row in rows]


def _rental_overview_chart(storage: Storage, scope_id: str, language: str, kind: str | None) -> str | dict:
    rows = _listing_dicts(storage.list_listings(scope_id))
    if not rows:
        return _text(language, "overview_empty")

    normalized = (kind or "total").lower()
    if kind and normalized not in overview_chart_kinds(language):
        return _text(language, "chart_unknown")

    caption = _text(language, "overview_header")
    chart = listing_price_chart(kind, rows, language)
    if normalized in {"night", "nacht", "nights", "naechte", "nächte"}:
        hint = _text(language, "chart_suggest_night")
    else:
        hint = _text(language, "chart_suggest_overview")

    if not chart:
        return mobile_blocks(caption, _text(language, "chart_empty"))
    return _chart_reply(mobile_blocks(caption, hint), [chart])


def _rental_history_chart(storage: Storage, scope_id: str, language: str, label: str) -> str | dict:
    rows = storage.listing_history(scope_id, label, limit=20)
    if not rows:
        return _text(language, "history_empty", label=label)
    caption = _text(language, "history_header", label=label)
    chart = listing_history_chart(label, rows, language)
    hint = _text(language, "chart_suggest_history")
    if not chart:
        return mobile_blocks(caption, _text(language, "chart_empty"))
    return _chart_reply(mobile_blocks(caption, hint), [chart])


def _listing_step_prompt(
    storage: Storage,
    registry: ScraperRegistry,
    scope_id: str,
    sender: str,
    language: str,
) -> str:
    pending = storage.get_pending_listing_add(scope_id, sender)
    if pending is None:
        return _text(language, "cancelled")
    step = pending["step"]
    if step == "url":
        return _text(language, "add_url")
    if step == "label":
        return _text(language, "add_label", suggested=pending["label"] or hostname(pending["url"]))
    if step == "check_in":
        return _text(language, "add_check_in")
    if step == "check_out":
        return _text(language, "add_check_out")
    if step == "guests":
        return _text(language, "add_guests")
    if step == "confirm":
        return _listing_confirm_text(
            registry,
            language,
            pending["url"],
            pending["label"],
            pending["check_in"],
            pending["check_out"],
            pending["guests"],
            pending["adapter_id"],
        )
    return _text(language, "add_url")


def text_for(storage: Storage, scope_id: str, key: str, **kwargs) -> str:
    return _text(storage.get_language(scope_id), key, **kwargs)


def _help_language(storage: Storage, scope_id: str, text: str, fallback: str) -> str:
    lowered = text.strip().lower()
    if any(token in lowered for token in ("deutsch", "german", " sprache de", " language de")):
        return "de"
    if any(token in lowered for token in ("english", "englisch", " sprache en", " language en")):
        return "en"
    if storage.has_language(scope_id):
        return fallback
    words = set(lowered.split())
    if words & {"hilfe", "hallo"}:
        return "de"
    if words & {"help", "hello", "hi"}:
        return "en"
    return fallback


def _is_cancel(text: str) -> bool:
    return text.strip().lower() in {"cancel", "abbrechen", "stop"}


def _confirmation_answer(text: str) -> bool | None:
    return yes_no(text)


def _language_from_command(text: str) -> str | None:
    lowered = text.strip().lower()
    if lowered in {"language", "sprache", "lang"}:
        return ""
    if lowered in {"language en", "lang en", "sprache englisch", "sprache en", "english"}:
        return "en"
    if lowered in {"language de", "lang de", "sprache deutsch", "sprache de", "german", "deutsch"}:
        return "de"
    if lowered.startswith("language ") or lowered.startswith("sprache "):
        return "invalid"
    return None


def _admin_action(text: str) -> tuple[bool, str]:
    lowered = text.strip().lower()
    if lowered.startswith("admin "):
        return True, text[6:].strip()
    if lowered == "admin":
        return True, ""
    return False, ""


def _format_bot_options(language: str) -> str:
    bots = load_bot_registry()
    lines = []
    for idx, (bot_id, name) in enumerate(bots.items(), start=1):
        lines.append(f"{idx}. {name} (bot {bot_id})")
    return "\n".join(lines)


def _parse_bot_command(text: str) -> str | None:
    lowered = text.strip().lower()
    if lowered in {"bot", "bot help", "bot hilfe"}:
        return ""
    if not lowered.startswith("bot "):
        return None
    bot_id = text.strip()[4:].strip()
    if not bot_id:
        return ""
    bots = load_bot_registry()
    if bot_id in bots:
        return bot_id
    if bot_id.isdigit():
        keys = list(bots.keys())
        index = int(bot_id) - 1
        if 0 <= index < len(keys):
            return keys[index]
    return "invalid"


def _complete_bot_setup(storage: Storage, scope_id: str, sender: str, language: str, bot_id: str) -> list[str]:
    bots = load_bot_registry()
    storage.set_bot_id(scope_id, bot_id)
    storage.add_admin(scope_id, sender)
    return [
        _text(language, "setup_bot_set", name=bots[bot_id], bot_id=bot_id),
        _text(language, "setup_complete"),
    ]


def geocode_place(name: str) -> tuple[float, float] | None:
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": name, "format": "json", "limit": 1},
            headers={"User-Agent": "HouseRentalTracker/1.0"},
            timeout=20,
        )
        response.raise_for_status()
        results = response.json()
        if not results:
            return None
        return float(results[0]["lat"]), float(results[0]["lon"])
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None


def _looks_like_url(text: str) -> bool:
    cleaned = text.strip().lower()
    return cleaned.startswith("http://") or cleaned.startswith("https://") or "." in cleaned and " " not in cleaned


def _format_rating(rating: float | None, review_count: int | None, language: str) -> str:
    if rating is None:
        return "n/a" if language == "en" else "k.A."
    if review_count is None:
        return f"{rating:.1f}"
    return f"{rating:.1f} ({review_count})"


def _format_optional_int(value: int | None, language: str) -> str:
    if value is None:
        return "n/a" if language == "en" else "k.A."
    return str(value)


def _format_listing_block(row, idx: int, origin_name: str, language: str) -> str:
    """One listing in the overview; `idx` is its number in the full list."""
    check_in = parse_date(row["check_in"])
    check_out = parse_date(row["check_out"])
    nights = nights_between(check_in, check_out) if check_in and check_out else 0
    return _text(
        language,
        "overview_line",
        idx=idx,
        label=row["label"],
        host=hostname(row["url"]),
        check_in=row["check_in"],
        check_out=row["check_out"],
        nights=nights,
        guests=row["guests"],
        availability=format_availability(
            None if row["available"] is None else bool(row["available"]),
            language,
        ),
        night_price=format_money(row["price_per_night"], row["currency"], language),
        total_price=format_money(row["total_price"], row["currency"], language),
        cleaning_fee=format_money(row["cleaning_fee"], row["currency"], language),
        location=row["location_name"] or ("n/a" if language == "en" else "k.A."),  # never the title: a sales line, not a place
        origin=origin_name,
        drive=format_drive_time(row["drive_minutes"], row["drive_km"], language),
        bedrooms=_format_optional_int(row["bedrooms"], language),
        bathrooms=(f"{row['bathrooms']:g}" if isinstance(row["bathrooms"], float) else str(row["bathrooms"]))
        if row["bathrooms"] is not None else ("n/a" if language == "en" else "k.A."),
        rating=_format_rating(row["rating"], row["review_count"], language),
        checked=row["last_checked_at"] or ("never" if language == "en" else "nie"),
        changed=row["last_changed_at"] or ("never" if language == "en" else "nie"),
    )


def _format_overview(storage: Storage, scope_id: str, language: str) -> str:
    rows = storage.list_listings(scope_id)
    if not rows:
        return _text(language, "overview_empty")
    origin_name, _, _ = storage.get_drive_origin(scope_id)
    blocks = [_text(language, "overview_header")]
    for idx, row in enumerate(rows, start=1):
        blocks.append(_format_listing_block(row, idx, origin_name, language))
    return mobile_blocks(*blocks)


_TRIP_ALERT_TEXT = {
    "en": {
        "line": "🧳 Trip '{name}': {dates} · {guests} guests",
        "over": "🧳 Trip '{name}' is over. I no longer check its dates; it stays in your trip list.",
        "months": ["January", "February", "March", "April", "May", "June", "July",
                   "August", "September", "October", "November", "December"],
    },
    "de": {
        "line": "🧳 Trip '{name}': {dates} · {guests} Gäste",
        "over": "🧳 Der Trip '{name}' ist vorbei. Ich prüfe seine Daten nicht mehr; er bleibt in deiner Trip-Liste.",
        "months": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
                   "August", "September", "Oktober", "November", "Dezember"],
    },
}


def _trip_alert_dates(start: date, end: date, language: str) -> str:
    month = _TRIP_ALERT_TEXT.get(language, _TRIP_ALERT_TEXT["en"])["months"]
    dot = "." if language == "de" else ""
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day}{dot}–{end.day}{dot} {month[end.month - 1]} {end.year}"
    return f"{start.day}{dot} {month[start.month - 1]} – {end.day}{dot} {month[end.month - 1]} {end.year}"


def format_unreadable_message(storage: Storage, scope_id: str, row, count: int) -> str:
    """Once, when a listing could not be read count checks in a row (spec 007 FR7)."""
    language = storage.get_language(scope_id)
    fresh = storage._find_listing(scope_id, row["label"]) or row
    checked = fresh["last_checked_at"] or ("never" if language == "en" else "nie")
    return _text(language, "unreadable_notice", label=row["label"], n=count, checked=checked)


def format_trip_over_message(storage: Storage, scope_id: str, trip) -> str:
    language = storage.get_language(scope_id)
    return _TRIP_ALERT_TEXT.get(language, _TRIP_ALERT_TEXT["en"])["over"].format(name=trip.name)


def format_change_message(storage: Storage, scope_id: str, label: str, result: ScrapeResult, target=None,
                          first_read: bool = False, changed: bool = True) -> str:
    """The values a check found. `changed=False`: a check someone asked for that found nothing new."""
    language = storage.get_language(scope_id)
    text = _text(
        language,
        "poll_first" if first_read else ("poll_change" if changed else "poll_same"),
        label=label,
        availability=format_availability(result.available, language),
        night_price=format_money(result.price_per_night, result.currency, language),
        total_price=format_money(result.total_price, result.currency, language),
    )
    trip_id = getattr(target, "trip_id", None)
    if trip_id is None:
        return text
    with storage._connect() as conn:
        trip = trip_store._get(conn, scope_id, trip_id)
    if trip is None:
        return text
    t = _TRIP_ALERT_TEXT.get(language, _TRIP_ALERT_TEXT["en"])
    line = t["line"].format(name=trip.name, dates=_trip_alert_dates(target.start, target.end, language),
                            guests=target.guests)
    return f"{line}\n{text}"


def _listing_confirm_text(
    registry: ScraperRegistry,
    language: str,
    url: str,
    label: str,
    check_in: str,
    check_out: str,
    guests: int,
    adapter_id: str,
) -> str:
    adapter_name = adapter_id
    for candidate_id, display_name in registry.list_adapters():
        if candidate_id == adapter_id:
            adapter_name = display_name
            break
    return _text(
        language,
        "add_confirm",
        label=label,
        url=url,
        check_in=check_in,
        check_out=check_out,
        guests=guests,
        host=hostname(url),
        adapter=adapter_name,
    )


# A command word sent on its own gets its usage line instead of "unknown command".
_BARE_COMMAND_USAGE = {
    **dict.fromkeys(("remove", "entfernen"), "usage_remove"),
    **dict.fromkeys(("history", "verlauf"), "usage_history"),
    **dict.fromkeys(("drive from", "fahrt von", "origin"), "drive_usage"),
    **dict.fromkeys(("add website", "website add", "webseite hinzufügen", "webseite hinzufuegen"), "website_usage"),
}


def _extract_add_payload(command_text: str, command_lowered: str) -> str | None:
    if command_lowered.startswith(("add website", "website add")):
        return None
    exact_commands = {"add", "hinzufügen", "hinzufuegen", "neu", "track"}
    if command_lowered in exact_commands:
        return ""
    for prefix in ("add ", "hinzufügen ", "hinzufuegen ", "neu ", "track "):
        if command_lowered.startswith(prefix):
            return command_text[len(prefix) :].strip()
    if trip_handlers.looks_like_trip_add(command_text):
        return command_text.strip()
    return None


def _page_name(storage: Storage, scope_id: str, url: str, adapter_id: str) -> str | None:
    """The name the listing's page gives it, unique in the chat (spec 007 FR2); None: ask."""
    existing = [row["label"] for row in storage.list_listings(scope_id)]
    return listing_name.infer_name(url, adapter_id, existing)


def _after_link(storage: Storage, scope_id: str, sender: str, language: str, url: str, adapter_id: str) -> str:
    """A link alone: name it from the page and ask for check-in; no name found: ask for one."""
    name = _page_name(storage, scope_id, url, adapter_id)
    if name is None:
        suggested = hostname(url)[:80]
        storage.update_pending_listing_add(scope_id, sender, "label", url=url, adapter_id=adapter_id, label=suggested)
        return _text(language, "add_label", suggested=suggested)
    storage.update_pending_listing_add(scope_id, sender, "check_in", url=url, adapter_id=adapter_id, label=name)
    return _text(language, "add_named", label=name) + "\n\n" + _text(language, "add_check_in")


_RENAME = re.compile(r"^\s*name\s*:?\s+(?P<name>.+?)\s*$", re.I | re.S)


def _rename_pending(storage: Storage, registry: ScraperRegistry, scope_id: str, sender: str,
                    language: str, pending, text: str) -> str | None:
    """'name <new name>' during an add, after the link: keep the step, change the name."""
    m = _RENAME.match(text)
    if not m or pending["step"] in ("url", "label"):
        return None
    name = m.group("name").strip()[:80]
    storage.update_pending_listing_add(
        scope_id, sender, pending["step"], url=pending["url"], label=name, check_in=pending["check_in"],
        check_out=pending["check_out"], guests=pending["guests"], adapter_id=pending["adapter_id"],
    )
    return _text(language, "add_renamed", label=name) + "\n\n" + _listing_step_prompt(
        storage, registry, scope_id, sender, language)


def _try_start_quick_add(
    storage: Storage,
    registry: ScraperRegistry,
    sender: str,
    scope_id: str,
    language: str,
    payload: str,
) -> str:
    trip_names, payload = trip_handlers.split_trip_names(payload)
    trip_reply = trip_handlers.resolve_add_trips(storage, scope_id, sender, trip_names, language)
    if trip_reply is not None:
        return trip_reply
    parts = payload.split()
    if not parts or not _looks_like_url(parts[0]):
        return _text(language, "invalid_url")
    url = normalize_url(parts[0])
    adapter = registry.detect(url, scope_id)
    if adapter is None:
        return _text(language, "unsupported_site")
    storage.start_pending_listing_add(scope_id, sender)
    if len(parts) == 1:
        return _after_link(storage, scope_id, sender, language, url, adapter.adapter_id)
    if len(parts) < 3:
        storage.clear_pending_listing_add(scope_id, sender)
        return _text(language, "invalid_date")
    check_in = parse_date(parts[1])
    check_out = parse_date(parts[2])
    guests = 2
    if len(parts) >= 4:
        if not parts[3].isdigit():
            storage.clear_pending_listing_add(scope_id, sender)
            return _text(language, "invalid_guests")
        guests = int(parts[3])
    if check_in is None or check_out is None:
        storage.clear_pending_listing_add(scope_id, sender)
        return _text(language, "invalid_date")
    if check_out <= check_in:
        storage.clear_pending_listing_add(scope_id, sender)
        return _text(language, "invalid_checkout")
    if not 1 <= guests <= 30:
        storage.clear_pending_listing_add(scope_id, sender)
        return _text(language, "invalid_guests")
    check_in_text = format_date(check_in)
    check_out_text = format_date(check_out)
    suggested = _page_name(storage, scope_id, url, adapter.adapter_id) or hostname(url)[:80]
    storage.update_pending_listing_add(
        scope_id,
        sender,
        "confirm",
        url=url,
        label=suggested,
        check_in=check_in_text,
        check_out=check_out_text,
        guests=guests,
        adapter_id=adapter.adapter_id,
    )
    return _listing_confirm_text(
        registry,
        language,
        url,
        suggested,
        check_in_text,
        check_out_text,
        guests,
        adapter.adapter_id,
    )


def _not_an_answer(text: str) -> bool:
    """No number at all and three words or more: not a date or a guest count, but something else."""
    return not re.search(r"\d", text) and len(text.split()) >= 3


def _handle_pending_add(
    storage: Storage,
    registry: ScraperRegistry,
    poller: Poller,
    text: str,
    sender: str,
    scope_id: str,
    language: str,
) -> str | None:
    pending = storage.get_pending_listing_add(scope_id, sender)
    if pending is None:
        return None
    if pending["step"] == STALE_STEP:
        action = parse_stale_response(text)
        if action == "discard":
            storage.clear_pending_listing_add(scope_id, sender)
            return _text(language, "cancelled")
        if action == "continue":
            storage.restore_dialogue_step("pending_listing_adds", scope_id, sender)
            return _listing_step_prompt(storage, registry, scope_id, sender, language)
        return stale_prompt_text(language, "rental add")
    if _is_cancel(text):
        storage.clear_pending_listing_add(scope_id, sender)
        return _text(language, "cancelled")

    renamed = _rename_pending(storage, registry, scope_id, sender, language, pending, text)
    if renamed is not None:
        return renamed

    step = pending["step"]
    if step in ("check_in", "check_out", "guests") and _not_an_answer(text) and yes_no(text) is None:
        return None  # "der Vermieter sagt, Hunde sind ok": a normal message; the add keeps waiting
    if step == "url":
        if not _looks_like_url(text):
            return _text(language, "invalid_url")
        url = normalize_url(text)
        adapter = registry.detect(url, scope_id)
        if adapter is None:
            return _text(language, "unsupported_site")
        return _after_link(storage, scope_id, sender, language, url, adapter.adapter_id)

    if step == "label":
        label = text.strip()
        if not label:
            return _text(language, "add_label", suggested=pending["label"] or hostname(pending["url"]))
        storage.update_pending_listing_add(
            scope_id,
            sender,
            "check_in",
            url=pending["url"],
            label=label,
            adapter_id=pending["adapter_id"],
        )
        return _text(language, "add_check_in")

    if step == "check_in":
        check_in = parse_date(text)
        if check_in is None:
            start, end, guests = stay_text.stay_from_text(text, date.today())
            if start is None:
                return _text(language, "invalid_date")
            # "5.6. bis 19.6.2027, 10 Leute": the whole stay in one answer
            storage.update_pending_listing_add(
                scope_id, sender, "guests", url=pending["url"], label=pending["label"],
                check_in=format_date(start), check_out=format_date(end), adapter_id=pending["adapter_id"],
            )
            if guests is None:
                return _text(language, "add_guests")
            return _handle_pending_add(storage, registry, poller, str(guests), sender, scope_id, language)
        storage.update_pending_listing_add(
            scope_id,
            sender,
            "check_out",
            url=pending["url"],
            label=pending["label"],
            check_in=format_date(check_in),
            adapter_id=pending["adapter_id"],
        )
        return _text(language, "add_check_out")

    if step == "check_out":
        check_out = parse_date(text)
        check_in = parse_date(pending["check_in"])
        if check_out is None or check_in is None:
            return _text(language, "invalid_date")
        if check_out <= check_in:
            return _text(language, "invalid_checkout")
        storage.update_pending_listing_add(
            scope_id,
            sender,
            "guests",
            url=pending["url"],
            label=pending["label"],
            check_in=pending["check_in"],
            check_out=format_date(check_out),
            adapter_id=pending["adapter_id"],
        )
        return _text(language, "add_guests")

    if step == "guests":
        if not text.strip().isdigit():
            return _text(language, "invalid_guests")
        guests = int(text.strip())
        if not 1 <= guests <= 30:
            return _text(language, "invalid_guests")
        storage.update_pending_listing_add(
            scope_id,
            sender,
            "confirm",
            url=pending["url"],
            label=pending["label"],
            check_in=pending["check_in"],
            check_out=pending["check_out"],
            guests=guests,
            adapter_id=pending["adapter_id"],
        )
        adapter_name = pending["adapter_id"]
        for adapter_id, display_name in registry.list_adapters():
            if adapter_id == pending["adapter_id"]:
                adapter_name = display_name
                break
        return _text(
            language,
            "add_confirm",
            label=pending["label"],
            url=pending["url"],
            check_in=pending["check_in"],
            check_out=pending["check_out"],
            guests=guests,
            host=hostname(pending["url"]),
            adapter=adapter_name,
        )

    if step == "confirm":
        answer = _confirmation_answer(text)
        if answer is None:
            if _not_an_answer(text):
                return None  # something else; the add keeps waiting for its yes
            return _text(language, "confirm_expected")
        storage.clear_pending_listing_add(scope_id, sender)
        if not answer:
            return _text(language, "cancelled")
        check_in = parse_date(pending["check_in"])
        check_out = parse_date(pending["check_out"])
        if check_in is None or check_out is None:
            return _text(language, "invalid_date")
        result, drive_minutes, drive_km = poller.initial_scrape(
            scope_id,
            pending["url"],
            pending["adapter_id"],
            check_in,
            check_out,
            pending["guests"],
        )
        if not storage.add_listing(
            scope_id,
            pending["label"],
            pending["url"],
            pending["adapter_id"],
            check_in,
            check_out,
            pending["guests"],
            result,
            drive_minutes,
            drive_km,
            added_by=sender,
        ):
            trip_handlers.discard_add_trips(storage, scope_id, sender)
            return _text(language, "already_exists", label=pending["label"])
        added = _text(language, "added", label=pending["label"])
        new_row = storage._find_listing(scope_id, pending["label"])
        if new_row is not None:
            poller.record_page_facts(scope_id, new_row["id"], result)
            added += trip_handlers.finish_add(storage, scope_id, sender, new_row["id"], language)
            later = _price_later_text(storage, new_row, language)
            if later:
                added += "\n\n" + later
        return added

    storage.clear_pending_listing_add(scope_id, sender)
    return _text(language, "cancelled")


def _price_later_text(storage, row, language: str, now: datetime | None = None) -> str | None:
    """'You'll get them around 14:00' for a site only a browser can read (spec 015 FR9), else None."""
    if not browser_sites.enabled() or browser_sites.site_for(row["url"]) is None:
        return None
    now = now or browser_sites.now()
    at = browser_sites.later_at(storage, row["url"], now)
    if at is None:
        return _text(language, "price_paused", label=row["label"], url=row["url"])
    today = now.astimezone(browser_sites.BERLIN).date()
    time_text = at.strftime("%H:%M")
    if at.date() == today:
        when = _text(language, "at_today", time=time_text)
    elif at.date() == today + timedelta(days=1):
        when = _text(language, "at_tomorrow", time=time_text)
    else:
        when = _text(language, "at_day", day=at.strftime("%d.%m." if language == "de" else "%Y-%m-%d"), time=time_text)
    return _text(language, "price_later", label=row["label"], when=when)


def _is_note_removal(text: str) -> bool:
    """"remove the fireplace note for house 3" is a note request, not "remove <label>" (spec 012 FR5)."""
    intent = free_text._explicit(text)
    return intent is not None and intent.kind == "remove_note"


_TRIP_HELP = {
    "en": (
        "\n\n🧳 Trips:\n"
        "- trip new <name> [14.-21.2.] [4 guests] [from <address>]\n"
        "- trips · list <trip>\n"
        "- trip add <n> <trip> · trip remove <n> <trip>\n"
        "- trip move <n> <from> to <to>\n"
        "- trip <name> rename|dates|guests|start <value>\n"
        "- trip delete <name>"
    ),
    "de": (
        "\n\n🧳 Trips:\n"
        "- trip neu <Name> [14.-21.2.] [4 Gäste] [ab <Adresse>]\n"
        "- trips · liste <Trip>\n"
        "- trip zuordnen <n> <Trip> · trip entfernen <n> <Trip>\n"
        "- trip verschieben <n> <von> nach <nach>\n"
        "- trip <Name> umbenennen|datum|gäste|start <Wert>\n"
        "- trip löschen <Name>"
    ),
}


def _chat_has_trips(storage: Storage, scope_id: str) -> bool:
    with storage._connect() as conn:
        trip_store.ensure_schema(conn)
        return trip_store.has_trips(conn, scope_id)


def _help_with_trips(storage: Storage, scope_id: str, language: str) -> str:
    """The help text; a chat with trips also sees the trip commands (FR12: others unchanged)."""
    text = _text(language, "help")
    if _chat_has_trips(storage, scope_id):
        text += _TRIP_HELP.get(language, _TRIP_HELP["en"])
    return text


def _dispatch_trip_command(storage: Storage, scope_id: str, sender: str, text: str, language: str) -> str | None:
    """Spec 013: a short trip command -> its handler; None when the text is not one."""
    with storage._connect() as conn:
        trip_store.ensure_schema(conn)
        names = [s.trip.name for s in trip_store.list_trips(conn, scope_id)]
    refs: list[str] = []
    for idx, row in enumerate(storage.list_listings(scope_id), start=1):
        refs.extend((str(idx), row["label"]))
    intent = trip_parse.parse_trip_command(text, names, refs, date.today())
    if intent is None:
        return None
    if isinstance(intent, trip_parse.TripList):
        with storage._connect() as conn:
            trip = next((s.trip for s in trip_store.list_trips(conn, scope_id) if s.trip.name == intent.trip), None)
        return trip_render.render_list(storage, scope_id, language, trip)
    return trip_handlers.handle_trip_intent(storage, scope_id, sender, intent, language)


def handle_command(
    storage: Storage,
    registry: ScraperRegistry,
    poller: Poller,
    message_text: str,
    sender: str,
    scope_id: str,
    group_id: str | None = None,
) -> str | list[str] | dict:
    text = message_text.strip()
    language = storage.get_language(scope_id)
    is_group = group_id is not None
    setup_complete = storage.is_group_ready(scope_id) if is_group else True

    if is_group and storage.has_admins(scope_id) and not storage.has_bot(scope_id):
        storage.set_bot_id(scope_id, runtime_bot_id())

    if not text:
        # A photo or sticker in a group is people talking, not a command (spec 007 FR13).
        return "" if is_group else _text(language, "help")

    if is_group and not setup_complete:
        language_request = _language_from_command(text)
        if not storage.has_language(scope_id):
            if language_request in SUPPORTED_LANGUAGES:
                storage.set_language(scope_id, language_request)
                storage.add_admin(scope_id, sender)
                bots = load_bot_registry()
                if len(bots) == 1:
                    bot_id = next(iter(bots))
                    storage.set_bot_id(scope_id, bot_id)
                    return [
                        _text(language_request, f"language_set_{language_request}"),
                        _text(language_request, "setup_complete"),
                    ]
                return [
                    _text(language_request, f"language_set_{language_request}"),
                    _text(language_request, "setup_choose_bot", options=_format_bot_options(language_request)),
                ]
            return _text(_help_language(storage, scope_id, text, language), "setup_choose_language")

        if not storage.has_bot(scope_id):
            bot_choice = _parse_bot_command(text)
            if bot_choice == "":
                return _text(language, "setup_choose_bot", options=_format_bot_options(language))
            if bot_choice == "invalid":
                return _text(language, "setup_bot_invalid")
            if bot_choice:
                return _complete_bot_setup(storage, scope_id, sender, language, bot_choice)
            return _text(language, "setup_choose_bot", options=_format_bot_options(language))

        storage.add_admin(scope_id, sender)
        return _text(language, "setup_complete")

    admin_seen, admin_text = _admin_action(text) if is_group else (False, "")
    if admin_seen and not admin_text:
        return _text(language, "admin_help")
    command_text = admin_text if admin_text else text
    command_lowered = command_text.lower()

    language_request = _language_from_command(command_text)
    if language_request == "":
        return _text(language, "current_language")
    if language_request in SUPPORTED_LANGUAGES:
        if is_group and not admin_text:
            return _text(language, "admin_only")
        storage.set_language(scope_id, language_request)
        return _text(language_request, f"language_set_{language_request}")
    if language_request == "invalid":
        return _text(language, "language_usage")

    if admin_seen and command_lowered in {"help", "hilfe", "admin", "admin help", "adminhilfe"}:
        return _text(_help_language(storage, scope_id, text, language), "admin_help")

    if command_lowered in {"help", "hilfe", "?"}:
        help_language = _help_language(storage, scope_id, text, language)
        return _help_with_trips(storage, scope_id, help_language)

    if _is_cancel(command_text):
        storage.clear_pending_listing_add(scope_id, sender)
        return _text(language, "cancelled")

    delete_reply = trip_handlers.handle_pending_trip_delete(storage, scope_id, command_text, language)
    if delete_reply is not None:
        return delete_reply

    pending_reply = _handle_pending_add(storage, registry, poller, command_text, sender, scope_id, language)
    if pending_reply is not None:
        return pending_reply

    if command_lowered in {"overview", "übersicht", "liste", "list", "status"}:
        return _with_usage_tip(
            storage,
            scope_id,
            sender,
            language,
            "overview",
            trip_render.render_list(storage, scope_id, language),  # old overview when the chat has no trips
        )

    if command_lowered in {"stats", "statistik", "my stats", "meine statistik"}:
        return _format_user_stats(storage, scope_id, sender, language)

    history_label, wants_history_chart = parse_history_chart(command_lowered)
    if wants_history_chart and history_label:
        return _rental_history_chart(storage, scope_id, language, history_label)

    chart_base, wants_chart, chart_kind = parse_chart_command(command_lowered)
    if wants_chart:
        if chart_base in {"overview", "übersicht", "liste", "list", "status"}:
            return _rental_overview_chart(storage, scope_id, language, chart_kind)
        if chart_base in {"stats", "statistik", "my stats", "meine statistik"}:
            return _rental_overview_chart(storage, scope_id, language, chart_kind)

    bare_usage_key = _BARE_COMMAND_USAGE.get(" ".join(command_lowered.split()))
    if bare_usage_key:
        return _text(language, bare_usage_key)

    add_payload = _extract_add_payload(command_text, command_lowered)
    if add_payload is not None:
        if not add_payload:
            storage.start_pending_listing_add(scope_id, sender)
            return _with_usage_tip(storage, scope_id, sender, language, "add", _text(language, "add_url"))
        return _try_start_quick_add(storage, registry, sender, scope_id, language, add_payload)

    if (command_lowered.startswith("remove ") or command_lowered.startswith("entfernen ")) and not _is_note_removal(
        command_text
    ):
        label = command_text.split(" ", 1)[1].strip()
        if not label:
            return _text(language, "usage_remove")
        if storage.delete_listing(scope_id, label):
            return _text(language, "removed", label=label)
        return _text(language, "not_found", label=label)

    if command_lowered.startswith("history ") or command_lowered.startswith("verlauf "):
        label = command_text.split(" ", 1)[1].strip()
        if not label:
            return _text(language, "usage_history")
        rows = storage.listing_history(scope_id, label)
        if not rows:
            return _text(language, "history_empty", label=label)
        lines = [_text(language, "history_header", label=label)]
        for idx, row in enumerate(rows, start=1):
            snapshot = json.loads(row["snapshot_json"])
            lines.append(
                _text(
                    language,
                    "history_line",
                    idx=idx,
                    changed_at=row["changed_at"],
                    availability=format_availability(snapshot.get("available"), language),
                    night_price=format_money(snapshot.get("price_per_night"), snapshot.get("currency", "EUR"), language),
                    total_price=format_money(snapshot.get("total_price"), snapshot.get("currency", "EUR"), language),
                )
            )
        return "\n".join(lines)

    if command_lowered in {"websites", "webseiten", "sites"}:
        lines = [_text(language, "websites_header")]
        for adapter_id, display_name in registry.list_adapters():
            lines.append(_text(language, "websites_line", adapter=adapter_id, name=display_name))
        for host_row in storage.list_custom_hosts(scope_id):  # this group's own websites only
            lines.append(_text(language, "websites_line", adapter=host_row["adapter_id"], name=host_row["host_pattern"]))
        return "\n".join(lines)

    website_payload = command_text
    for prefix in ("add website ", "website add ", "webseite hinzufügen ", "webseite hinzufuegen "):
        if command_lowered.startswith(prefix):
            website_payload = command_text[len(prefix) :].strip()
            break
    else:
        website_payload = ""

    if website_payload:
        host = website_payload.lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").split("/")[0]
        if not host or " " in host:
            return _text(language, "website_usage")
        adapter_id = registry.register_host(host, scope_id=scope_id)
        storage.add_custom_host(scope_id, host, adapter_id)
        return _text(language, "website_added", host=host)

    drive_payload = ""
    for prefix in ("drive from ", "fahrt von ", "origin "):
        if command_lowered.startswith(prefix):
            drive_payload = command_text[len(prefix) :].strip()
            break
    if drive_payload:
        coords = geocode_place(drive_payload)
        if coords is None:
            return _text(language, "drive_geocode_failed")
        storage.set_drive_origin(scope_id, drive_payload, coords[0], coords[1])
        return _text(language, "drive_set", name=drive_payload)

    if command_lowered in {"poll", "check", "prüfen", "jetzt prüfen"} or (admin_seen and command_lowered in {"poll", "prüfen"}):
        outcomes = poller.poll_all(scope_id)
        change_messages = []
        unreadable = []
        for outcome in outcomes:
            row, did_change, result = outcome
            if did_change:
                change_messages.append(format_change_message(
                    storage, scope_id, row["label"], result, getattr(outcome, "target", None),
                    getattr(outcome, "first_read", False)))
            elif result.read_failed and row["label"] not in unreadable:
                unreadable.append(row["label"])
        change_messages += [_text(language, "poll_unreadable", label=label) for label in unreadable]
        now = browser_sites.now()
        for row in storage.list_listings(scope_id):
            state = browser_sites.ask(storage, poller, row, scope_id, now)
            if state == "paused":
                change_messages.append(_text(language, "price_paused", label=row["label"], url=row["url"]))
            elif state == "later":
                change_messages.append(_price_later_text(storage, row, language, now))
        if change_messages:
            return change_messages
        return _with_usage_tip(storage, scope_id, sender, language, "poll", _text(language, "poll_no_changes"))

    def run_command(text: str):
        # The canonical command text is matched above, so it never reaches the classifier again.
        return handle_command(storage, registry, poller, text, sender, scope_id, group_id)

    pending_plan_reply = action_plan.handle_pending(storage, scope_id, sender, command_text, language, run_command)
    if pending_plan_reply is not None:
        return pending_plan_reply

    trip_reply = _dispatch_trip_command(storage, scope_id, sender, command_text, language)
    if trip_reply is not None:
        return trip_reply

    # --- spec 012/013: free text becomes a plan of one or more steps ----------
    plan = free_text.classify_plan(command_text, language, trip_free_text.build_context(storage, scope_id))
    if plan and plan[0].kind == free_text.DELETE_GROUP:
        return {"action": "delete_group"}  # spec 016 FR4: the router asks for confirmation and deletes
    plan_reply = action_plan.handle(storage, scope_id, sender, command_text, language, plan, run_command)
    if plan_reply is not None:
        return plan_reply
    # --- end plan -------------------------------------------------------------

    if is_group:
        return ""  # unknown text in a group is chatter: stay quiet (spec 007 FR13)
    return _text(language, "unknown", help=_text(language, "help"))
