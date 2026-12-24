# -*- coding: UTF-8 -*-
# Iqa'at (Arabic rhythmic cycles). Each pattern is a list of pulse tokens over
# one cycle:
#   "D" = dum (low, resonant)   "T" = tak (high, sharp)
#   "t" = light tak (softer)    "-" = rest ("es"/"iss", a silence)
#
# Tokens are scheduled as EIGHTH-note pulses by default. A rhythm may set
# "res": 16 to be read as SIXTEENTH-note pulses instead (needed for the 4/4
# folk rhythms whose skeletons place strokes on the 'e' and 'a' subdivisions).
# "beats" is the count of main beats in the cycle (the time-signature
# numerator), used only for display.
#
# Sources: maqamworld.com (Johnny Farraj), the AMAR Foundation for Arab Music
# Archiving & Research, and standard American-Creole skeletal notation. Patterns
# are skeletons — a real performer ornaments them — but the dum/tak/rest
# placements here follow the cited references.

IQAAT = [
    # ---- 2/4 family (fast folk) ------------------------------------------
    # Malfuf: dum + two off-beat taks. 8th-note resolution.
    {"n": "Malfuf", "ar": u"\u0645\u0644\u0641\u0648\u0641", "beats": 2, "res": 16,
     "pat": ["D", "-", "T", "-", "T", "-", "-", "-"]},
    # Ayyub: dum, rest, dum (on the 'a'), tak. 8th-note.
    {"n": "Ayyub", "ar": u"\u0623\u064a\u0648\u0628", "beats": 2, "res": 16,
     "pat": ["D", "-", "-", "T", "D", "-", "T", "-"]},
    # Fallahi: like a fast maqsum compressed to 2 beats. 16th-note.
    {"n": "Fallahi", "ar": u"\u0641\u0644\u0627\u062d\u064a", "beats": 2, "res": 16,
     "pat": ["D", "-", "T", "-", "D", "-", "T", "-"]},
    # Wahda Saghira (small wahda): one dum, one tak. 8th-note.
    {"n": "Wahda Saghira", "ar": u"\u0648\u062d\u062f\u0629 \u0635\u063a\u064a\u0631\u0629", "beats": 2, "res": 16,
     "pat": ["D", "-", "-", "-", "T", "-", "-", "-"]},
    # Karachi: dum then a late tak. 8th-note.
    {"n": "Karachi", "ar": u"\u0643\u0631\u0627\u062a\u0634\u064a", "beats": 2, "res": 16,
     "pat": ["D", "-", "-", "-", "-", "T", "-", "-"]},

    # ---- 4/4 family (the heart of the repertoire), 16th-note resolution ---
    # Maqsum: D.T...T.D...T... — dums on 1 and the 'and' of 2.
    {"n": "Maqsum", "ar": u"\u0645\u0642\u0633\u0648\u0645", "beats": 4, "res": 16,
     "pat": ["D", "-", "T", "-", "-", "-", "T", "-",
             "D", "-", "-", "-", "T", "-", "-", "-"]},
    # Baladi (Masmudi Saghir): D.D...T.D...T... — dum-dum on 1, '1&'.
    {"n": "Baladi", "ar": u"\u0628\u0644\u062f\u064a", "beats": 4, "res": 16,
     "pat": ["D", "-", "D", "-", "-", "-", "T", "-",
             "D", "-", "-", "-", "T", "-", "-", "-"]},
    # Saidi: D.T...D.D...T... — the middle dum gives the grounded Saidi feel.
    {"n": "Saidi", "ar": u"\u0635\u0639\u064a\u062f\u064a", "beats": 4, "res": 16,
     "pat": ["D", "-", "T", "-", "-", "-", "D", "-",
             "D", "-", "-", "-", "T", "-", "-", "-"]},
    # Wahda: D...T...T...... — one strong dum, taks on 2 and 3. Spacious.
    {"n": "Wahda", "ar": u"\u0648\u062d\u062f\u0629", "beats": 4, "res": 16,
     "pat": ["D", "-", "-", "-", "T", "-", "-", "-",
             "T", "-", "-", "-", "-", "-", "-", "-"]},
    # Wahda wa Nuss ("one and a half"): D...T...D...T... a fuller wahda.
    {"n": "Wahda wa Nuss", "ar": u"\u0648\u062d\u062f\u0629 \u0648\u0646\u0635", "beats": 4, "res": 16,
     "pat": ["D", "-", "-", "-", "T", "-", "-", "-",
             "D", "-", "-", "-", "T", "-", "-", "-"]},
    # Rumba: a 4/4 Latin-flavoured iqa used in Arabic pop.
    {"n": "Rumba", "ar": u"\u0631\u0648\u0645\u0628\u0627", "beats": 4, "res": 16,
     "pat": ["D", "-", "-", "T", "-", "-", "D", "-",
             "-", "-", "T", "-", "D", "-", "T", "-"]},
    # Zaffa: the wedding-procession rhythm, bold and march-like.
    {"n": "Zaffa", "ar": u"\u0632\u0641\u0629", "beats": 4, "res": 16,
     "pat": ["D", "-", "-", "-", "T", "-", "T", "-",
             "D", "-", "D", "-", "T", "-", "-", "-"]},
    # Nawari: a lively gypsy-flavoured 4/4.
    {"n": "Nawari", "ar": u"\u0646\u0648\u0627\u0631\u064a", "beats": 4, "res": 16,
     "pat": ["D", "-", "T", "-", "D", "-", "T", "-",
             "D", "D", "-", "-", "T", "-", "-", "-"]},

    # ---- 3-beat & 5-beat ------------------------------------------------
    # Samai Darij: a quick 3/4. 8th-note.
    {"n": "Samai Darij", "ar": u"\u0633\u0645\u0627\u0639\u064a \u062f\u0627\u0631\u062c", "beats": 3, "res": 8,
     "pat": ["D", "-", "T", "-", "T", "-"]},
    # Samai Saraband: a slow 3/8 cradle. 8th-note (3 pulses each half).
    {"n": "Samai Saraband", "ar": u"\u0633\u0645\u0627\u0639\u064a \u0633\u0631\u0627\u0628\u0627\u0646\u062f", "beats": 3, "res": 8,
     "pat": ["D", "-", "-", "T", "-", "-"]},
    # Thurayya: a 5/8 cycle (3+2). 8th-note.
    {"n": "Thurayya", "ar": u"\u062b\u0631\u064a\u0627", "beats": 5, "res": 8,
     "pat": ["D", "-", "-", "T", "-", "D", "-", "T", "-", "-"]},

    # ---- 6-beat ---------------------------------------------------------
    # Sudasi: a 6/4. 8th-note.
    {"n": "Sudasi", "ar": u"\u0633\u062f\u0627\u0633\u064a", "beats": 6, "res": 8,
     "pat": ["D", "-", "T", "-", "D", "-", "T", "-", "T", "-", "-", "-"]},
    # Yuruk Semai: a flowing 6/8. 8th-note.
    {"n": "Yuruk Semai", "ar": u"\u064a\u0648\u0631\u0643 \u0633\u0645\u0627\u0639\u064a", "beats": 6, "res": 4,
     "pat": ["D", "-", "T", "D", "-", "T"]},

    # ---- 7-beat ---------------------------------------------------------
    # Dawr Hindi: 7/8 (3+2+2), mysterious. 8th-note.
    {"n": "Dawr Hindi", "ar": u"\u062f\u0648\u0631 \u0647\u0646\u062f\u064a", "beats": 7, "res": 4,
     "pat": ["D", "-", "T", "D", "-", "T", "-"]},
    # Nawakht: a 7/4 cycle. 8th-note.
    {"n": "Nawakht", "ar": u"\u0646\u0648\u0627\u062e\u062a", "beats": 7, "res": 8,
     "pat": ["D", "-", "-", "T", "-", "D", "-", "T", "-", "T", "-", "-", "-", "-"]},

    # ---- 8-beat ---------------------------------------------------------
    # Masmudi Kabir ("big masmudi"): the grand 8/4. 16th-note (32 pulses).
    # D...D.......T...D.......T...T...
    {"n": "Masmudi Kabir", "ar": u"\u0645\u0635\u0645\u0648\u062f\u064a \u0643\u0628\u064a\u0631", "beats": 8, "res": 16,
     "pat": ["D", "-", "-", "-", "D", "-", "-", "-", "-", "-", "-", "-", "T", "-", "-", "-",
             "D", "-", "-", "-", "-", "-", "-", "-", "T", "-", "-", "-", "T", "-", "-", "-"]},
    # Chiftetelli: slow 8/4 with the dum-dum-tak feel. 16th-note.
    {"n": "Chiftetelli", "ar": u"\u0634\u0641\u062a\u062a\u0644\u064a", "beats": 8, "res": 16,
     "pat": ["D", "-", "-", "-", "T", "-", "T", "-", "-", "-", "T", "-", "T", "-", "-", "-",
             "D", "-", "-", "-", "D", "-", "-", "-", "T", "-", "-", "-", "-", "-", "-", "-"]},
    # Wahda Kabira ("big wahda"): a stately 8/4. 8th-note (16 pulses).
    {"n": "Wahda Kabira", "ar": u"\u0648\u062d\u062f\u0629 \u0643\u0628\u064a\u0631\u0629", "beats": 8, "res": 8,
     "pat": ["D", "-", "-", "-", "T", "-", "-", "-",
             "D", "-", "-", "-", "T", "-", "T", "-"]},
    # Katakufti: an 8/8 with a busy, interlocking feel. 8th-note.
    {"n": "Katakufti", "ar": u"\u0643\u062a\u0627\u0643\u0641\u062a\u064a", "beats": 8, "res": 4,
     "pat": ["D", "T", "-", "T", "D", "-", "T", "-"]},
    # Bambi: an 8/4 used under taqasim. 8th-note.
    {"n": "Bambi", "ar": u"\u0628\u0645\u0628\u064a", "beats": 8, "res": 8,
     "pat": ["D", "-", "-", "T", "-", "-", "D", "-", "T", "-", "-", "T", "-", "-", "-", "-"]},

    # ---- 9-beat ---------------------------------------------------------
    # Aqsaq ("limping") 9/8 (2+2+2+3). 8th-note.
    {"n": "Aqsaq", "ar": u"\u0623\u0642\u0635\u0627\u0642", "beats": 9, "res": 4,
     "pat": ["D", "-", "T", "-", "D", "-", "T", "T", "-"]},
    # Karsilama: a 9/8 (2+2+2+3) Turkish/Levantine line-dance rhythm. 8th-note.
    {"n": "Karsilama", "ar": u"\u0643\u0627\u0631\u0634\u0644\u0627\u0645\u0627", "beats": 9, "res": 4,
     "pat": ["D", "-", "T", "-", "D", "-", "T", "T", "-"]},

    # ---- 10-beat --------------------------------------------------------
    # Samai Thaqil: the classic 10/8 (3+2+2+3). AMAR Foundation skeleton:
    # "dum iss iss tak iss dum iss tak iss iss" -> D..T.D.T..
    {"n": "Samai Thaqil", "ar": u"\u0633\u0645\u0627\u0639\u064a \u062b\u0642\u064a\u0644", "beats": 10, "res": 4,
     "pat": ["D", "-", "-", "T", "-", "D", "-", "T", "-", "-"]},
    # Jurjina: a 10/8 (3+2+2+3) folk rhythm of Iraq/Iran, faster than Samai.
    {"n": "Jurjina", "ar": u"\u062c\u0648\u0631\u062c\u064a\u0646\u0627", "beats": 10, "res": 4,
     "pat": ["D", "-", "T", "D", "-", "T", "-", "D", "T", "-"]},
    # Mudawwar Shami: a 10/4 Levantine cycle. 8th-note.
    {"n": "Mudawwar Shami", "ar": u"\u0645\u062f\u0648\u0631 \u0634\u0627\u0645\u064a", "beats": 10, "res": 8,
     "pat": ["D", "-", "-", "T", "-", "D", "-", "-", "T", "-",
             "D", "-", "T", "-", "T", "-", "-", "-", "-", "-"]},

    # ---- longer Muwashah cycles ----------------------------------------
    # Awis: an 11/8. 8th-note.
    {"n": "Awis", "ar": u"\u0639\u0648\u064a\u0635", "beats": 11, "res": 4,
     "pat": ["D", "-", "T", "-", "D", "-", "-", "T", "-", "T", "-"]},
    # Murabba: a 13/4 muwashah cycle (skeleton). 8th-note.
    {"n": "Murabba", "ar": u"\u0645\u0631\u0628\u0639", "beats": 13, "res": 8,
     "pat": ["D", "-", "-", "T", "-", "D", "-", "T", "-", "D", "-", "T", "-",
             "T", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-"]},
    # Mukhammas: a 16/4 grand muwashah cycle (skeleton). 8th-note.
    {"n": "Mukhammas", "ar": u"\u0645\u062e\u0645\u0633", "beats": 16, "res": 8,
     "pat": ["D", "-", "-", "-", "T", "-", "D", "-", "T", "-", "-", "-", "D", "-", "T", "-",
             "D", "-", "-", "-", "T", "-", "-", "-", "D", "-", "T", "-", "T", "-", "-", "-"]},
    # ---- Turkish / Ottoman and Andalusian additions (3.9.2) --------------
    # Aksak Semai, 10/8 grouped 3+2+2+3 (the classical alternate grouping). One
    # cell per 8th (res 8 -> 2 cells per beat is wrong here; these are 8th pulses,
    # so res 8 and 10 cells). We write 10 eighth-cells: dums start each group.
    {"n": "Aksak Semai", "ar": u"\u0623\u0642\u0635\u0627\u0642 \u0633\u0645\u0627\u0639\u064a", "beats": 5, "res": 4,
     "pat": ["D", "-", "-", "T", "-", "D", "-", "T", "-", "-"]},
    # Zarafat, 13/8: a long Ottoman cycle. 13 eighth-cells.
    {"n": "Zarafat", "ar": u"\u0638\u0631\u0627\u0641\u0629", "beats": 13, "res": 8,
     "pat": ["D", "-", "-", "T", "-", "D", "-", "-", "T", "-", "D", "-", "T",
             "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-"]},
    # Muhajjar, 14/4: a stately Andalusian muwashah cycle. 14 quarter-beats.
    {"n": "Muhajjar", "ar": u"\u0645\u0647\u062c\u0631", "beats": 14, "res": 4,
     "pat": ["D", "-", "-", "-", "T", "-", "D", "-", "-", "-", "T", "-", "D", "-",
             "T", "-", "-", "-", "D", "-", "-", "-", "T", "-", "T", "-", "-", "-"]},
    # Shanbar Kabir, 24/4: one of the longest classical cycles. 24 quarter-beats.
    {"n": "Shanbar Kabir", "ar": u"\u0634\u0646\u0628\u0631 \u0643\u0628\u064a\u0631", "beats": 24, "res": 4,
     "pat": ["D", "-", "-", "-", "T", "-", "D", "-", "T", "-", "-", "-",
             "D", "-", "-", "-", "T", "-", "D", "-", "T", "-", "-", "-",
             "D", "-", "T", "-", "D", "-", "-", "-", "T", "-", "D", "-",
             "T", "-", "-", "-", "D", "-", "T", "-", "T", "-", "-", "-"]},
]

# Percussion voices, rendered by the synth's play_tone(). Dum = low pitched
# thump, tak = high sharp click.
DUM_FREQ = 90.0
TAK_FREQ = 320.0


def beat_reading(iq):
    """A spoken description of a rhythm's skeleton in English, e.g.
    'dum, rest, rest, tak, rest, dum, rest, tak, rest, rest'. Used by the
    'read the beats' command so a screen-reader user can hear the pattern."""
    names = {"D": "dum", "T": "tak", "t": "tak", "-": "rest"}
    return ", ".join(names.get(tok, "rest") for tok in iq["pat"])


def beat_reading_ar(iq):
    """A spoken description of the skeleton in Arabic (dum/tak/es)."""
    names = {"D": u"\u062f\u0645", "T": u"\u062a\u0643", "t": u"\u062a\u0643", "-": u"\u0625\u0633"}
    return u"\u060c ".join(names.get(tok, u"\u0625\u0633") for tok in iq["pat"])
