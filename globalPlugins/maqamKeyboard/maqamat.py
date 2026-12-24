# -*- coding: UTF-8 -*-
# Maqam theory: scales, ajnas (tetrachords/pentachords), and live assembly.
# Pure data + math, ported faithfully from the verified web simulator.
# Frequencies are derived from cents so quarter tones are exact.

import math

# Concert note name -> base frequency (A4 = 440 reference, 4th octave)
NOTE_FREQ = {
    "C": 261.63, "C#": 277.18, "Db": 277.18, "D": 293.66, "D#": 311.13,
    "Eb": 311.13, "E": 329.63, "F": 349.23, "F#": 369.99, "Gb": 369.99,
    "G": 392.00, "G#": 415.30, "Ab": 415.30, "A": 440.00, "A#": 466.16,
    "Bb": 466.16, "B": 493.88,
}

# Concert-pitch tuning. The NOTE_FREQ table above is at A4 = 440 Hz; this factor
# rescales every note so the user can match other instruments or recordings
# (e.g. 442 for some orchestras, 432 for certain traditional tunings).
_TUNING_FACTOR = 1.0


def set_concert_pitch(hz):
    """Set the A4 reference frequency in Hz (default 440)."""
    global _TUNING_FACTOR
    try:
        _TUNING_FACTOR = float(hz) / 440.0
    except Exception:
        _TUNING_FACTOR = 1.0

