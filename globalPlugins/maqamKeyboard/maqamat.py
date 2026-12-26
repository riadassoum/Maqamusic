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
     "deg": [0, 150, 300, 400, 700, 800, 1000], "join": 300, "ajnas": ("Saba", "Hijaz")},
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
     "deg": [0, 100, 300, 600, 700, 800, 1100], "join": 700, "ajnas": ("Athar Kurd", "Hijaz")},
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
     "deg": [0, 200, 350, 500, 700, 900, 1100], "join": 700, "ajnas": ("Rast", "Ajam")},
    # Awj Ara (Evcara) is the double-Hijaz scale of Hijazkar set on the note Iraq
    # (B half-flat), descending from its octave, Awj. Source: TDV Islam
    # Ansiklopedisi, article "Evc-ara" (zirguleli hicaz transposed to Irak). It
    # was stored as a scale of neutral steps, which no source describes.
    {"n": "Awj Ara", "ar": u"أوج آرا", "tonic": "B", "tonicCents": -50, "q": True,
     "deg": [0, 100, 400, 500, 700, 800, 1100], "lower": "Hijaz", "upper": "Hijaz", "join": 700},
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
     "deg": [0, 100, 300, 400, 700, 800, 1000], "join": 300, "ajnas": ("Saba Zamzam", "Hijaz")},
    # Bayati Husseini (Husseini): a Bayati jins on D joined at the FIFTH to a
    # second Bayati jins on A (A, B-half-flat, C, D). It differs from plain Bayati
    # only at the 6th degree — B-half-flat (850) instead of B-flat (800) — giving
    # the upper region its own Bayati colour. Tonic D.
    # Regional: some (maqamworld) call Bayati with a raised 6th plain Bayati and
    # keep the name Husayni for its melodic path; the form here is the one Abu
    # Shumays ties to Turkish, Iraqi and older Syrian practice.
    {"n": "Bayati Husseini", "ar": u"بياتي حسيني", "tonic": "D", "q": True,
     "deg": [0, 150, 300, 500, 700, 850, 1000], "lower": "Bayati", "upper": "Bayati", "join": 700},
    # Nayruz (Nairuz): a Rast pentachord below, joined at the FIFTH to a Bayati
    # jins above (NOT Nahawand). So it is Rast up to the fifth, then Bayati on the
    # fifth: the 6th is B-half-flat (850) and the 7th C natural (1000), where plain
    # Rast has 900 and 1050. Tonic C, like Rast.
    {"n": "Nayruz", "ar": u"نيروز", "tonic": "C", "q": True,
     "deg": [0, 200, 350, 500, 700, 850, 1000], "lower": "Rast", "upper": "Bayati", "join": 700},
    # --- Regional / classical additions (3.9.2) ---
    # Yakah: the older, low-G form of Nayruz: Rast on G, then Bayati on the fifth
    # (D). Its notes are the seven classical positions Yakah, Ushayran, Iraq,
    # Rast, Dukah, Sikah, Jaharkah. Source: maqamworld.com, "Maqam Nairuz".
    {"n": "Yakah", "ar": u"يكاه", "tonic": "G", "q": True,
     "deg": [0, 200, 350, 500, 700, 850, 1000], "lower": "Rast", "upper": "Bayati", "join": 700},
    # Awj Iraq: Sikah on B half-flat (the note Iraq) with Hijaz on the 3rd degree,
    # opening from the octave, Awj. Same scale as Rahat al-Arwah; what separates
    # them is the melodic path. Source: maqamworld.com, "Maqam Awj 'Iraq".
    {"n": "Awj Iraq", "ar": u"أوج عراق", "tonic": "B", "tonicCents": -50, "q": True,
     "deg": [0, 150, 350, 450, 750, 850, 1050],
     "lower": "SikahTri", "upper": "Hijaz.5", "join": 350},
    # Shadd Araban: Hijazkar (Hijaz on the tonic and on the fifth) on low G.
    {"n": "Shadd Araban", "ar": u"شد عربان", "tonic": "G", "q": False,
     "deg": [0, 100, 400, 500, 700, 800, 1100], "lower": "Hijaz", "upper": "Hijaz", "join": 700},
    # Suzidil: Hijazkar on low A.
    {"n": "Suzidil", "ar": u"سوزديل", "tonic": "A", "q": False,
     "deg": [0, 100, 400, 500, 700, 800, 1100], "lower": "Hijaz", "upper": "Hijaz", "join": 700},
    # Hijazkar Kurd: the notes of Kurd on C. The Hijazkar colour lives only around
    # the octave tonic, where melodies start before coming down through Kurd, so
    # the 7th inside the scale is flat. Source: maqamworld.com, "Hijazkar Kurd".
    {"n": "Hijazkar Kurd", "ar": u"حجازكار كرد", "tonic": "C", "q": False,
     "deg": [0, 100, 300, 500, 700, 800, 1000], "lower": "Kurd", "upper": "Nahawand", "join": 500},
    # Bastanigar: Sikah with Saba on the 3rd degree (G, A half-flat, B flat, C
    # flat). Source: maqamworld.com, "Maqam Bastanikar". Older books place it on
    # B half-flat; it stays on E half-flat here, beside Sikah and Huzam.
    {"n": "Bastanigar", "ar": u"بستنكار", "tonic": "E", "tonicCents": -50, "q": True,
     "deg": [0, 150, 350, 500, 650, 750, 1050],
     "lower": "SikahTri", "upper": "Saba.5", "join": 350},
    # Rahat al-Arwah: Huzam (Sikah, then Hijaz on the 3rd degree) set on B
    # half-flat. Source: maqamworld.com, "Maqam Huzam / Rahat al-Arwah".
    {"n": "Rahat al-Arwah", "ar": u"راحة الأرواح", "tonic": "B", "tonicCents": -50, "q": True,
     "deg": [0, 150, 350, 450, 750, 850, 1050],
     "lower": "SikahTri", "upper": "Hijaz.5", "join": 350},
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
    "Suznak": ("Rast", "Rast made yearning by an upper Hijaz colour"),
    "Nikriz": ("Nikriz", "mysterious and tense, with an augmented step"),
    "Athar Kurd": ("Nikriz", "dramatic and exotic, with a raised fourth"),
    "Hijazkar": ("Hijaz", "symmetrical and grand, Hijaz on both halves"),
    "Bayati Shuri": ("Bayati", "Bayati turning to Hijaz above; complex and expressive"),
    "Farahfaza": ("Nahawand", "soft minor colour, a relative of Nahawand"),
    "Mahur": ("Rast", "Rast with a natural 7th; bright, often virtuosic and lively"),
    "Awj Ara": ("Hijaz", "the Hijazkar scale set on B half-flat; refined and descending"),
    "Shawq Afza": ("Ajam", "major lower half with a Hijaz upper; 'increasing longing'"),
    "Lami": ("Kurd", "a gentle Kurd-family maqam"),
    "Saba Zamzam": ("Saba", "a brighter cousin of Saba, less severe"),
    "Bayati Husseini": ("Bayati", "Bayati doubled at the fifth; the classic Husseini colour, noble and serene"),
    "Nayruz": ("Rast", "Rast below, Bayati above the fifth; a gentle, pastoral shading of Rast"),
    "Yakah": ("Rast", "the old low-G form of Nayruz, Rast below and Bayati above; grave, grounded and resonant"),
    "Awj Iraq": ("Sikah", "Sikah on B half-flat with Hijaz above, opening from the octave; plaintive and searching"),
    "Shadd Araban": ("Hijaz", "a double-Hijaz colour from the low Yakah G; ceremonial and stern"),
    "Suzidil": ("Hijaz", "the Hijazkar symmetry (Hijaz on tonic and fifth) voiced from A; ornate and tense"),
    "Hijazkar Kurd": ("Kurd", "Kurd coming down from a Hijazkar colour around the octave; dark and dramatic"),
    "Bastanigar": ("Sikah", "a Sikah base with an upper Saba colour; melancholic and inward"),
    "Rahat al-Arwah": ("Sikah", "Huzam set on B half-flat; the 'comfort of souls', tender and consoling"),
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
    # Pentachord with a flat 2nd and a raised 4th; fixed to its own maqam.
    "Athar Kurd": [0, 100, 300, 600, 700],
    "Saba Zamzam": [0, 100, 300, 400],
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
    "KurdTri": u"كرد", "NahawandTri": u"نهاوند", "HijazTri": u"حجاز", "SabaZam": u"صبا زمزم", "Saba Zamzam": u"صبا زمزم",
    "Athar Kurd": u"أثر كرد",
    "SikahTri": u"سيكاه", "Rast.5": u"راست", "Hijaz.5": u"حجاز",
    "Bayati.5": u"بياتي", "Saba.5": u"صبا",
}

