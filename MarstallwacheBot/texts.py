"""Every user-facing text of the festival bot, German and English (spec 010).

Use ``t(key, language, **fields)``. German is the default (FR30); an unknown
language falls back to it. Texts never carry phone numbers or chat ids
(Privacy NFR): they only name plan names and shifts.

Placeholders used across texts:
  name, other, requester, a, b   plan names
  shift, old, new, my_shift, their_shift, shift_a, shift_b
                                 one shift, already rendered with shift_line
  lines, shifts                  several rendered lines, one per line
  error                          operator notices only: what went wrong
  end (op_purged)                end of the last shift
  day, chore, start, end, names  parts of a shift; names = "Clara, Ben"
  schedule                       schedule.describe(...) output
  n, item, max                   numbered choices
"""

TEXTS = {
    "de": {
        # Joining (FR5-FR10)
        "greeting": (
            "Hallo! Ich bin der Schichtbot fürs Festival. Ich erinnere dich an "
            "deine Schichten.\nBitte schick mir zuerst das Stichwort."
        ),
        "keyword_wrong": (
            "Das ist leider nicht das Stichwort. Frag bei der Festival-Orga nach "
            "und schick es mir dann einfach."
        ),
        "accepted": "Willkommen! Wie heißt du im Schichtplan?",
        "name_not_found": (
            "„{name}“ finde ich nicht im Plan. Schreib deinen Namen bitte so, "
            "wie er im Plan steht."
        ),
        "name_candidates": "Wer davon bist du?\n{lines}\nAntworte mit der Nummer.",
        "confirm_name": "Bist du {name}? (ja/nein)",
        "ask_name_again": "Okay. Wie heißt du im Plan?",
        "name_taken": (
            "{name} ist schon vergeben. Möchtest du stattdessen Erinnerungen "
            "für {name} bekommen? (ja/nein)"
        ),
        "claimed": (
            "Danke, {name}! Deine Schichten:\n{shifts}\n\n"
            "Wann möchtest du erinnert werden? Zum Beispiel „abends vorher um 8 "
            "und eine halbe Stunde vorher“. Wenn du nichts sagst, erinnere ich "
            "dich 60 Minuten vorher."
        ),
        # Households (FR11-FR14)
        "confirm_follow": "Soll ich dich auch an die Schichten von {name} erinnern? (ja/nein)",
        "follow_candidates": "Wen meinst du?\n{lines}\nAntworte mit der Nummer.",
        "follow_done": "Erledigt. Du bekommst jetzt auch die Erinnerungen für {name}.",
        "person_not_found": "Ich finde {name} nicht im Plan.",
        "unfollow_done": "Erledigt. Für {name} bekommst du nichts mehr.",
        "unfollow_own": (
            "Deine eigenen Schichten ({name}) kann ich nicht abbestellen. "
            "Mit „pause“ kannst du alle Erinnerungen anhalten."
        ),
        "not_following": "Für {name} bekommst du gar keine Erinnerungen.",
        # Reminder schedule (FR15-FR20)
        "schedule_confirm": "Ich erinnere dich {schedule}. Passt das? (ja/nein)",
        "schedule_unclear": (
            "Das habe ich nicht verstanden. Schreib zum Beispiel: "
            "„abends vorher um 8 und eine halbe Stunde vorher“."
        ),
        "schedule_stored": "Gespeichert. Ich erinnere dich {schedule}.",
        "schedule_default_kept": "Gut, ich erinnere dich 60 Minuten vorher.",
        "pause_done": "Erinnerungen sind angehalten. Schreib „weiter“, wenn du wieder welche willst.",
        "resume_done": "Erinnerungen sind wieder an.",
        "reminder_own": "Erinnerung: deine Schicht {shift}",
        "reminder_other": "Erinnerung: Schicht von {name}: {shift}",
        # Change notices (FR3, FR13)
        "change_added_own": "Neu im Plan für dich: {shift}",
        "change_added_other": "Neu im Plan für {name}: {shift}",
        "change_removed_own": "Nicht mehr im Plan für dich: {shift}",
        "change_removed_other": "Nicht mehr im Plan für {name}: {shift}",
        "change_moved_own": "Deine Schicht hat sich verschoben:\nvorher {old}\njetzt {new}",
        "change_moved_other": "Die Schicht von {name} hat sich verschoben:\nvorher {old}\njetzt {new}",
        # Questions (FR21-FR23)
        "shift_line": "{day} {start}–{end} {chore}{others}",
        "shift_line_other": "{name}: {day} {start}–{end} {chore}{others}",
        "others_with": ", mit {names}",
        "others_none": ", allein",
        "list_today": "Heute:\n{lines}",
        "list_day": "{day}:\n{lines}",
        "list_all": "Alle Schichten:\n{lines}",
        "no_shifts_today": "Heute hast du keine Schichten.",
        "no_shifts_day": "Am {day} hast du keine Schichten.",
        "no_shifts": "Im Plan stehen keine Schichten für dich.",
        "partners": "Am {day} bei {chore} ({start}–{end}) bist du mit {names}.",
        "partners_alone": "Am {day} bei {chore} ({start}–{end}) ist niemand sonst eingetragen.",
        "partners_not_found": "Ich finde keine kommende Schicht {chore} für dich.",
        # Dialogue helpers
        "numbered_line": "{n}. {item}",
        "choice_invalid": "Bitte antworte mit einer Zahl von 1 bis {max}.",
        "cancelled": "Okay, ich habe nichts geändert.",
        "unclear": (
            "Das habe ich nicht verstanden. Was meinst du? "
            "Schreib „hilfe“, dann zeige ich dir, was geht."
        ),
        "help": (
            "Heute: „was hab ich heute?“\n"
            "Ein Tag: „was hab ich am Samstag?“\n"
            "Alles: „alle meine Schichten“\n"
            "Mit wem: „mit wem mach ich Tor?“\n"
            "Erinnerung: „erinnere mich abends vorher um 8“\n"
            "Familie: „erinnere mich auch für Anna“\n"
            "Tauschen: „ich will Tor am Samstag mit Ben tauschen“\n"
            "Sonst: „pause“, „weiter“, „english“, „raus“"
        ),
        "language_switched": "Alles klar, ab jetzt schreibe ich auf Deutsch.",
        "confirm_leave": (
            "Willst du wirklich raus? Dann gebe ich {name} frei und schicke "
            "dir nichts mehr. (ja/nein)"
        ),
        "leave_done": "Erledigt. Du bekommst nichts mehr von mir. Schönes Festival!",
        # Swaps (FR25-FR29)
        "swap_choose_own": "Welche deiner Schichten meinst du?\n{lines}\nAntworte mit der Nummer.",
        "swap_choose_other": "Welche Schicht von {name} meinst du?\n{lines}\nAntworte mit der Nummer.",
        "swap_other_not_found": "So eine Schicht hat {name} nicht. Ich habe nichts geändert.",
        "swap_no_own_shift": "So eine Schicht hast du nicht. Ich habe nichts geändert.",
        "swap_already_on": "{name} ist für diese Schicht schon eingeteilt. Ich habe nichts geändert.",
        "swap_you_already_on": (
            "Du bist für diese Schicht von {name} schon eingeteilt. Ich habe nichts geändert."
        ),
        "swap_statement": (
            "Du gibst {my_shift} an {other}.\n{other} gibt dir {their_shift}.\n"
            "Soll ich {other} fragen? (ja/nein)"
        ),
        "swap_statement_handover": (
            "Du gibst {my_shift} an {other} ab.\nSoll ich {other} fragen? (ja/nein)"
        ),
        "swap_sent": "Ich habe {other} gefragt und sage dir Bescheid.",
        "swap_gone": "Diese Anfrage ist schon beantwortet oder abgelaufen.",
        "swap_refused": "Diese Anfrage kannst du nicht beantworten.",
        "swap_request_own": (
            "{requester} möchte mit dir tauschen:\n"
            "Du bekommst {my_shift}.\nDu gibst {their_shift} ab.\n"
            "Einverstanden? (ja/nein)"
        ),
        "swap_request_other": (
            "{requester} möchte mit {name} tauschen:\n"
            "{name} bekommt {my_shift}.\n{name} gibt {their_shift} ab.\n"
            "Einverstanden? (ja/nein)"
        ),
        "swap_request_handover_own": (
            "{requester} möchte dir eine Schicht abgeben: {my_shift}\n"
            "Übernimmst du sie? (ja/nein)"
        ),
        "swap_request_handover_other": (
            "{requester} möchte {name} eine Schicht abgeben: {my_shift}\n"
            "Übernimmt {name} sie? (ja/nein)"
        ),
        "swap_open_list": "Es gibt mehrere offene Anfragen:\n{lines}\nAntworte mit der Nummer.",
        "swap_applied": (
            "Getauscht! {a} hat jetzt {shift_a}.\n{b} hat jetzt {shift_b}.\n"
            "Der Plan ist geändert."
        ),
        "swap_applied_handover": "Abgegeben! {b} hat jetzt {shift_b} statt {a}. Der Plan ist geändert.",
        "swap_declined": "{other} möchte nicht tauschen. Es bleibt alles, wie es ist.",
        "swap_declined_ack": "Okay, ich sage {requester} Bescheid. Es bleibt alles, wie es ist.",
        "swap_expired": (
            "{other} hat nicht rechtzeitig geantwortet. Die Anfrage ist "
            "verfallen, es bleibt alles, wie es ist."
        ),
        "swap_failed": (
            "Der Tausch zwischen {a} und {b} hat nicht geklappt, weil sich der "
            "Plan geändert hat. Es bleibt alles, wie es im Plan steht."
        ),
        # Operator notices (FR2, FR4, FR27, FR29, FR33)
        "op_unreadable_rows": "Schichtplan: diese Zeilen konnte ich nicht lesen:\n{lines}",
        "op_plan_unreachable": (
            "Schichtplan nicht lesbar: {error}\nIch arbeite mit dem letzten "
            "guten Stand weiter."
        ),
        "op_google_login": (
            "Google-Anmeldung nötig: {error}\nBitte google_login.py auf deinem "
            "Rechner ausführen und das Token neu hinterlegen."
        ),
        "op_swap_failed": (
            "Tausch fehlgeschlagen zwischen {a} und {b}: {error}\nIm Plan wurde nichts geschrieben."
        ),
        "op_purged": (
            "Das Festival ist seit 7 Tagen vorbei (letzte Schicht {end}). "
            "Ich habe alle Daten gelöscht. Der Plan bleibt unverändert."
        ),
    },
    "en": {
        # Joining (FR5-FR10)
        "greeting": (
            "Hello! I am the festival shift bot. I remind you of your shifts.\n"
            "Please send me the keyword first."
        ),
        "keyword_wrong": (
            "Sorry, that is not the keyword. Ask the festival team for it and "
            "then just send it to me."
        ),
        "accepted": "Welcome! What is your name in the shift plan?",
        "name_not_found": (
            "I can't find \"{name}\" in the plan. Please write your name the "
            "way it is in the plan."
        ),
        "name_candidates": "Which one are you?\n{lines}\nAnswer with the number.",
        "confirm_name": "Are you {name}? (yes/no)",
        "ask_name_again": "Okay. What's your name in the plan?",
        "name_taken": (
            "{name} is already taken. Would you like to get reminders for "
            "{name} instead? (yes/no)"
        ),
        "claimed": (
            "Thanks, {name}! Your shifts:\n{shifts}\n\n"
            "When would you like to be reminded? For example \"the evening "
            "before at 8 and half an hour before\". If you don't say, I'll "
            "remind you 60 minutes before."
        ),
        # Households (FR11-FR14)
        "confirm_follow": "Shall I also remind you of {name}'s shifts? (yes/no)",
        "follow_candidates": "Who do you mean?\n{lines}\nAnswer with the number.",
        "follow_done": "Done. You will now also get the reminders for {name}.",
        "person_not_found": "I can't find {name} in the plan.",
        "unfollow_done": "Done. You won't get anything for {name} any more.",
        "unfollow_own": (
            "I can't stop your own shifts ({name}). Write \"pause\" to stop all "
            "reminders for a while."
        ),
        "not_following": "You don't get any reminders for {name}.",
        # Reminder schedule (FR15-FR20)
        "schedule_confirm": "I'll remind you {schedule}. Is that right? (yes/no)",
        "schedule_unclear": (
            "I didn't understand that. Write for example: "
            "\"the evening before at 8 and half an hour before\"."
        ),
        "schedule_stored": "Saved. I'll remind you {schedule}.",
        "schedule_default_kept": "Good, I'll remind you 60 minutes before.",
        "pause_done": "Reminders are paused. Write \"resume\" when you want them again.",
        "resume_done": "Reminders are on again.",
        "reminder_own": "Reminder: your shift {shift}",
        "reminder_other": "Reminder: {name}'s shift: {shift}",
        # Change notices (FR3, FR13)
        "change_added_own": "New in the plan for you: {shift}",
        "change_added_other": "New in the plan for {name}: {shift}",
        "change_removed_own": "No longer in the plan for you: {shift}",
        "change_removed_other": "No longer in the plan for {name}: {shift}",
        "change_moved_own": "Your shift has moved:\nbefore {old}\nnow {new}",
        "change_moved_other": "{name}'s shift has moved:\nbefore {old}\nnow {new}",
        # Questions (FR21-FR23)
        "shift_line": "{day} {start}–{end} {chore}{others}",
        "shift_line_other": "{name}: {day} {start}–{end} {chore}{others}",
        "others_with": ", with {names}",
        "others_none": ", alone",
        "list_today": "Today:\n{lines}",
        "list_day": "{day}:\n{lines}",
        "list_all": "All shifts:\n{lines}",
        "no_shifts_today": "You have no shifts today.",
        "no_shifts_day": "You have no shifts on {day}.",
        "no_shifts": "There are no shifts for you in the plan.",
        "partners": "For {day}'s {chore} ({start}–{end}) you are with {names}.",
        "partners_alone": "For {day}'s {chore} ({start}–{end}) nobody else is down.",
        "partners_not_found": "I can't find an upcoming {chore} shift for you.",
        # Dialogue helpers
        "numbered_line": "{n}. {item}",
        "choice_invalid": "Please answer with a number from 1 to {max}.",
        "cancelled": "Okay, I haven't changed anything.",
        "unclear": (
            "I didn't understand that. What do you mean? "
            "Write \"help\" and I'll show you what you can ask."
        ),
        "help": (
            "Today: \"what do I have today?\"\n"
            "A day: \"what do I have on Saturday?\"\n"
            "Everything: \"all my shifts\"\n"
            "Who with: \"who am I with at Tor?\"\n"
            "Reminders: \"remind me the evening before at 8\"\n"
            "Family: \"also remind me for Anna\"\n"
            "Swap: \"I want to swap Tor on Saturday with Ben\"\n"
            "Other: \"pause\", \"resume\", \"deutsch\", \"leave\""
        ),
        "language_switched": "All right, I'll write in English from now on.",
        "confirm_leave": (
            "Do you really want to leave? Then I'll free up {name} and send "
            "you nothing more. (yes/no)"
        ),
        "leave_done": "Done. You won't get anything more from me. Enjoy the festival!",
        # Swaps (FR25-FR29)
        "swap_choose_own": "Which of your shifts do you mean?\n{lines}\nAnswer with the number.",
        "swap_choose_other": "Which of {name}'s shifts do you mean?\n{lines}\nAnswer with the number.",
        "swap_other_not_found": "{name} has no such shift. I haven't changed anything.",
        "swap_no_own_shift": "You have no such shift. I haven't changed anything.",
        "swap_already_on": "{name} is already on this shift. I haven't changed anything.",
        "swap_you_already_on": "You're already on this shift of {name}'s. I haven't changed anything.",
        "swap_statement": (
            "You give {my_shift} to {other}.\n{other} gives you {their_shift}.\n"
            "Shall I ask {other}? (yes/no)"
        ),
        "swap_statement_handover": (
            "You hand {my_shift} over to {other}.\nShall I ask {other}? (yes/no)"
        ),
        "swap_sent": "I've asked {other} and will let you know.",
        "swap_gone": "This request has already been answered or has run out.",
        "swap_refused": "You can't answer this request.",
        "swap_request_own": (
            "{requester} would like to swap with you:\n"
            "You get {my_shift}.\nYou give up {their_shift}.\n"
            "Do you agree? (yes/no)"
        ),
        "swap_request_other": (
            "{requester} would like to swap with {name}:\n"
            "{name} gets {my_shift}.\n{name} gives up {their_shift}.\n"
            "Do you agree? (yes/no)"
        ),
        "swap_request_handover_own": (
            "{requester} would like to hand you a shift: {my_shift}\n"
            "Will you take it? (yes/no)"
        ),
        "swap_request_handover_other": (
            "{requester} would like to hand {name} a shift: {my_shift}\n"
            "Will {name} take it? (yes/no)"
        ),
        "swap_open_list": "There are several open requests:\n{lines}\nAnswer with the number.",
        "swap_applied": (
            "Swapped! {a} now has {shift_a}.\n{b} now has {shift_b}.\n"
            "The plan has been updated."
        ),
        "swap_applied_handover": "Handed over! {b} now has {shift_b} instead of {a}. The plan has been updated.",
        "swap_declined": "{other} doesn't want to swap. Everything stays as it is.",
        "swap_declined_ack": "Okay, I'll let {requester} know. Everything stays as it is.",
        "swap_expired": (
            "{other} didn't answer in time. The request has run out, "
            "everything stays as it is."
        ),
        "swap_failed": (
            "The swap between {a} and {b} didn't work because the plan has "
            "changed. Everything stays as it is in the plan."
        ),
        # Operator notices (FR2, FR4, FR27, FR29, FR33)
        "op_unreadable_rows": "Shift plan: I couldn't read these rows:\n{lines}",
        "op_plan_unreachable": (
            "Shift plan can't be read: {error}\nI'm carrying on with the last "
            "good reading."
        ),
        "op_google_login": (
            "Google login needed: {error}\nPlease run google_login.py on your "
            "machine and put the new token in place."
        ),
        "op_swap_failed": (
            "Swap failed between {a} and {b}: {error}\nNothing was written to the plan."
        ),
        "op_purged": (
            "The festival ended 7 days ago (last shift {end}). I've deleted "
            "all data. The plan is unchanged."
        ),
    },
}

DEFAULT_LANGUAGE = "de"

_WEEKDAYS = {
    "de": (
        ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"),
        ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"),
    ),
    "en": (
        ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
        ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    ),
}


def _language(language):
    return language if language in TEXTS else DEFAULT_LANGUAGE


def t(key, language, **fields):
    """The text ``key`` in ``language`` (German if unknown), filled with ``fields``."""
    return TEXTS[_language(language)][key].format(**fields)


def weekday(index, language, long=False):
    """Weekday name for ``date.weekday()`` ``index`` (0 = Monday)."""
    return _WEEKDAYS[_language(language)][1 if long else 0][index]