# Each maqam: name, arabic, tonic, quarter-tone flag, the 7 scale degrees in
# cents (one octave), and an optional jins decomposition (lower/upper/join).
# 'lower'/'upper' name ajnas; 'join' is 500 (4th) or 700 (5th). Maqams without
# a decomposition (half-tonic ones) keep their raw degree array.
MAQAMS = [
    {"n": "Rast", "ar": u"راست", "tonic": "C", "q": True,
     "deg": [0, 200, 350, 500, 700, 900, 1050], "lower": "Rast", "upper": "Rast", "join": 700},
    {"n": "Bayati", "ar": u"بياتي", "tonic": "D", "q": True,
     "deg": [0, 150, 300, 500, 700, 800, 1000], "lower": "Bayati", "upper": "Nahawand", "join": 500},
    {"n": "Hijaz", "ar": u"حجاز", "tonic": "D", "q": False,
     "deg": [0, 100, 400, 500, 700, 800, 1000], "lower": "Hijaz", "upper": "Nahawand", "join": 500},
    # Saba: D, E-half-flat, F, Gb, A, Bb, C (octave D can be Db). The upper
    # region (A, Bb, C) is natural, NOT Hijaz. Saba's ajnas overlap and don't
    # fit the simple lower/upper model, so it is kept as a fixed scale.
    # Degrees from D: 0, 150, 300, 400(Gb), 700, 800, 1000.
    {"n": "Saba", "ar": u"صبا", "tonic": "D", "q": True,
     "deg": [0, 150, 300, 400, 700, 800, 1000]},
    {"n": "Kurd", "ar": u"كرد", "tonic": "D", "q": False,
     "deg": [0, 100, 300, 500, 700, 800, 1000], "lower": "Kurd", "upper": "Nahawand", "join": 500},
    {"n": "Nahawand", "ar": u"نهاوند", "tonic": "C", "q": False,
     "deg": [0, 200, 300, 500, 700, 800, 1100], "lower": "Nahawand", "upper": "Hijaz", "join": 700},
    {"n": "Ajam", "ar": u"عجم", "tonic": "Bb", "q": False,
     "deg": [0, 200, 400, 500, 700, 900, 1100], "lower": "Ajam", "upper": "Ajam", "join": 700},
    # Sikah: the base of a whole family. Sikah trichord (E-half-flat, F, G) with
    # a pentachord upper jins on the 3rd degree (G) that the player can swap to
    # change the maqam: Rast-pentachord = Sikah, Hijaz = Huzam, Bayati = Iraq,
    # Saba = Bastanigar. Tonic is E-HALF-FLAT (50 cents below E).
    # Default (Rast upper) cents from E-half-flat: 0, 150, 350, 550, 700, 850, 1050.
    {"n": "Sikah", "ar": u"سيكاه", "tonic": "E", "tonicCents": -50, "q": True,
     "deg": [0, 150, 350, 550, 700, 850, 1050],
     "lower": "SikahTri", "upper": "Rast.5", "join": 350},
    {"n": "Suznak", "ar": u"سوزناك", "tonic": "C", "q": True,
     "deg": [0, 200, 350, 500, 700, 800, 1100], "lower": "Rast", "upper": "Hijaz", "join": 700},
    {"n": "Nikriz", "ar": u"نكريز", "tonic": "C", "q": False,
     "deg": [0, 200, 300, 600, 700, 900, 1000], "lower": "Nikriz", "upper": "NahawandTri", "join": 700},
    {"n": "Athar Kurd", "ar": u"أثر كرد", "tonic": "C", "q": False,
     "deg": [0, 100, 300, 600, 700, 800, 1100]},
    {"n": "Hijazkar", "ar": u"حجازكار", "tonic": "C", "q": False,
     "deg": [0, 100, 400, 500, 700, 800, 1100], "lower": "Hijaz", "upper": "Hijaz", "join": 700},
    # Bayati Shuri (= Qarjighar): Bayati tetrachord (D, E-half-flat, F, G) + Hijaz
    # tetrachord on the 4th degree (G, Ab, B, C). Cents: 0,150,300,500,600,900,1000.
    {"n": "Bayati Shuri", "ar": u"بياتي شوري", "tonic": "D", "q": True,
     "deg": [0, 150, 300, 500, 600, 900, 1000], "lower": "Bayati", "upper": "Hijaz", "join": 500},
    {"n": "Farahfaza", "ar": u"فرحفزا", "tonic": "G", "q": False,
     "deg": [0, 200, 300, 500, 700, 800, 1000], "lower": "Nahawand", "upper": "Nahawand", "join": 500},
    # Mahur: like Rast but with a natural (major) 7th instead of the neutral one.
    # Its upper region isn't a plain Rast jins, so it is kept as a fixed scale.
    {"n": "Mahur", "ar": u"ماهور", "tonic": "C", "q": True,
     "deg": [0, 200, 350, 500, 700, 900, 1100]},
    {"n": "Awj Ara", "ar": u"أوج آرا", "tonic": "B", "tonicCents": -50, "q": True,
     "deg": [0, 150, 350, 500, 700, 850, 1000]},
    # Shawq Afza: Jins Ajam (C, D, E, F) + Jins Hijaz on G (G, Ab, B, C). This
    # differs from Suznak (which has Jins Rast, with a neutral E-half-flat) by
    # using a natural major third. Cents: 0,200,400,500,700,800,1100. No quarter
    # tone in the lower jins.
    {"n": "Shawq Afza", "ar": u"شوق أفزا", "tonic": "C", "q": False,
     "deg": [0, 200, 400, 500, 700, 800, 1100], "lower": "Ajam", "upper": "Hijaz", "join": 700},
    {"n": "Lami", "ar": u"لامي", "tonic": "D", "q": False,
     "deg": [0, 100, 300, 500, 600, 800, 1000], "lower": "Kurd", "upper": "Kurd", "join": 500},
    # Saba Zamzam: Kurd trichord (D, Eb, F) + Hijaz + Ajam. Kept as a fixed scale.
    {"n": "Saba Zamzam", "ar": u"صبا زمزم", "tonic": "D", "q": False,
     "deg": [0, 100, 300, 400, 700, 800, 1000]},
    # Bayati Husseini (Husseini): a Bayati jins on D joined at the FIFTH to a
    # second Bayati jins on A (A, B-half-flat, C, D). It differs from plain Bayati
    # only at the 6th degree — B-half-flat (850) instead of B-flat (800) — giving
    # the upper region its own Bayati colour. Tonic D.
    {"n": "Bayati Husseini", "ar": u"بياتي حسيني", "tonic": "D", "q": True,
     "deg": [0, 150, 300, 500, 700, 850, 1000], "lower": "Bayati", "upper": "Bayati", "join": 700},
    # Nayruz (Nairuz): a Rast pentachord below, joined at the FIFTH to a Bayati
    # jins above (NOT Nahawand). So it is Rast up to the fifth, then Bayati on the
    # fifth: the 6th is B-half-flat (850) and the 7th C natural (1000), where plain
    # Rast has 900 and 1050. Tonic C, like Rast.
    {"n": "Nayruz", "ar": u"نيروز", "tonic": "C", "q": True,
     "deg": [0, 200, 350, 500, 700, 850, 1000], "lower": "Rast", "upper": "Bayati", "join": 700},
    # --- Regional / classical additions (3.9.2) ---
    # Yakah: Rast transposed to the low G register (Yakah = the low G tonic in the
    # Arabic tone system). Same interval structure as Rast, deeper tessitura.
    {"n": "Yakah", "ar": u"يكاه", "tonic": "G", "q": True,
     "deg": [0, 200, 350, 500, 700, 900, 1050], "lower": "Rast", "upper": "Rast", "join": 700},
    # Awj Iraq: the Iraq family on A-half-flat (Awj). A Sikah-type tonic a
    # half-flat above A, with a Bayati/Iraq colour above. Tonic A, -50 cents.
    {"n": "Awj Iraq", "ar": u"أوج عراق", "tonic": "A", "tonicCents": -50, "q": True,
     "deg": [0, 150, 300, 500, 700, 850, 1000], "lower": "Bayati", "upper": "Bayati", "join": 500},
    # Shadd Araban: Yakah (low G) tonic with a Hijaz jins on the tonic AND a Hijaz
    # above — the "double Hijaz" colour. Cents from G: Hijaz (0,100,400,500) then
    # Hijaz on the fifth (700,800,1100).
    {"n": "Shadd Araban", "ar": u"شد عربان", "tonic": "G", "q": False,
     "deg": [0, 100, 400, 500, 700, 800, 1100], "lower": "Hijaz", "upper": "Hijaz", "join": 700},
    # Suzidil: the Hijazkar family transposed to A — a Hijaz jins on the tonic and
    # a Hijaz jins on the fifth (Hijazkar = symmetric double Hijaz). Tonic A.
    {"n": "Suzidil", "ar": u"سوزديل", "tonic": "A", "q": False,
     "deg": [0, 100, 400, 500, 700, 800, 1100], "lower": "Hijaz", "upper": "Hijaz", "join": 700},
    # Hijazkar Kurd: a Kurd jins on the tonic (G) with chromatic tension above —
    # Kurd below (0,100,300,500) joined to a Kurd/Hijaz upper for the "kar" tension.
    {"n": "Hijazkar Kurd", "ar": u"حجازكار كرد", "tonic": "G", "q": False,
     "deg": [0, 100, 300, 500, 700, 800, 1100], "lower": "Kurd", "upper": "Hijaz", "join": 700},
    # Bastanigar: a Sikah base (E-half-flat tonic) with an upper Saba colour — the
    # 4th is lowered (Saba's diminished character) above the Sikah trichord.
    {"n": "Bastanigar", "ar": u"بستنكار", "tonic": "E", "tonicCents": -50, "q": True,
     "deg": [0, 150, 350, 450, 700, 850, 1050], "lower": "Rast", "upper": "Saba", "join": 700},
    # Rahat al-Arwah: Sikah family on E-half-flat with a Huzam (Hijaz-on-3rd)
    # upper structure — the "comfort of souls", a plaintive Sikah/Huzam colour.
    {"n": "Rahat al-Arwah", "ar": u"راحة الأرواح", "tonic": "E", "tonicCents": -50, "q": True,
     "deg": [0, 150, 350, 500, 800, 850, 1050], "lower": "Rast", "upper": "Hijaz", "join": 500},
]

