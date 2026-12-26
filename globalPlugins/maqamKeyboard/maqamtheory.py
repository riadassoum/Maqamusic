# -*- coding: UTF-8 -*-
# Maqam music theory engine for Maqamusic.
#
# This module turns the raw maqam/ajnas data into musical knowledge a player can
# query: interval names, scale-degree names, the identity of the jins on any
# degree, characteristic melodic motion (sayr), likely modulation targets, and
# spoken descriptions of all of it. It is pure data + math (no audio, no NVDA),
# so it can be unit-tested in isolation and reused by the analyser, the editor,
# and the spoken-help commands.
#
# Everything is expressed in cents from the tonic so quarter tones are exact.

import math

try:
    import maqamat as _maq
except Exception:  # pragma: no cover - allow standalone import in tests
    _maq = None


# ---------------------------------------------------------------------------
# Interval naming (Arabic music recognises the three-quarter-tone "neutral"
# steps that Western theory has no name for, so we name them explicitly).
# ---------------------------------------------------------------------------

# (cents, English name, Arabic name). Tolerant matching picks the nearest.
_INTERVALS = [
    (0,    "unison",                  u"أولى تامّة"),
    (50,   "quarter tone",            u"ربع نغمة"),
    (100,  "semitone",                u"نصف نغمة"),
    (150,  "three-quarter tone",      u"ثلاثة أرباع نغمة"),
    (200,  "whole tone",              u"نغمة كاملة"),
    (250,  "five-quarter tone",       u"خمسة أرباع نغمة"),
    (300,  "minor third",             u"ثالثة صغرى"),
    (350,  "neutral third",           u"ثالثة محايدة"),
    (400,  "major third",             u"ثالثة كبرى"),
    (450,  "neutral fourth",          u"رابعة محايدة"),
    (500,  "perfect fourth",          u"رابعة تامة"),
    (550,  "half-sharp fourth",       u"رابعة زائدة ربع نغمة"),
    (600,  "tritone",                 u"رابعة زائدة"),
    (650,  "half-flat fifth",         u"خامسة ناقصة ربع نغمة"),
    (700,  "perfect fifth",           u"خامسة تامة"),
    (750,  "neutral sixth (low)",     u"سادسة محايدة منخفضة"),
    (800,  "minor sixth",             u"سادسة صغرى"),
    (850,  "neutral sixth",           u"سادسة محايدة"),
    (900,  "major sixth",             u"سادسة كبرى"),
    (950,  "neutral seventh (low)",   u"سابعة محايدة منخفضة"),
    (1000, "minor seventh",           u"سابعة صغرى"),
    (1050, "neutral seventh",         u"سابعة محايدة"),
    (1100, "major seventh",           u"سابعة كبرى"),
    (1150, "near octave",             u"قريب الجواب"),
    (1200, "octave",                  u"الجواب"),
]


