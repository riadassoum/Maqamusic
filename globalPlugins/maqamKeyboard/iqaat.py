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
# numerator), used only for display. It always equals the cycle's length in
# quarter notes; for x/8 rhythms one cell (res 4) stands for one eighth.
#
# Sources, marked on each rhythm that was checked against them:
#   [F] M. Frishkopf, "Some Arab rhythmic cycles", University of Alberta, 2009
#   [J] Jas, "Middle Eastern Rhythms List", khafif.com
#   [N] M. S. J. Issa, thesis on Arab rhythms, An-Najah University, notation p. 55-60
#   [A] acousticslab.org, Near Eastern metric modes
#   [B] babayagamusic.com, rhythm diagrams
#   [M] maqamworld.com (text only; its notation is in pictures)
# Rumba, Sudasi, Katakufti, Wahda Saghira and Wahda Kabira are kept as they were:
# sources disagree or none was found. Patterns are skeletons that a real
# performer ornaments, and names vary from city to city.

IQAAT = [
    # ---- 2/4 family (fast folk) ------------------------------------------
    # Malfuf: 3+3+2, dum tak tak. [F][J][A]
    {"n": "Malfuf", "ar": u"\u0645\u0644\u0641\u0648\u0641", "beats": 2, "res": 16,
     "pat": ["D", "-", "-", "T", "-", "-", "T", "-"]},
    # Ayyub: dum, rest, dum (on the 'a'), tak. 8th-note.
    {"n": "Ayyub", "ar": u"\u0623\u064a\u0648\u0628", "beats": 2, "res": 16,
     "pat": ["D", "-", "-", "T", "D", "-", "T", "-"]},
    # Fallahi: maqsum squeezed into two beats. [F][J]
    {"n": "Fallahi", "ar": u"\u0641\u0644\u0627\u062d\u064a", "beats": 2, "res": 16,
     "pat": ["D", "T", "-", "T", "D", "-", "T", "-"]},
    # Wahda Saghira (small wahda): one dum, one tak. 8th-note.
    {"n": "Wahda Saghira", "ar": u"\u0648\u062d\u062f\u0629 \u0635\u063a\u064a\u0631\u0629", "beats": 2, "res": 16,
     "pat": ["D", "-", "-", "-", "T", "-", "-", "-"]},
    # Karachi: opens on a tak and lands on the dum. [N][J]
    {"n": "Karachi", "ar": u"\u0643\u0631\u0627\u062a\u0634\u064a", "beats": 2, "res": 16,
     "pat": ["T", "-", "-", "-", "T", "-", "D", "-"]},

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
    # Wahda: one dum, taks on the 'and' of 2 and on 4. [F][N]
    {"n": "Wahda", "ar": u"\u0648\u062d\u062f\u0629", "beats": 4, "res": 16,
     "pat": ["D", "-", "-", "-", "-", "-", "T", "-", "-", "-", "-", "-", "T", "-", "-", "-"]},
    # Wahda wa Nuss: maqsum with its first tak half an eighth late. [M]
    {"n": "Wahda wa Nuss", "ar": u"\u0648\u062d\u062f\u0629 \u0648\u0646\u0635", "beats": 4, "res": 16,
     "pat": ["D", "-", "-", "T", "-", "-", "T", "-", "D", "-", "-", "-", "T", "-", "-", "-"]},
    # Rumba: a 4/4 Latin-flavoured iqa used in Arabic pop.
    {"n": "Rumba", "ar": u"\u0631\u0648\u0645\u0628\u0627", "beats": 4, "res": 16,
     "pat": ["D", "-", "-", "T", "-", "-", "D", "-",
             "-", "-", "T", "-", "D", "-", "T", "-"]},
    # Zaffa: the wedding procession; quick double tak after the dum. [F][J][N]
    {"n": "Zaffa", "ar": u"\u0632\u0641\u0629", "beats": 4, "res": 16,
     "pat": ["D", "-", "t", "t", "T", "-", "T", "-", "D", "-", "T", "-", "T", "-", "-", "-"]},
    # Nawari: the dabke rhythm, tak before dum. [J][B]
    {"n": "Nawari", "ar": u"\u0646\u0648\u0627\u0631\u064a", "beats": 4, "res": 16,
     "pat": ["T", "-", "D", "-", "-", "-", "T", "-", "D", "-", "-", "-", "T", "-", "-", "-"]},

    # ---- 3-beat & 5-beat ------------------------------------------------
    # Samai Darij: a quick 3/4. [F][J][N]
    {"n": "Samai Darij", "ar": u"\u0633\u0645\u0627\u0639\u064a \u062f\u0627\u0631\u062c", "beats": 3, "res": 8,
     "pat": ["D", "-", "T", "T", "T", "-"]},
    # Samai Saraband: 3/8, one cell per eighth. [J]; [N] adds a tak on 2.
    {"n": "Samai Saraband", "ar": u"\u0633\u0645\u0627\u0639\u064a \u0633\u0631\u0627\u0628\u0627\u0646\u062f", "beats": 3, "res": 4,
     "pat": ["D", "-", "T"]},
    # Thurayya: 5/8 (2+2+1), the Turk aksagi of Turkish music. It was stored as
    # ten pulses of Samai Thaqil. [J], one source for the strokes.
    {"n": "Thurayya", "ar": u"\u062b\u0631\u064a\u0627", "beats": 5, "res": 4,
     "pat": ["D", "-", "T", "-", "T"]},

    # ---- 6-beat ---------------------------------------------------------
    # Sudasi: a 6/4. 8th-note.
    {"n": "Sudasi", "ar": u"\u0633\u062f\u0627\u0633\u064a", "beats": 6, "res": 8,
     "pat": ["D", "-", "T", "-", "D", "-", "T", "-", "T", "-", "-", "-"]},
    # Yuruk Semai: 6/8. [F][J][N]
    {"n": "Yuruk Semai", "ar": u"\u064a\u0648\u0631\u0643 \u0633\u0645\u0627\u0639\u064a", "beats": 6, "res": 4,
     "pat": ["D", "T", "T", "D", "T", "-"]},

    # ---- 7-beat ---------------------------------------------------------
    # Dawr Hindi: 7/8 (3+4). [F][J]
    {"n": "Dawr Hindi", "ar": u"\u062f\u0648\u0631 \u0647\u0646\u062f\u064a", "beats": 7, "res": 4,
     "pat": ["D", "T", "T", "D", "-", "T", "-"]},
    # Nawakht: 7/4 (3+2+2), one cell per quarter. [F][J][N]
    {"n": "Nawakht", "ar": u"\u0646\u0648\u0627\u062e\u062a", "beats": 7, "res": 4,
     "pat": ["D", "-", "T", "D", "-", "T", "T"]},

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
    # Bambi: 8/4 (3+3+3+3+4). [J][B]
    {"n": "Bambi", "ar": u"\u0628\u0645\u0628\u064a", "beats": 8, "res": 8,
     "pat": ["D", "-", "-", "T", "-", "-", "T", "-", "-", "T", "-", "-", "D", "-", "D", "-"]},

    # ---- 9-beat ---------------------------------------------------------
    # Aqsaq ("limping"): 9/8, last tak on the ninth pulse; Karsilama puts it on
    # the eighth. [F][N]; [J] treats the two as one.
    {"n": "Aqsaq", "ar": u"\u0623\u0642\u0635\u0627\u0642", "beats": 9, "res": 4,
     "pat": ["D", "-", "T", "-", "D", "-", "T", "-", "T"]},
    # Karsilama: a 9/8 (2+2+2+3) Turkish/Levantine line-dance rhythm. 8th-note.
    {"n": "Karsilama", "ar": u"\u0643\u0627\u0631\u0634\u0644\u0627\u0645\u0627", "beats": 9, "res": 4,
     "pat": ["D", "-", "T", "-", "D", "-", "T", "T", "-"]},

    # ---- 10-beat --------------------------------------------------------
    # Samai Thaqil: the classic 10/8 (3+2+2+3), two dums on 6 and 7. [F][J][A]
    {"n": "Samai Thaqil", "ar": u"\u0633\u0645\u0627\u0639\u064a \u062b\u0642\u064a\u0644", "beats": 10, "res": 4,
     "pat": ["D", "-", "-", "T", "-", "D", "D", "T", "-", "-"]},
    # Jurjina: 10/8 (or 10/16), faster than Samai, Iraq. [J][N]
    {"n": "Jurjina", "ar": u"\u062c\u0648\u0631\u062c\u064a\u0646\u0627", "beats": 10, "res": 4,
     "pat": ["D", "-", "T", "T", "-", "D", "-", "T", "-", "-"]},
    # Mudawwar Shami: 10/4, one cell per quarter. [J], one source; it is the
    # 12-beat Mudawwar of [F] and [N] with two rests fewer.
    {"n": "Mudawwar Shami", "ar": u"\u0645\u062f\u0648\u0631 \u0634\u0627\u0645\u064a", "beats": 10, "res": 4,
     "pat": ["D", "-", "T", "-", "D", "D", "D", "-", "T", "-"]},

    # ---- longer Muwashah cycles ----------------------------------------
    # Awis: 11/8 (3+4+4). [F][J][N]
    {"n": "Awis", "ar": u"\u0639\u0648\u064a\u0635", "beats": 11, "res": 4,
     "pat": ["D", "-", "T", "D", "-", "T", "T", "D", "D", "-", "T"]},
    # Murabba: 13/4, in eighths. [F][J][N]
    {"n": "Murabba", "ar": u"\u0645\u0631\u0628\u0639", "beats": 13, "res": 8,
     "pat": ["D", "-", "T", "-", "-", "-", "D", "-", "-", "T", "-", "-", "T", "-", "T", "-",
             "-", "-", "T", "-", "T", "-", "D", "-", "-", "-"]},
    # Mukhammas: the Egyptian 16/4, one cell per quarter. [J][N]
    {"n": "Mukhammas", "ar": u"\u0645\u062e\u0645\u0633", "beats": 16, "res": 4,
     "pat": ["D", "-", "D", "-", "D", "-", "T", "-", "T", "-", "T", "T", "D", "-", "T", "T"]},
    # ---- Turkish / Ottoman and Andalusian additions (3.9.2) --------------
    # --- Turkish / Ottoman and long muwashah cycles ---
    # Aksak Semai: 10/8 in six strokes (2+1+2+2+2+1). [J]; six strokes also in
    # TDV Islam Ansiklopedisi. It was a copy of Samai Thaqil.
    {"n": "Aksak Semai", "ar": u"\u0623\u0642\u0635\u0627\u0642 \u0633\u0645\u0627\u0639\u064a", "beats": 10, "res": 4,
     "pat": ["D", "-", "T", "T", "-", "D", "-", "T", "-", "T"]},
    # Zarafat (Dharafat): 13/8 (3+3+4+3), one cell per eighth. [J]; the metre
    # also in [M]. Half of the old cycle was silence.
    {"n": "Zarafat", "ar": u"\u0638\u0631\u0627\u0641\u0627\u062a", "beats": 13, "res": 4,
     "pat": ["D", "-", "-", "T", "-", "-", "D", "-", "D", "D", "T", "-", "-"]},
    # Muhajjar: 14/4, in eighths. [F][J]
    {"n": "Muhajjar", "ar": u"\u0645\u0647\u062c\u0631", "beats": 14, "res": 8,
     "pat": ["D", "-", "D", "-", "D", "-", "-", "-", "T", "-", "-", "-", "D", "-", "-", "T",
             "-", "-", "T", "-", "T", "-", "-", "-", "T", "-", "T", "-"]},
    # Shanbar Kabir: 48/4, one of the longest cycles. [J], one source for the
    # strokes. The shorter Shanbar Halabi (24/4) is another rhythm.
    {"n": "Shanbar Kabir", "ar": u"\u0634\u0646\u0628\u0631 \u0643\u0628\u064a\u0631", "beats": 48, "res": 4,
     "pat": ["D", "-", "-", "-", "T", "-", "T", "-", "D", "-", "-", "-", "D", "-", "D", "-",
             "T", "-", "-", "-", "T", "-", "T", "-", "T", "-", "-", "-", "D", "-", "-", "-",
             "T", "-", "-", "-", "D", "-", "-", "-", "T", "-", "-", "-", "T", "-", "T", "-"]},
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