# Family (the jins on the first degree groups maqamat into families) and a short
# mood/character note for each maqam, used by the "maqam info" command. Moods are
# the traditional associations described in Arabic music theory.
MAQAM_INFO = {
    "Rast": ("Rast", "dignified, sober and proud; the cornerstone maqam"),
    "Bayati": ("Bayati", "warm and tender, very common in folk and devotional song"),
    "Hijaz": ("Hijaz", "evocative of the desert; longing and spiritual"),
    "Saba": ("Saba", "deeply sad and aching, with a uniquely tight third"),
    "Kurd": ("Kurd", "plaintive and gentle, simple and modern-sounding"),
    "Nahawand": ("Nahawand", "like the Western minor; romantic and emotional"),
    "Ajam": ("Ajam", "like the Western major; bright, open and stately"),
    "Sikah": ("Sikah", "soft and contemplative, resting on a quarter tone"),
    "Huzam": ("Sikah", "passionate and a little melancholic, from the Sikah family"),
    "Iraq": ("Sikah", "from the Sikah family; resting on a quarter tone, grave and reflective"),
    "Bastanigar": ("Sikah", "a Sikah-family maqam with a Saba colour above; plaintive and intricate"),
    "Suznak": ("Rast", "Rast made yearning by an upper Hijaz colour"),
    "Nikriz": ("Nikriz", "mysterious and tense, with an augmented step"),
    "Athar Kurd": ("Nikriz", "dramatic and exotic, with a raised fourth"),
    "Hijazkar": ("Hijaz", "symmetrical and grand, Hijaz on both halves"),
    "Bayati Shuri": ("Bayati", "Bayati turning to Hijaz above; complex and expressive"),
    "Farahfaza": ("Nahawand", "soft minor colour, a relative of Nahawand"),
    "Mahur": ("Ajam", "bright major, often virtuosic and lively"),
    "Awj Ara": ("Sikah", "a refined Sikah-family maqam, subtle and elevated"),
    "Shawq Afza": ("Ajam", "major lower half with a Hijaz upper; 'increasing longing'"),
    "Lami": ("Kurd", "a gentle Kurd-family maqam"),
    "Saba Zamzam": ("Saba", "a brighter cousin of Saba, less severe"),
    "Bayati Husseini": ("Bayati", "Bayati doubled at the fifth; the classic Husseini colour, noble and serene"),
    "Nayruz": ("Rast", "Rast below, Bayati above the fifth; a gentle, pastoral shading of Rast"),
    "Yakah": ("Rast", "Rast in the deep low-G register; grave, grounded and resonant"),
    "Awj Iraq": ("Sikah", "the Iraq family voiced from Awj (A-half-flat); plaintive and searching"),
    "Shadd Araban": ("Hijaz", "a double-Hijaz colour from the low Yakah G; ceremonial and stern"),
    "Suzidil": ("Hijaz", "the Hijazkar symmetry (Hijaz on tonic and fifth) voiced from A; ornate and tense"),
    "Hijazkar Kurd": ("Kurd", "a Kurd tonic with chromatic Hijaz tension above; dark and dramatic"),
    "Bastanigar": ("Sikah", "a Sikah base with an upper Saba colour; melancholic and inward"),
    "Rahat al-Arwah": ("Sikah", "Sikah with a Huzam upper structure; the 'comfort of souls', tender and consoling"),
}

