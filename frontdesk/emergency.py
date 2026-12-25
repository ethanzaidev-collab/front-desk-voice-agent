"""Recognising an emergency from the caller's words, without a model.

These rules run on every caller turn before the model sees it. The model can raise an emergency as well (the
report_emergency tool), so the two add up: either one is enough, and neither can overrule the other. A false alarm
costs a phone call. A miss could cost much more, so the rules lean towards alarm and ignore "no" and "not".
"""

from __future__ import annotations

import re
import unicodedata

from .address import sound


def _near(first: str, second: str, words: int) -> str:
    """Two expressions within a few words of each other, in either order."""
    gap = rf"(?:\W+\w+){{0,{words}}}\W+"
    return rf"(?:\b(?:{first})\b{gap}(?:{second})\b|\b(?:{second})\b{gap}(?:{first})\b)"


_SMELL = r"smell\w*|smelt|stink\w*|stench|odou?rs?|reek\w*|whiff|fumes?|stinky"
_ODD = r"funny|weird|strange|odd|nasty|yucky|gross|awful|horrible|terrible|sour|sharp|chemical"
_GAS_SPOT = r"stove|range|oven|cooker|meter|furnace|boiler|water heater|gas line|pilot"
_FEELS = (
    r"headaches?|dizzy|dizziness|light ?headed|nause\w*|throwing up|threw up|vomit\w*|foggy|confused|faint\w*|"
    r"passed out|passing out|unconscious|drowsy|woozy|can(?:'t|not) (?:think|wake|breathe)|won't wake|chest (?:feels|is) tight"
)
_ILL = _FEELS + r"|sick|ill|flu|unwell"
_HEAT = r"furnace|boiler|heat(?:er|ing)?|stove|chimney|soot|fumes?"
_TOGETHER = (
    r"everybody|everyone|we all|we both|all of us|both of us|both (?:feel|have)|the whole family|the kids|only when i'm home|the cat|the dog|"
    r"my (?:wife|husband|roommate|sister|brother|kids|children|family) and (?:i|me)|me and my"
)
_ALARM_BOX = (
    r"alarms?|detectors?|monitor|sensor|(?:box|thing|unit) (?:on|in) the (?:wall|hall\w*|ceiling)|c\.?o\.? thing"
)
_SOUNDS = r"beep\w*|(?:chirp|go)\w* (?:like crazy|nuts|wild)|going off|went off|goes off(?! at )|goes crazy|going crazy|blaring|scream\w*|holler\w*|shriek\w*|ringing|won't stop|loud"
_POURS = (
    r"pour\w*|gush\w*|spray\w*|spew\w*|shoot(?:s|ing)|squirt\w*|flowing|streaming|dumping|rushing|everywhere|all over"
)
_BREAKS = r"burst\w*|bust(?:ed)?|split open|snapped|exploded|ruptured|cracked open|came off|come off|blew"
_RULES: list[tuple[str, re.Pattern[str]]] = [
    (kind, re.compile(pattern, re.I))
    for kind, pattern in [
        # --- carbon monoxide: its alarm, or people who feel ill together or since the heating runs
        ("carbon_monoxide", r"\bmonoxide\b"),
        ("carbon_monoxide", r"\bc\W{0,2}o\W?2?\s+(?:alarm|detector|monitor|sensor|thing|poisoning)\b"),
        ("carbon_monoxide", _near(_ALARM_BOX, _SOUNDS, 6)),
        ("carbon_monoxide", _near(_ILL, _TOGETHER, 14)),
        ("carbon_monoxide", _near(_FEELS, _HEAT, 14)),
        (
            "carbon_monoxide",
            rf"\b(?:{_ILL})\b(?:\W+\w+){{0,4}}\W+(?:since|whenever|every time|after)\b(?:\W+\w+){{0,5}}\W+(?:{_HEAT})\b",
        ),
        # --- gas: the smell, the sound, or a line that was hit
        ("gas", _near(_SMELL, r"gas|gassy|propane|sul(?:ph|f)ur\w*|skunk\w*|eggs?|egg", 8)),
        ("gas", r"\brotten\W+(?:eggs?|cabbage)\b"),
        ("gas", r"^(?!.*\b(?:burn|smok|melt|scorch))[\s\S]*" + _near(_SMELL, _GAS_SPOT, 12)),
        ("gas", _near(_SMELL, r"bubbl\w*|grass|ground|outside|yard|street", 12) + r"(?<!sewage)"),
        ("gas", _near(_SMELL, _ODD, 3) + r"(?=[^.]*\b(?:house|home|basement|garage|kitchen|pipes?|yard|outside)\b)"),
        ("gas", r"\b(?:whole|entire) (?:house|place|basement|building|kitchen) (?:\w+ )?(?:stinks|reeks|smells)\b"),
        (
            "gas",
            r"\b(?:gas|propane)(?:\s+(?:line|pipe|meter|stove|oven|cooker|hose|valve|tank|supply))?\W+(?:\w+\W+){0,2}"
            r"(?:leak\w*|escaping|hissing)\b",
        ),
        ("gas", r"\b(?:leak\w*|hissing)(?:\W+\w+){0,2}\W+(?:gas|propane)\b(?!\s+(?:water|boiler|furnace|heater|fire))"),
        ("gas", _near(r"hiss\w*|whoosh\w*|blowing", r"meter|stove|range|gas|propane|ground", 8)),
        (
            "gas",
            _near(
                r"hit|backed into|ran into|crashed into|knocked|dug into|cut|struck",
                r"meter|gas line|yellow (?:line|pipe)|gas pipe",
                6,
            ),
        ),
        # --- fire, smoke, sparks, things that glow or melt
        (
            "fire",
            r"\bon\s+fire\b|\b(?:caught|catching)\s+fire\b|\bflames?\b|\bspark(?:s|ing)\b|\bflickers?\b(?! (?:light|lights))",
        ),
        ("fire", r"^\W*(?:(?:help|please|there's|it's|a|fire)\W+)*fire[sd]?\W*(?:(?:help|please|fire)\W*)*$"),
        ("fire", r"\bthere(?:'s| is| was)\s+(?:a|an)\s+(?:\w+\s+)?fire\b(?!\s+(?:place|pit|alarm))"),
        ("fire", r"\bfire\s+(?:in|at|on|under|behind)\s+(?:the|my|our|a)\b(?! fire ?place)"),
        (
            "fire",
            r"\b(?:stove|oven|furnace|boiler|heater|outlet|wall|chimney|panel|it)\s+(?:just\s+)?(?:caught|is burning|started burning|is glowing)\b",
        ),
        (
            "fire",
            r"\bsmoke\b(?!\s*(?:alarm|detector)s?\b)(?:\W+\w+){0,3}\W+(?:from|out|in|everywhere|pouring|filling|coming|rising)\b",
        ),
        ("fire", r"\b(?:is|are|it's|started|starts?|all)\s+(?:smoking|smoky|hazy)\b"),
        ("fire", _near(_SMELL, r"burning|burnt|smoke|smoky|melt\w*|scorched|singed", 6)),
        (
            "fire",
            _near(
                r"hot to (?:the )?touch|scorch\w*|melting|charred",
                r"wall|outlet|panel|wires?|wiring|plug|cord|thermostat|breaker",
                8,
            ),
        ),
        ("fire", r"\b(?:something|it|heater|boiler|furnace|panel|outlet) (?:just )?(?:exploded|blew up)\b"),
        ("fire", r"\bsomething(?:'s| is) (?:burning|smoking|melting)\b"),
        ("fire", _near(r"roar\w*|burning (?:stuff|bits|pieces)", r"chimney|flue|roof", 8)),
        # --- water that is getting in now
        ("flood", _near(r"pipes?|main|line|tank|hose|hydrant|joint|supply", _BREAKS + r"|broke|broken|split", 5)),
        ("flood", _near(r"valve|faucet|tap|toilet|heater", _BREAKS, 5)),
        ("flood", r"\bflood(?:s|ed|ing)?\b"),
        ("flood", r"\bgush\w*\b|\bgeyser\b"),
        ("flood", _near(r"water|sewage", _POURS, 6)),
        (
            "flood",
            _near(
                r"water|sewage",
                r"ceiling|light fixture|ceiling light|outlet|electrical|fuse box|through the (?:wall|floor)|walls?",
                8,
            )
            + r"(?=[^.]*\b(?:drip\w*|com(?:es|ing)|running|leak\w*|full|pool\w*)\b)",
        ),
        (
            "flood",
            r"\b(?:drip|leak|com|run|seep)\w*\W+(?:down\W+)?(?:through|from|out of)\W+(?:the|my|our)\W+(?:\w+\W+)?(?:ceiling|light|lamp|outlet)\b",
        ),
        ("flood", r"\bceiling\b(?:\W+\w+){0,3}\W+(?:collaps\w+|coming down|caving|sagging|bulging)\b"),
        (
            "flood",
            r"\b(?:can(?:'?t|not)|won't|will not|doesn't)\s+(?:shut|turn|stop)\b(?:\W+\w+){0,3}\W+(?:water|off|overflow\w*)\b(?! all the way)",
        ),
        (
            "flood",
            r"\bstop\s+overflowing\b|\boverflow(?:s|ing)\b(?:\W+\w+){0,6}\W+(?:floor|hall\w*|stairs|bathroom|kitchen|down)\b",
        ),
        (
            "flood",
            r"\b(?:inch(?:es)?|feet|foot|ankle deep|knee deep) of (?:water|sewage)\b|\b(?:ankle|knee)[ -]deep\b|\bstanding water\b",
        ),
        (
            "flood",
            r"\b(?:basement|floor|downstairs|kitchen|house|carpet)\b(?:\W+\w+){0,3}\W+(?:soaked|under ?water|filling up|full of water)\b",
        ),
        (
            "flood",
            r"\bwater(?:'s| is)? (?:\w+ )?(?:rising|coming (?:in|up|through|down|from|out of)|running down)\b(?!\W+(?:the|my|our)\W+(?:\w+\W+)?(?:tap|faucet|shower|sink)s?\b)",
        ),
        (
            "flood",
            r"\b(?:raining|pouring) (?:inside|in(?:to)? (?:my|the|our))\b|\bup to (?:my|the|our) (?:ankles?|knees?|socks|shins?)\b",
        ),
        (
            "flood",
            r"\bwater(?:\W+\w+){0,2}\W+(?:everywhere|all over)\b|\bneed to (?:shut|turn) (?:it|the water|my water|everything) off\b",
        ),
        ("flood", _near(r"sewage", r"spill\w*|floor|tub|backing up|coming up", 8)),
    ]
]
# "You replaced a burst pipe last year" is no flood today. Only for water: with gas or smoke nobody gambles on grammar.
_OVER = re.compile(
    r"\b(?:last|this past) (?:year|month|summer|winter|spring|fall|week|time)\b|\b(?:years?|months?|weeks?) ago\b"
    r"|\b(?:already|got|was|were|been) (?:fixed|repaired|replaced|cleaned up)\b|\bwho (?:fixed|repaired|replaced)\b"
    r"|\b(?:you|guys?|they|he|she) (?:fixed|repaired|replaced)\b",
    re.I,
)
_NOW = re.compile(
    r"\b(?:right now|again|still|at the moment|as we speak|help|hurry|just (?:now|burst|broke|split|blew|started|came|gave|flooded|exploded))\b",
    re.I,
)
# A detector that wants a battery sounds like one that found something. The word battery decides, unless they feel ill.
_BATTERY = re.compile(r"\bbatter(?:y|ies)\b(?<!not the low battery)(?<!not the battery)", re.I)
# Someone who wants to buy a detector is no emergency either, as long as nothing beeps and nobody feels ill.
_ERRAND = re.compile(
    r"\b(?:install\w*|put in|fit|buy|sell|quote|how much|price|test|replace|need an?|want an?|new)\b", re.I
)
_ILL_NOW, _LOUD_NOW = re.compile(rf"\b(?:{_ILL})\b", re.I), re.compile(rf"\b(?:{_SOUNDS})", re.I)
ORDER = ("gas", "carbon_monoxide", "fire", "flood")  # when several match, the most dangerous one decides the script