# Choices a user may cycle through, by join.
# Nikriz is missing from the join at the 4th on purpose: its raised 4th cannot
# exist there, so the choice only sounded as Nahawand under the wrong name.
LOWER_CHOICES_4 = ["Rast", "Bayati", "Hijaz", "Kurd", "Ajam", "Nahawand", "Saba"]
LOWER_CHOICES_5 = ["Rast", "Nahawand", "Ajam", "Nikriz", "Hijaz", "Saba", "Bayati", "Kurd"]
UPPER_CHOICES_4 = ["Nahawand", "Hijaz", "Kurd", "Rast", "Ajam", "Bayati"]
UPPER_CHOICES_5 = ["Hijaz", "Ajam", "Rast", "KurdTri", "NahawandTri", "HijazTri", "Bayati"]
# Sikah family: swapping the upper pentachord (on the 3rd) changes the maqam
# between Sikah, Huzam, Iraq and Bastanigar.
UPPER_CHOICES_SIKAH = ["Rast.5", "Hijaz.5", "Bayati.5", "Saba.5"]

# Known murakkab names by "lower|upper|join" signature.
MURAKKAB_NAMES = {
    "Rast|Rast|700": "Rast", "Rast|Hijaz|700": "Suznak",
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
DEGREE_WORDS_AR = [u"القرار", u"الثانية", u"الثالثة", u"الرابعة", u"الخامسة", u"السادسة",
                   u"السابعة", u"الجواب"]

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
    # The maqam's own ajnas: its own name, not that of a relative which shares them
    # (Suzidil and Shadd Araban are Hijazkar on other notes, Yakah is Nayruz).
    if sig == "%s|%s|%d" % (maqam["lower"], maqam["upper"], maqam["join"]):
        return maqam["n"]
    if sig in MURAKKAB_NAMES:
        return MURAKKAB_NAMES[sig]
    return "%s / %s" % (lname, uname.replace("Tri", ""))


# ---------------------------------------------------------------------------
# Intonation. Quarter tones are written on a 24-step grid but not played on it:
# above all the third of Rast (the note Sikah) sits at a different height in
# Cairo, Aleppo and Istanbul. Each entry gives the ajnas in cents from their own
# root; a jins that is absent has no sourced value and stays on the grid.
#
#   egyptian  Abu Shumays, Maqam Tuning Presets guide (tuning.ableton.com),
#             presets Rast 1 and Rast 5; intervals taken from its table of notes.
#   syrian    the same guide, preset Rast 3 (mid 20th century Syria).
#   cairo1932 medians of the Egyptian recordings of the 1932 Cairo Congress as
#             measured by Bozkurt (2025), arXiv:2506.14503: 13 Rast, 20 Bayati,
#             9 Saba, 4 Hijaz.
#   turkish   the Arel-Ezgi-Uzdilek theory, 53 commas to the octave. It is a
#             notation standard: players lower Ushshak's and Saba's 2nd further.
# ---------------------------------------------------------------------------
def _commas(*steps):
    return [round(s * 1200.0 / 53.0, 2) for s in steps]


_NILE = {"Nahawand": [0, 204, 291, 498, 702], "Nikriz": [0, 204, 291, 590, 702],
         "Ajam": [0, 204, 382, 498, 702], "Hijaz": [0, 123, 390, 498],
         "Kurd": [0, 87, 294, 498]}

INTONATIONS = {
    "24tet": {"name": "Equal quarter tones", "ar": u"أرباع متساوية",
              "ajnas": {}, "upper_rast": None},
    "egyptian": {"name": "Egyptian, later 20th century", "ar": u"مصري",
                 "ajnas": dict(_NILE, Rast=[0, 204, 342, 498, 702],
                               Bayati=[0, 138, 294, 498], Sikah=[0, 156, 360]),
                 "upper_rast": [0, 204, 354, 498]},
    "syrian": {"name": "Levantine (Syrian)", "ar": u"شامي (سوري)",
               "ajnas": dict(_NILE, Rast=[0, 204, 356, 498, 702],
                             Bayati=[0, 152, 294, 498], Sikah=[0, 142, 346]),
               "upper_rast": [0, 204, 359, 498]},
    "cairo1932": {"name": "Cairo Congress 1932, measured", "ar": u"مؤتمر القاهرة 1932",
                  "ajnas": {"Rast": [0, 212, 351, 501, 702],
                            "Bayati": [0, 151, 302, 497],
                            "Saba": [0, 147, 300, 406],
                            "Hijaz": [0, 111, 392, 500],
                            "Sikah": [0, 150, 351]},
                  "upper_rast": [0, 204, 347, 498]},
    "turkish": {"name": "Turkish, 53 commas", "ar": u"تركي، 53 كوما",
                "ajnas": {"Rast": _commas(0, 9, 17, 22, 31),
                          "Nahawand": _commas(0, 9, 13, 22, 31),
                          "Ajam": _commas(0, 9, 18, 22, 31),
                          "Nikriz": _commas(0, 9, 14, 26, 31),
                          "Kurd": _commas(0, 4, 13, 22),
                          "Hijaz": _commas(0, 5, 17, 22),
                          "Bayati": _commas(0, 8, 13, 22),
                          "Saba": _commas(0, 8, 13, 18),
                          "Sikah": _commas(0, 5, 14)},
                "upper_rast": None},
}
INTONATION_ORDER = ["24tet", "egyptian", "syrian", "cairo1932", "turkish"]


def jins_base(name):
    """The plain jins behind a stored key: "Rast.5" and "Rast.P" are Rast,
    "NahawandTri" is Nahawand."""
    name = name.split(".")[0]
    return name[:-3] if name.endswith("Tri") else name


def _tuned_jins(name, intonation, upper=False):
    spec = INTONATIONS.get(intonation) or INTONATIONS["24tet"]
    base = jins_base(name)
    if upper and base == "Rast" and spec["upper_rast"]:
        return spec["upper_rast"]
    return spec["ajnas"].get(base)


def tuned_degrees(maqam, intonation=None, cur_lower=None, cur_upper=None, cur_join=None):
    """The live scale in one of the INTONATIONS: always the same number of
    degrees, in the same order, as active_degrees()."""
    nominal = active_degrees(maqam, cur_lower, cur_upper, cur_join)
    if not intonation or intonation == "24tet" or intonation not in INTONATIONS:
        return nominal
    if "lower" in maqam and "upper" in maqam:
        lname, uname = cur_lower or maqam["lower"], cur_upper or maqam["upper"]
        join = cur_join if cur_join is not None else maqam["join"]
    elif "ajnas" in maqam:
        (lname, uname), join = maqam["ajnas"], maqam["join"]
    else:
        return nominal
    move = {}
    low = _tuned_jins(lname, intonation)
    grid = LOWER_AJNAS.get(lname + ".P") or LOWER_AJNAS.get(lname)
    if grid:
        # with no sourced value the lower jins keeps its grid notes, so that an
        # overlapping upper jins cannot move them (Saba's flat 4th)
        move.update(zip(grid, low or grid))
    root = move.get(join)
    if root is None:
        # The lower jins says nothing about the note the upper one stands on: a
        # pure fourth or fifth, as every source here has it.
        pure = {500: 498.0, 700: 702.0}.get(join, float(join))
        root = _commas(22 if join == 500 else 31)[0] if (
            intonation == "turkish" and join in (500, 700)) else pure
        move[join] = root
    up = _tuned_jins(uname, intonation, upper=True)
    grid = UPPER_AJNAS.get(uname)
    if up and grid:
        for g, t in zip(grid, up):
            move.setdefault(join + g, root + t)
        for g in grid[len(up):]:
            move.setdefault(join + g, root + (702.0 if g == 700 else g))
    out = [float(move.get(d, d)) for d in nominal]
    # A table must never swap two degrees; if one did, the grid is the safe answer.
    if any(b <= a for a, b in zip(out, out[1:])) or out[-1] >= 1200:
        return nominal
    return out


def tonic_offset(maqam, intonation=None):
    """Cents to add to the maqam's named tonic. Half-flat tonics (E, B) follow the
    height of Rast's 3rd and 7th in the chosen intonation."""
    off = maqam.get("tonicCents", 0)
    if off != -50 or not intonation or intonation not in INTONATIONS:
        return off
    rast = _tuned_jins("Rast", intonation)
    if rast and maqam["tonic"] == "E":
        return rast[2] - 400
    if rast and maqam["tonic"] == "B":
        upper = _tuned_jins("Rast", intonation, upper=True)
        return rast[4] + upper[2] - 1100
    return off


def intonation_name(key):
    """The spoken name of an intonation, in Arabic when NVDA is."""
    spec = INTONATIONS.get(key) or INTONATIONS["24tet"]
    return spec["ar" if _is_arabic() else "name"]


def rast_third(intonation=None):
    """Height of Rast's third in cents: the degree the schools differ on most."""
    return float((_tuned_jins("Rast", intonation) or LOWER_AJNAS["Rast"])[2])


def jins_in_intonation(name, steps, intonation=None):
    """The steps of a jins from the ear-training list as an intonation has them.
    Jins Sikah is spelt there in its own way, not from the note Sikah, so it
    always stays as it is written."""
    upper = name.startswith("Upper ")
    name = name[6:] if upper else name
    found = None if name == "Sikah" else _tuned_jins(name, intonation, upper)
    return list(found[:len(steps)]) if found and len(found) >= len(steps) else list(steps)


def in_intonation(maqam, intonation=None):
    """The maqam with its degrees as they sound in an intonation, for code that
    only reads maqam["deg"]. On the plain grid it is the very same dict."""
    if not intonation or intonation == "24tet" or intonation not in INTONATIONS:
        return maqam
    return dict(maqam, deg=tuned_degrees(maqam, intonation))


def _half_flat(maqam, nominal, tuned, intonation):
    """Where a degree lands when it is played half-flat. In an intonation other
    than the grid it must meet the half-flat that the maqamat themselves use: E
    half-flat reached from E is the third of Rast, not 50 cents under whatever
    E happens to be."""
    if not intonation or intonation == "24tet" or intonation not in INTONATIONS \
            or nominal % 100:
        return tuned - 50     # the grid, or a degree that is half-flat already
    tonic = PC_ORDER.index(FLAT_TO_SHARP.get(maqam["tonic"], maqam["tonic"])) * 100
    if (tonic + nominal) % 1200 == 1100 and not maqam.get("tonicCents"):
        return nominal + tonic_offset({"tonic": "B", "tonicCents": -50}, intonation)
    return nominal + rast_third(intonation) - 400


def freq_for(maqam, col, row_octave, transpose=0, accidental=0,
             cur_lower=None, cur_upper=None, cur_join=None, intonation=None):
    """Frequency for a key, given its column and row octave in the vertical
    layout. accidental is an extra cent offset (0, -100 flat, -50 half-flat).
    intonation is a key of INTONATIONS; None is the plain quarter-tone grid."""
    base = NOTE_FREQ.get(maqam["tonic"], 261.63) * _TUNING_FACTOR
    base *= 2 ** (transpose / 12.0)
    base *= 2 ** (tonic_offset(maqam, intonation) / 1200.0)  # quarter-tone tonic offset
    base /= 2.0  # drop an octave so the base row sits in a comfortable register
    degs = tuned_degrees(maqam, intonation, cur_lower, cur_upper, cur_join)
    n = len(degs)
    step = col % n
    col_oct = col // n
    octave = row_octave + col_oct
    cents = degs[step] + octave * 1200 + accidental
    if accidental == -50 and intonation:
        nominal = active_degrees(maqam, cur_lower, cur_upper, cur_join)[step]
        cents = _half_flat(maqam, nominal, degs[step], intonation) + octave * 1200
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
    words = DEGREE_WORDS_AR if _is_arabic() else DEGREE_WORDS
    deg_word = words[step] if step < len(words) else "%dth" % (step + 1)
    tonic_name = FLAT_TO_SHARP.get(maqam["tonic"], maqam["tonic"])
    tonic_idx = PC_ORDER.index(tonic_name) if tonic_name in PC_ORDER else 0
    cents = tonic_idx * 100 + maqam.get("tonicCents", 0) + transpose * 100 + degs[step] + accidental
    return "%s, %s" % (deg_word, note_name_for_cents(cents))