# Ajnas as cents-from-root. Tetrachords span to the 4th (500) or 5th-extended
# pentachords (".P" forms). Upper ajnas are rooted on the join.
LOWER_AJNAS = {
    "Rast": [0, 200, 350, 500], "Nahawand": [0, 200, 300, 500],
    "Hijaz": [0, 100, 400, 500], "Kurd": [0, 100, 300, 500],
    "Ajam": [0, 200, 400, 500], "Bayati": [0, 150, 300, 500],
    "Saba": [0, 150, 300, 400], "Nikriz": [0, 200, 300, 600],
    "Rast.P": [0, 200, 350, 500, 700], "Nahawand.P": [0, 200, 300, 500, 700],
    "Ajam.P": [0, 200, 400, 500, 700], "Nikriz.P": [0, 200, 300, 600, 700],
    "Saba.P": [0, 150, 300, 400, 700], "SabaZam.P": [0, 100, 300, 400, 700],
    "Hijaz.P": [0, 100, 400, 500, 700],
    # Sikah-family lower TRICHORD: E-half-flat, F, G (0, 150, 350). The maqam
    # joins at its 3rd degree (350), and the upper jins — a pentachord starting
    # on G — decides which Sikah-family maqam results (Sikah, Huzam, Iraq, ...).
    "SikahTri": [0, 150, 350],
}
UPPER_AJNAS = {
    "Rast": [0, 200, 350, 500], "Nahawand": [0, 200, 300, 500],
    "Hijaz": [0, 100, 400, 500], "Kurd": [0, 100, 300, 500],
    "Ajam": [0, 200, 400, 500], "Bayati": [0, 150, 300, 500],
    "KurdTri": [0, 100, 300], "NahawandTri": [0, 200, 300], "HijazTri": [0, 100, 400],
    # Pentachord upper jins (span a fifth, G..D) used by the Sikah family, so the
    # full 7-note scale is reached. Suffixed .5 to keep them distinct from the
    # tetrachord forms above.
    "Rast.5": [0, 200, 350, 500, 700],    # -> Sikah
    "Hijaz.5": [0, 100, 400, 500, 700],   # -> Huzam
    "Bayati.5": [0, 150, 300, 500, 700],  # -> Iraq
    "Saba.5": [0, 150, 300, 400, 700],    # -> Bastanigar
}