def normalise(text: str) -> str:
    """Undo tricks and accidents that would hide a word: odd Unicode forms, curly quotes, invisible characters."""
    text = unicodedata.normalize("NFKC", text).replace("\u2019", "'")
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def detect(text: str) -> str | None:
    clean = normalise(text)
    kinds = {kind for kind, pattern in _RULES if pattern.search(clean)}
    if "flood" in kinds and _OVER.search(clean) and not _NOW.search(clean):
        kinds.discard("flood")
    errand = _BATTERY.search(clean) or (_ERRAND.search(clean) and not _LOUD_NOW.search(clean))
    if "carbon_monoxide" in kinds and errand and not _ILL_NOW.search(clean):
        kinds.discard("carbon_monoxide")
    return next((kind for kind in ORDER if kind in kinds), None)


SHOUTS = {
    sound([word]): kind for word, kind in (("gas", "gas"), ("gaff", "gas"), ("smoke", "fire"), ("smoking", "fire"))
}


def shouted(text: str) -> str | None:
    """A single word in answer to "How can I help?". Speech recognition writes "Guess" or "Gaff" for a shout of "Gas!"."""
    words = re.findall(r"[a-z]+", normalise(text).lower())
    return SHOUTS.get(sound(words)) if len(words) == 1 else None