def interval_name(cents, arabic=False):
    """Name an interval given in cents, tolerant to a few cents of drift. Folds
    intervals larger than an octave down for naming but notes the octave."""
    try:
        c = float(cents)
    except Exception:
        return "?"
    sign = "-" if c < 0 else ""
    c = abs(c)
    # exact octave multiples: name them directly
    if c >= 1200 and abs(c - round(c / 1200.0) * 1200) < 25:
        octs = int(round(c / 1200.0))
        if arabic:
            return sign + (u"الجواب" if octs == 1 else u"%d أجوبة" % octs)
        return sign + ("octave" if octs == 1 else "%d octaves" % octs)
    octaves = int(c // 1200)
    rem = c - octaves * 1200
    # nearest named interval
    best = min(_INTERVALS, key=lambda it: abs(it[0] - rem))
    name = best[2] if arabic else best[1]
    if octaves and not (octaves == 1 and abs(rem) < 25):
        if arabic:
            name = u"%s + %d جواب" % (name, octaves)
        else:
            name = "%s + %d octave%s" % (name, octaves, "s" if octaves > 1 else "")
    return sign + name


def cents_between(midi_a, cents_a, midi_b, cents_b):
    """Signed cents from note A to note B, each given as (midi, cents)."""
    a = midi_a * 100.0 + cents_a
    b = midi_b * 100.0 + cents_b
    return b - a


# ---------------------------------------------------------------------------
# Scale-degree names. Arabic theory names the degrees of the scale after the
# notes of the fundamental Rast scale on C (the "natural" positions), which
# doubles as solfège for maqam musicians.
# ---------------------------------------------------------------------------

# Degree index (0..7) -> (English ordinal, transliterated Arabic degree name).
_DEGREE_NAMES = [
    ("tonic (1st)",   u"القرار"),
    ("2nd",           u"الدرجة الثانية"),
    ("3rd",           u"الدرجة الثالثة"),
    ("4th",           u"الدرجة الرابعة"),
    ("5th (dominant)",u"الغمّاز"),
    ("6th",           u"الدرجة السادسة"),
    ("7th (leading)", u"الدرجة السابعة"),
    ("octave",        u"الجواب"),
]

# The classical Arabic note-position names (asas al-nagham), low to high across
# roughly two octaves from yegah. These are what oud and qanun players call the
# positions; we map a maqam's absolute pitch onto the nearest one for speech.
_POSITION_NAMES = [
    (-500,         "Yegah",        u"يكاه"),        # low G, a 4th below Rast
    (-300,         "Ushayran",     u"عشيران"),
    (-150,         "Iraq",         u"عراق"),
    (0,            "Rast",         u"راست"),
    (200,          "Dukah",        u"دوكاه"),
    (350,          "Sikah",        u"سيكاه"),
    (500,          "Chahargah",    u"جهاركاه"),
    (700,          "Nawa",         u"نوا"),
    (900,          "Hussayni",     u"حسيني"),
    (1050,         "Awj",          u"أوج"),
    (1200,         "Kardan",       u"كردان"),
    (1400,         "Muhayyar",     u"محير"),
]


def degree_name(index, arabic=False):
    """Name a scale degree by index (0=tonic)."""
    if 0 <= index < len(_DEGREE_NAMES):
        return _DEGREE_NAMES[index][1 if arabic else 0]
    return ("degree %d" % (index + 1))


def position_name(cents_from_rast, arabic=False):
    """The classical Arabic position name (Yegah, Rast, Nawa, ...) nearest a
    pitch expressed in cents relative to Rast (C)."""
    best = min(_POSITION_NAMES, key=lambda p: abs(p[0] - cents_from_rast))
    return best[2] if arabic else best[1]


# ---------------------------------------------------------------------------
# Jins (tetrachord/pentachord) identity. We carry a compact library of the most
# common ajnas as cent-interval signatures so the analyser can say "the lower
# tetrachord is Hijaz" by matching the first few intervals of a scale.
# ---------------------------------------------------------------------------

# name -> (English, Arabic, [cent steps from the jins root], span)
# Cent-signatures validated against maqamworld.com, Abu Shumays "Inside Arabic
# Music", and the 24-EDO transcriptions on microtonaltheory.com. The span is the
# distance to the ghammaz (the expected modulation point / secondary tonic),
# which for Rast/Nahawand/Ajam pentachords is the 5th (700) not the 4th.
_JINS_LIB = {
    "Rast":      ("Rast",      u"راست",    [0, 200, 350, 500, 700], 700),
    "Nahawand":  ("Nahawand",  u"نهاوند",  [0, 200, 300, 500, 700], 700),
    "Ajam":      ("Ajam",      u"عجم",     [0, 200, 400, 500, 700], 700),
    "Nikriz":    ("Nikriz",    u"نكريز",   [0, 200, 300, 600, 700], 700),
    "Kurd":      ("Kurd",      u"كرد",     [0, 100, 300, 500], 500),
    "Hijaz":     ("Hijaz",     u"حجاز",    [0, 100, 400, 500], 500),
    "Bayati":    ("Bayati",    u"بياتي",   [0, 150, 300, 500], 500),
    "Saba":      ("Saba",      u"صبا",     [0, 150, 300, 400], 400),
    # Jins Sikah, as the user's theory has it. NOTE: unlike the other entries,
    # this one is NOT measured from the Sikah note itself but spans up to it —
    # hence span=350. Do not "correct" it to [0,150,350] without also revisiting
    # identify_jins()/scale_to_steps(), which measure from the root.
    "Sikah":     ("Sikah",     u"سيكاه",   [0, 200, 400], 350),
    "Jiharkah":  ("Jiharkah",  u"جهاركاه", [0, 200, 400, 500, 700], 700),
    "Athar Kurd":("Athar Kurd",u"أثر كرد", [0, 100, 300, 600, 700], 700),
    "Saba Zamzam":("Saba Zamzam", u"صبا زمزم", [0, 100, 300, 400], 400),
    "Mustaar":   ("Musta'ar",  u"مستعار",  [0, 250, 350], 350),
    "Lami":      ("Lami",      u"لامي",    [0, 100, 300, 500], 500),
    # The upper ajnas of Rast and Ajam are jins Rast and jins Ajam themselves,
    # rooted on the fifth. The old values ([0,150,350,500] and [0,200,300,500])
    # did not reproduce the canonical Rast and Ajam scales (they gave a 6th of
    # 850 instead of 900, and a 7th of 1000 instead of 1100).
    "Upper Rast":("Upper Rast", u"راست علوي", [0, 200, 350, 500], 500),
    "Upper Ajam":("Upper Ajam", u"عجم علوي", [0, 200, 400, 500], 500),
}

# The eight most common ajnas, in the order of the classic mnemonic
# صنع بسحرك (ṣuniʿa bi-siḥirka, "made with your magic"): Saba, Nahawand, Ajam,
# Bayati, Sikah, Hijaz, Rast, Kurd — one Arabic letter per jins.
CORE_AJNAS = ["Saba", "Nahawand", "Ajam", "Bayati", "Sikah", "Hijaz", "Rast", "Kurd"]


def identify_jins(interval_steps, arabic=False, tolerance=40.0):
    """Given the cent positions of the first notes of a tetrachord (relative to
    its root, e.g. [0, 150, 300, 500]), return the best-matching jins name and a
    match score 0..1, or (None, 0)."""
    best = None
    best_m = 0
    for key, (en, ar, steps, span) in _JINS_LIB.items():
        m = min(len(steps), len(interval_steps))
        if m < 3:
            continue
        err = 0.0
        for i in range(m):
            err += abs(steps[i] - interval_steps[i])
        avg = err / m
        score = max(0.0, 1.0 - avg / 200.0)
        # on a tie the jins that explains more notes wins
        if best is None or score > best[1] or (score == best[1] and m > best_m):
            best = ((ar if arabic else en), score, key)
            best_m = m
    if best is None or best[1] < (1.0 - tolerance / 200.0) * 0.5:
        return (None, 0.0, None)
    return best


def scale_to_steps(degrees_cents):
    """Convert a maqam's absolute degree list to the lower-tetrachord interval
    signature (first four degrees), for jins identification."""
    if not degrees_cents:
        return []
    base = degrees_cents[0]
    return [d - base for d in degrees_cents[:5]]


def maqam_ajnas(maqam):
    """Return (lower_jins, upper_jins, join_cents) for a maqam dict, identified
    from its degrees when not explicitly given. Each jins is (name, score, key)."""
    # Prefer what the maqam says about itself: guessing from the first notes
    # called Sikah's root jins Rast and Athar Kurd's Kurd.
    named = maqam.get("ajnas")
    if named is None and "lower" in maqam and "upper" in maqam:
        named = (maqam["lower"], maqam["upper"])
    if named and _maq is not None:
        keys = [_maq.jins_base(n) for n in named]
        if all(k in _JINS_LIB for k in keys):
            low, up = [(_JINS_LIB[k][0], 1.0, k) for k in keys]
            return (low, up, maqam.get("join", 500))
    degs = maqam.get("deg", [])
    join = maqam.get("join", 500)
    # lower jins: from the tonic
    lower_steps = [d for d in degs if d <= join + 10][:5]
    low = identify_jins(scale_to_steps([0] + [s for s in lower_steps[1:]]) or lower_steps)
    # upper jins: from the join degree upward, re-rooted
    upper_degs = [d for d in degs if d >= join - 10]
    if upper_degs:
        root = upper_degs[0]
        upper_steps = [d - root for d in upper_degs][:5]
        up = identify_jins(upper_steps)
    else:
        up = (None, 0.0, None)
    return (low, up, join)


# ---------------------------------------------------------------------------
# Sayr — the characteristic melodic path of a maqam. We don't try to encode the
# full traditional sayr of every maqam (that is an art), but we generate a
# musically sensible ascending/descending contour that emphasises the tonic,
# the join degree (ghammaz), and the octave — the skeleton most sayr share.
# ---------------------------------------------------------------------------

def generate_sayr(maqam, register_octaves=1):
    """Return a list of degree indices describing a characteristic phrase:
    rise from the tonic through the lower jins to the ghammaz, touch the upper
    jins, reach the octave, then settle back. This gives the player a
    musically-shaped demonstration rather than a plain scale run.

    Where a maqam has a documented non-ascending sayr (Saba, the Hijazkar
    family and Sikah descend or start high), the contour follows that."""
    degs = maqam.get("deg", [])
    n = len(degs)
    if n < 5:
        # short scales (e.g. Sikah): a gentle arch
        return list(range(n)) + list(range(n - 2, -1, -1))
    name = maqam.get("n", "")
    family = _MAQAM_FAMILY.get(name)
    # documented descending / high-start sayr
    descending = name in ("Saba", "Saba Zamzam", "Sikah", "Huzam", "Iraq",
                          "Bastanigar") or family == "Sikah" or name in (
                              "Hijazkar", "Hijazkar Kurd", "Shadd Araban",
                              "Suzidil", "Awj Ara")
    join = maqam.get("join", 500)
    ghammaz = 4
    for i, d in enumerate(degs):
        if abs(d - join) < 30:
            ghammaz = i
            break
    if descending:
        # start around the upper jins / octave and unwind down to the tonic,
        # the way Sikah-family and Saba melodies characteristically open
        path = [n, n - 1, ghammaz + 1 if ghammaz + 1 <= n else ghammaz, ghammaz]
        path += list(range(ghammaz, 0, -1))
        path += [1, 2, 1, 0]               # circle the tonic region
        path += [2, 1, 0]                  # settle home
        return path
    # the common ascending sayr
    path = []
    path += [0, 1, 2, 1, 0]                # establish the tonic region
    path += list(range(1, ghammaz + 1))    # rise to the ghammaz
    path += [ghammaz + 1 if ghammaz + 1 < n else ghammaz, ghammaz]  # circle it
    path += list(range(ghammaz + 1, n))    # ascend to the octave
    path += [n]                            # the octave
    path += list(range(n - 1, 1, -1))      # descend home
    path += [2, 1, 0]
    return path


def degree_to_cents(maqam, degree_index):
    """Cents above the tonic for a degree index, extending above the octave by
    wrapping (index n = octave, n+1 = octave+2nd, ...)."""
    degs = maqam.get("deg", [])
    n = len(degs)
    if n == 0:
        return degree_index * 100.0
    if degree_index < 0:
        # below the tonic: mirror downward by octave
        octs = (-degree_index + n - 1) // n
        idx = degree_index + octs * n
        return degs[idx % n] - 1200 * octs if 0 <= idx < n else -1200 * octs
    if degree_index < n:
        return degs[degree_index]
    if degree_index == n:
        return 1200.0
    # above the octave
    octs = degree_index // n
    idx = degree_index % n
    return degs[idx] + 1200.0 * octs


# ---------------------------------------------------------------------------
# Modulation suggestions. Maqamat that share a jins (especially on the ghammaz)
# are the natural modulation targets; this returns ranked suggestions with the
# shared pivot named, for a "where can I go from here" helper.
# ---------------------------------------------------------------------------

def modulation_targets(maqam_name, limit=6, arabic=False):
    """Return a ranked list of {maqam, reason, shared} modulation suggestions
    from a maqam, based on shared ajnas and shared scale tones."""
    if _maq is None:
        return []
    src = None
    for m in _maq.MAQAMS:
        if m["n"] == maqam_name:
            src = m
            break
    if src is None:
        return []
    src_degs = set(_round_set(src.get("deg", [])))
    src_low, src_up, _join = maqam_ajnas(src)
    out = []
    src_family = maqam_family(maqam_name)
    for m in _maq.MAQAMS:
        if m["n"] == maqam_name:
            continue
        degs = set(_round_set(m.get("deg", [])))
        shared = len(src_degs & degs)
        low, up, _ = maqam_ajnas(m)
        reason = None
        weight = shared
        # a shared lower jins is a strong, smooth modulation
        if src_low[2] and low[2] and src_low[2] == low[2]:
            reason = (u"يشتركان في الجنس السفلي %s" % _said(src_low) if arabic
                      else "shares the lower %s jins" % src_low[0])
            weight += 4
        elif src_up[2] and up[2] and src_up[2] == up[2]:
            reason = (u"يشتركان في الجنس العلوي %s" % _said(src_up) if arabic
                      else "shares the upper %s jins" % src_up[0])
            weight += 3
        elif src_low[2] and up[2] and src_low[2] == up[2]:
            reason = (u"جنسك السفلي %s يصبح جنسه العلوي" % _said(src_low) if arabic
                      else "your lower %s becomes its upper jins" % src_low[0])
            weight += 2
        else:
            reason = (u"عدد النغمات المشتركة %d" % shared if arabic
                      else "shares %d scale tones" % shared)
        # same family (same lower jins) is the most natural neighbourhood
        tgt_family = maqam_family(m["n"])
        if src_family and tgt_family and src_family == tgt_family:
            reason = (u"من عائلة %s نفسها" % maqam_said(src_family) if arabic
                      else "in the same %s family" % src_family)
            weight += 5
        out.append({"maqam": m["n"], "reason": reason, "shared": shared, "weight": weight})
    out.sort(key=lambda r: r["weight"], reverse=True)
    return out[:limit]


def _round_set(degs):
    return [int(round(d / 50.0) * 50) for d in degs]


# ---------------------------------------------------------------------------
# Spoken descriptions. These assemble human-readable (English) sentences the
# host speaks through NVDA. Arabic variants are returned when arabic=True.
# ---------------------------------------------------------------------------

def describe_maqam(maqam, arabic=False):
    """A one-paragraph description of a maqam: its family, its lower and upper
    ajnas, its ghammaz, the flavour of its scale, and its traditional mood."""
    low, up, join = maqam_ajnas(maqam)
    name = maqam.get("n", "?")
    join_name = "fifth" if join >= 650 else "fourth" if join >= 450 else "third"
    fam = maqam_family(name)
    mood = maqam_mood(name, arabic=arabic)
    if arabic:
        join_ar = (u"الخامسة" if join >= 650 else
                   u"الرابعة" if join >= 450 else u"الثالثة")
        parts = [u"مقام %s." % maqam_said(name)]
        if fam:
            parts.append(u"من عائلة %s." % maqam_said(fam))
        if low[0]:
            parts.append(u"الجنس السفلي %s." % (_jins_ar(low[2]) or low[0]))
        if up[0]:
            parts.append(u"والجنس العلوي %s على %s." % (_jins_ar(up[2]) or up[0], join_ar))
        if mood:
            parts.append(u"يرتبط في التقليد الموسيقي بما يلي: %s." % mood)
        return u" ".join(parts)
    parts = ["Maqam %s." % name]
    if fam:
        parts.append("It belongs to the %s family." % fam)
    if low[0]:
        parts.append("Its lower jins is %s." % low[0])
    if up[0]:
        parts.append("Its upper jins is %s, joined at the %s." % (up[0], join_name))
    if mood:
        parts.append("It is traditionally associated with %s." % mood)
    return " ".join(parts)


def maqam_said(name):
    """The Arabic name of a maqam or of a family."""
    try:
        from . import saynames
    except ImportError:
        import saynames
    return saynames.say(name)


def _said(jins):
    return _jins_ar(jins[2]) or jins[0]


def _jins_ar(key):
    if _maq is not None and hasattr(_maq, "JINS_AR"):
        if key in _maq.JINS_AR:
            return _maq.JINS_AR[key]
    info = _JINS_LIB.get(key)
    return info[1] if info else None


def describe_scale_intervals(maqam, arabic=False):
    """Name each step of the scale in turn (tonic to 2nd, 2nd to 3rd, ...) so a
    learner hears the maqam's interval structure."""
    degs = list(maqam.get("deg", []))
    if not degs:
        return ""
    full = degs + [1200]
    steps = []
    for i in range(len(full) - 1):
        iv = interval_name(full[i + 1] - full[i], arabic=arabic)
        steps.append(iv)
    if arabic:
        return u"خطوات السلّم: " + u"، ".join(steps)
    return "Scale steps: " + ", ".join(steps)


def list_jins_library(arabic=False):
    """Return the names of the ajnas Maqamusic knows, for a help listing."""
    out = []
    for key, (en, ar, steps, span) in _JINS_LIB.items():
        out.append(ar if arabic else en)
    return out


# ---------------------------------------------------------------------------
# Maqam character: the traditional emotional/aesthetic associations, the family
# (classified by lower jins), and the documented sayr direction. Sourced from
# maqamworld.com, Wikipedia's Arabic maqam article, and Abu Shumays. These are
# traditional associations — every source stresses they are conventions, felt
# differently by different listeners — so the add-on presents them as such.
# ---------------------------------------------------------------------------

# maqam name -> (English mood, Arabic mood)
_MAQAM_MOOD = {
    "Rast":     ("pride, power and soundness of mind", u"الفخر والقوّة وسلامة العقل"),
    "Bayati":   ("vitality, joy and femininity", u"الحيويّة والفرح والأنوثة"),
    "Sikah":    ("love", u"الحبّ"),
    "Saba":     ("sadness and pain", u"الحزن والألم"),
    "Hijaz":    ("the distant desert; longing", u"الصحراء البعيدة والشوق"),
    "Nahawand": ("warmth, tenderness and longing", u"الدفء والحنان والشوق"),
    "Kurd":     ("tenderness and intimacy", u"الرقّة والحميميّة"),
    "Ajam":     ("brightness and majesty", u"السطوع والجلال"),
    "Nikriz":   ("brilliance and surprise", u"اللمعان والمفاجأة"),
    "Hijazkar": ("solemnity and grandeur", u"الوقار والعظمة"),
    "Huzam":    ("deep feeling and yearning", u"العاطفة العميقة والحنين"),
    "Suznak":   ("nobility coloured by sorrow", u"النبل المشوب بالأسى"),
    "Mahur":    ("brightness and openness", u"السطوع والانفتاح"),
    "Nawa Athar":("drama and tension", u"الدراما والتوتّر"),
    "Athar Kurd":("mystery and gravity", u"الغموض والجدّيّة"),
    "Farahfaza":("gentle melancholy", u"الكآبة اللطيفة"),
    "Saba Zamzam":("plaintive sweetness", u"الحلاوة الشجيّة"),
    "Bastanigar":("contemplation and sorrow", u"التأمّل والأسى"),
}

# maqam family by lower jins (each maqam belongs to the family of its lower jins).
_MAQAM_FAMILY = {
    "Rast": "Rast", "Suznak": "Rast", "Mahur": "Rast", "Nayruz": "Rast",
    "Yakah": "Rast",
    "Bayati": "Bayati", "Bayati Shuri": "Bayati", "Husseini": "Bayati",
    "Bayati Husseini": "Bayati",
    "Sikah": "Sikah", "Huzam": "Sikah", "Iraq": "Sikah", "Bastanigar": "Sikah",
    "Awj Iraq": "Sikah", "Rahat al-Arwah": "Sikah",
    "Shadd Araban": "Hijaz", "Suzidil": "Hijaz", "Awj Ara": "Hijaz",
    "Hijaz": "Hijaz", "Hijazkar": "Hijaz", "Zanjaran": "Hijaz",
    "Nahawand": "Nahawand", "Farahfaza": "Nahawand", "Ushaq Masri": "Nahawand",
    "Nikriz": "Nikriz", "Nawa Athar": "Nikriz",
    "Athar Kurd": "Nikriz",              # maqamworld.com, Nikriz family
    "Kurd": "Kurd", "Hijazkar Kurd": "Kurd", "Lami": "Kurd",
    "Ajam": "Ajam", "Shawq Afza": "Ajam",
    "Saba": "Saba", "Saba Zamzam": "Saba",
}


def maqam_mood(maqam_name, arabic=False):
    """The traditional emotional association of a maqam, or None if unknown."""
    m = _MAQAM_MOOD.get(maqam_name)
    if not m:
        return None
    return m[1] if arabic else m[0]


def maqam_family(maqam_name):
    """The family (lower-jins group) a maqam belongs to, or None."""
    return _MAQAM_FAMILY.get(maqam_name)


def family_members(family_name):
    """All maqams Maqamusic knows in a given family."""
    return [m for m, f in _MAQAM_FAMILY.items() if f == family_name]


def core_ajnas_mnemonic(arabic=False):
    """The classic eight-jins mnemonic and the ajnas it encodes."""
    names = [(_JINS_LIB[k][1] if arabic else _JINS_LIB[k][0]) for k in CORE_AJNAS if k in _JINS_LIB]
    if arabic:
        return u"صُنِع بسحرك — وفيها ثمانية أجناس: " + u"، ".join(names)
    return ("\"Suni'a bi-sihirka\" (made with your magic) — its eight letters give "
            "the eight core ajnas: " + ", ".join(names))


def compare_maqamat(name_a, name_b, arabic=False):
    """Compare two maqamat tone by tone and return a spoken description of how
    they relate: which scale degrees they share, where they differ (and by how
    much), and whether they share a lower or upper jins. This is derived entirely
    from the stored scale data — it states only facts about the notes, nothing
    interpretive — so it is a reliable study aid for hearing what turns one maqam
    into another.
    """
    if _maq is None:
        return ""
    a = b = None
    for m in _maq.MAQAMS:
        if m["n"] == name_a:
            a = m
        if m["n"] == name_b:
            b = m
    if a is None or b is None:
        return ""
    da = _round_set(a.get("deg", []))
    db = _round_set(b.get("deg", []))
    # align degree by degree up the scale (both are one-octave scales)
    n = min(len(da), len(db))
    same = 0
    diffs = []
    for i in range(n):
        if da[i] == db[i]:
            same += 1
        else:
            delta = db[i] - da[i]
            diffs.append((i + 1, da[i], db[i], delta))
    # shared ajnas
    la, ua, _ = maqam_ajnas(a)
    lb, ub, _ = maqam_ajnas(b)
    shared_low = la[2] and lb[2] and la[2] == lb[2]
    shared_up = ua[2] and ub[2] and ua[2] == ub[2]

    if arabic:
        parts = [u"%s و%s: " % (maqam_said(name_a), maqam_said(name_b))]
        parts.append(u"عدد الدرجات المتّفقة %d من %d. " % (same, n))
        if shared_low:
            parts.append(u"ويشتركان في الجنس السفلي %s. " % (_jins_ar(la[2]) or la[0]))
        if shared_up:
            parts.append(u"ويشتركان في الجنس العلوي %s. " % (_jins_ar(ua[2]) or ua[0]))
        if not diffs:
            parts.append(u"وسلّمهما متطابق في هذه المساحة.")
        else:
            ds = []
            for deg, ca, cb, delta in diffs:
                direction = u"أعلى" if delta > 0 else u"أخفض"
                ds.append(u"الدرجة %d %s بـ %d سنت" % (deg, direction, abs(delta)))
            parts.append(u"ويختلفان في: " + u"، ".join(ds) + u".")
        return u"".join(parts)

    parts = ["%s vs %s: " % (name_a, name_b)]
    parts.append("they agree on %d of %d scale degrees. " % (same, n))
    if shared_low:
        parts.append("They share the lower %s jins. " % la[0])
    if shared_up:
        parts.append("They share the upper %s jins. " % ua[0])
    if not diffs:
        parts.append("Their scales are identical over this range.")
    else:
        ds = []
        for deg, ca, cb, delta in diffs:
            direction = "higher" if delta > 0 else "lower"
            ds.append("degree %d is %d cents %s" % (deg, abs(delta), direction))
        parts.append("They differ at: " + ", ".join(ds) + ".")
    return "".join(parts)