# Arabic names for ajnas (for display/speech).
JINS_AR = {
    "Rast": u"راست", "Nahawand": u"نهاوند", "Hijaz": u"حجاز", "Kurd": u"كرد",
    "Ajam": u"عجم", "Bayati": u"بياتي", "Saba": u"صبا", "Nikriz": u"نكريز",
    "KurdTri": u"كرد", "NahawandTri": u"نهاوند", "HijazTri": u"حجاز", "SabaZam": u"صبا زمزم",
    "SikahTri": u"سيكاه", "Rast.5": u"راست", "Hijaz.5": u"حجاز",
    "Bayati.5": u"بياتي", "Saba.5": u"صبا",
}

# Choices a user may cycle through, by join.
LOWER_CHOICES_4 = ["Rast", "Bayati", "Hijaz", "Kurd", "Ajam", "Nahawand", "Saba", "Nikriz"]
LOWER_CHOICES_5 = ["Rast", "Nahawand", "Ajam", "Nikriz", "Hijaz", "Saba"]
UPPER_CHOICES_4 = ["Nahawand", "Hijaz", "Kurd", "Rast", "Ajam", "Bayati"]
UPPER_CHOICES_5 = ["Hijaz", "Ajam", "Rast", "KurdTri", "NahawandTri", "HijazTri"]
# Sikah family: swapping the upper pentachord (on the 3rd) changes the maqam
# between Sikah, Huzam, Iraq and Bastanigar.
UPPER_CHOICES_SIKAH = ["Rast.5", "Hijaz.5", "Bayati.5", "Saba.5"]

# Known murakkab names by "lower|upper|join" signature.
MURAKKAB_NAMES = {
    "Rast|Rast|700": "Rast", "Rast|Hijaz|700": "Suznak",
    "Rast|Ajam|700": "Dalanshin",
    # Nairuz (Nayruz) = Rast lower jins + Bayati upper jins (on the 5th).
    "Rast|Bayati|700": "Nayruz",
    "Bayati|Nahawand|500": "Bayati",
    # Bayati Shuri and Qarjighar (Karjighar) are the SAME maqam: a Bayati lower
    # jins with a Hijaz jins above. Both signatures resolve to the one name.
    "Bayati|Hijaz|500": "Bayati Shuri",
    # Husseini: a Bayati jins joined to a SECOND Bayati jins on the FIFTH (700),
    # not on the fourth. Joining at 500 produced [0,150,300,500,650,800,1000] —
    # a scale with a badly flat 650-cent "fifth" that is not Husseini at all. At
    # 700 it gives [0,150,300,500,700,850,1000], which is exactly the standalone
    # Bayati Husseini maqam, as it must be.
    "Bayati|Bayati|700": "Husseini",
    "Hijaz|Nahawand|500": "Hijaz", "Hijaz|Hijaz|700": "Hijazkar",
    "Kurd|Nahawand|500": "Kurd", "Kurd|Kurd|500": "Lami",
    "Nahawand|Hijaz|700": "Nahawand", "Nahawand|Nahawand|500": "Farahfaza",
    "Ajam|Ajam|700": "Ajam", "Ajam|Hijaz|700": "Shawq Afza",
    # Mahur is a RAST lower jins with an AJAM upper on the fifth — it keeps Rast's
    # half-flat 3rd (350) and takes Ajam's major 7th (1100). The two ajnas were
    # the wrong way round ("Ajam|Rast"), which built [0,200,400,...,1050]: a scale
    # with a natural 3rd and a half-flat 7th, i.e. not Mahur at all.
    "Rast|Ajam|700": "Mahur",
    "Nikriz|NahawandTri|700": "Nikriz",
    # Saba's upper jins (on the fifth) is KURD, giving 800 and 1000. It was listed
    # as Hijaz, which produces a 1100 leading note — Saba has a flat 7th, not a
    # major one. Saba Zamzam likewise; its lower jins key is "SabaZam.P" (the key
    # "SabaZam" did not exist at all, so that signature could never resolve).
    "Saba|Kurd|700": "Saba", "SabaZam.P|Kurd|700": "Saba Zamzam",
    # Sikah family: same Sikah trichord, different upper pentachord on the 3rd.
    "SikahTri|Rast.5|350": "Sikah", "SikahTri|Hijaz.5|350": "Huzam",
    "SikahTri|Bayati.5|350": "Iraq", "SikahTri|Saba.5|350": "Bastanigar",
}

PC_ORDER = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
# Flat spellings (maqam music is conventionally notated with flats, not sharps)
PC_ORDER_FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
# For naming quarter tones as "[upper note] half-flat". Index = chromatic upper
# semitone. Maqam quarter tones land a quarter below a natural (E half-flat,
# B half-flat) or a flat (A half-flat etc.); we name by the nearest upper letter.
PC_ORDER_NAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
FLAT_TO_SHARP = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}
DEGREE_WORDS = ["tonic", "2nd", "3rd", "4th", "5th", "6th", "7th", "octave"]

# Arabic solfège note names (do re mi ...). Used when NVDA runs in Arabic.
# C=دو, D=ري, E=مي, F=فا, G=صول, A=لا, B=سي. Flats say "بيمول".
PC_ORDER_AR_FLAT = [u"دو", u"ري بيمول", u"ري", u"مي بيمول", u"مي", u"فا",
                    u"صول بيمول", u"صول", u"لا بيمول", u"لا", u"سي بيمول", u"سي"]
PC_ORDER_AR_NAT = [u"دو", u"ري بيمول", u"ري", u"مي بيمول", u"مي", u"فا",
                   u"صول بيمول", u"صول", u"لا بيمول", u"لا", u"سي بيمول", u"سي"]


def _is_arabic():
    """True if NVDA's interface language is Arabic, so we speak note names
    in Arabic solfège."""
    try:
        import languageHandler
        lang = languageHandler.getLanguage() or ""
        return lang.lower().startswith("ar")
    except Exception:
        return False


def lower_key(name, join):
    """Pick the pentachord (.P) form when joining at the 5th, else the tetrachord."""
    if join >= 700:
        return name + ".P" if (name + ".P") in LOWER_AJNAS else name
    return name


def active_degrees(maqam, cur_lower=None, cur_upper=None, cur_join=None):
    """The live scale: assemble from chosen ajnas, or the raw degrees for
    half-tonic maqams that don't split into two ajnas."""
    if "lower" not in maqam or "upper" not in maqam:
        return list(maqam["deg"])
    join = cur_join if cur_join is not None else maqam["join"]
    lname = cur_lower or maqam["lower"]
    uname = cur_upper or maqam["upper"]
    L = LOWER_AJNAS.get(lower_key(lname, join)) or LOWER_AJNAS.get(lname)
    U = UPPER_AJNAS.get(uname)
    if not L or not U:
        return list(maqam["deg"])
    out = [c for c in L if c < join]
    out.append(join)
    out.extend(join + c for c in U if c > 0)
    out = sorted(set(c for c in out if c < 1200))
    return out


def active_name(maqam, cur_lower=None, cur_upper=None, cur_join=None):
    """Name the current combination if known, else 'Lower / Upper'."""
    if "lower" not in maqam or "upper" not in maqam:
        return maqam["n"]
    join = cur_join if cur_join is not None else maqam["join"]
    lname = cur_lower or maqam["lower"]
    uname = cur_upper or maqam["upper"]
    sig = "%s|%s|%d" % (lname, uname, join)
    if sig in MURAKKAB_NAMES:
        return MURAKKAB_NAMES[sig]
    return "%s / %s" % (lname, uname.replace("Tri", ""))


def freq_for(maqam, col, row_octave, transpose=0, accidental=0,
             cur_lower=None, cur_upper=None, cur_join=None):
    """Frequency for a key, given its column and row octave in the vertical
    layout. accidental is an extra cent offset (0, -100 flat, -50 half-flat)."""
    base = NOTE_FREQ.get(maqam["tonic"], 261.63) * _TUNING_FACTOR
    base *= 2 ** (transpose / 12.0)
    base *= 2 ** (maqam.get("tonicCents", 0) / 1200.0)  # quarter-tone tonic offset
    base /= 2.0  # drop an octave so the base row sits in a comfortable register
    degs = active_degrees(maqam, cur_lower, cur_upper, cur_join)
    n = len(degs)
    step = col % n
    col_oct = col // n
    octave = row_octave + col_oct
    cents = degs[step] + octave * 1200 + accidental
    return base * (2 ** (cents / 1200.0))


def note_name_for_cents(cents_absolute):
    """Nearest note name with half-flat/half-sharp suffix for quarter tones.
    Prefers flat spellings and expresses quarter tones as the upper natural
    note lowered (e.g. 1050 cents above C = 'B half-flat', not 'Bb half-sharp').
    Uses Arabic solfège when NVDA is in Arabic."""
    semis = cents_absolute / 100.0
    # Detect a quarter-tone (~50 cents between two semitones)
    base_floor = int(math.floor(semis + 1e-6))
    frac = semis - base_floor
    quarter = abs(frac - 0.5) < 0.12  # ~mid-way → quarter tone
    if quarter:
        # name it as the UPPER semitone, half-flat
        upper = base_floor + 1
        idx = ((upper % 12) + 12) % 12
        if _is_arabic():
            return PC_ORDER_AR_NAT[idx] + u" نصف بيمول"
        return PC_ORDER_NAT[idx] + " half-flat"
    nearest = int(round(semis))
    idx = ((nearest % 12) + 12) % 12
    if _is_arabic():
        return PC_ORDER_AR_FLAT[idx]
    return PC_ORDER_FLAT[idx]


def spoken_note(maqam, col, transpose=0, accidental=0,
                cur_lower=None, cur_upper=None, cur_join=None):
    """Degree word + note name, e.g. '4th, G' — for NVDA speech."""
    degs = active_degrees(maqam, cur_lower, cur_upper, cur_join)
    n = len(degs)
    step = col % n
    deg_word = DEGREE_WORDS[step] if step < len(DEGREE_WORDS) else "%dth" % (step + 1)
    tonic_name = FLAT_TO_SHARP.get(maqam["tonic"], maqam["tonic"])
    tonic_idx = PC_ORDER.index(tonic_name) if tonic_name in PC_ORDER else 0
    cents = tonic_idx * 100 + maqam.get("tonicCents", 0) + transpose * 100 + degs[step] + accidental
    return "%s, %s" % (deg_word, note_name_for_cents(cents))
