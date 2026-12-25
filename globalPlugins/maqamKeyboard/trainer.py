# -*- coding: utf-8 -*-
"""
Interactive ear-training and practice for Maqamusic.

This is the heart of what makes the add-on a genuine learning tool for blind
musicians: a set of spoken, fully keyboard-driven practice games that need no
sighted help and no separate app. Everything here is pure logic — it asks the
host to play sounds and to speak — so it can be unit-tested headlessly and reused
by any front end.

The trainer is engine-agnostic. The host passes in two callbacks:
    say(text)            -> speak a line to the user
    play_freqs(freqs, note_seconds, gap)  -> play a short melodic phrase
and the maqam/theory data it already has. The trainer keeps score, tracks a
streak, adapts difficulty, and remembers the user's best results so practice
feels like progress, not drilling.

Modes:
    maqam        recognise which maqam a phrase is in (multiple choice)
    interval     name the interval between two notes (incl. neutral/3-quarter)
    degree       identify which scale degree of the current maqam was played
    jins         recognise which jins (tetrachord) was played
    tuning       tell which of two notes is the quarter-tone (intonation ear)
    callresponse hear a phrase and play it back (rhythm + pitch memory)
"""

import random

import maqamat as _maq


# ---------------------------------------------------------------------------
# Interval names, including the neutral (three-quarter-tone) intervals that are
# the soul of Arabic music and that Western ear-training never covers.
# key = cents (rounded to nearest 50), value = (English, Arabic)
# ---------------------------------------------------------------------------
INTERVAL_NAMES = {
    0:    ("unison", u"أولى تامّة (النغمة نفسها)"),
    50:   ("quarter tone", u"ربع نغمة"),
    100:  ("semitone (minor second)", u"نصف نغمة (ثانية صغرى)"),
    150:  ("three-quarter tone (neutral second)", u"ثلاثة أرباع نغمة (ثانية محايدة)"),
    200:  ("whole tone (major second)", u"نغمة كاملة (ثانية كبرى)"),
    250:  ("augmented second's flat side", u"ثانية زائدة مخفّفة"),
    300:  ("minor third", u"ثالثة صغرى"),
    350:  ("neutral third", u"ثالثة محايدة"),
    400:  ("major third", u"ثالثة كبرى"),
    450:  ("major third wide", u"ثالثة كبرى واسعة"),
    500:  ("perfect fourth", u"رابعة تامّة"),
    550:  ("half-sharp fourth", u"رابعة زائدة ربع نغمة"),
    600:  ("tritone", u"رابعة زائدة (ثلاث نغمات كاملة)"),
    650:  ("half-flat fifth", u"خامسة ناقصة ربع نغمة"),
    700:  ("perfect fifth", u"خامسة تامّة"),
    750:  ("neutral sixth's low side", u"بين الخامسة والسادسة"),
    800:  ("minor sixth", u"سادسة صغرى"),
    850:  ("neutral sixth", u"سادسة محايدة"),
    900:  ("major sixth", u"سادسة كبرى"),
    950:  ("neutral seventh's low side", u"بين السادسة والسابعة"),
    1000: ("minor seventh", u"سابعة صغرى"),
    1050: ("neutral seventh", u"سابعة محايدة"),
    1100: ("major seventh", u"سابعة كبرى"),
    1150: ("major seventh wide", u"سابعة كبرى واسعة"),
    1200: ("octave", u"ديوان (أوكتاف)"),
}


def interval_name(cents, arabic=False):
    """Name an interval given in cents, snapping to the nearest quarter tone."""
    snapped = int(round(cents / 50.0)) * 50
    snapped = max(0, min(1200, snapped))
    pair = INTERVAL_NAMES.get(snapped)
    if pair is None:
        return u"%d سنت" % snapped if arabic else "%d cents" % snapped
    return pair[1] if arabic else pair[0]


class Trainer(object):
    """A stateful practice session. One Trainer lives for as long as the user is
    practising; it holds the score, the streak, the current question and the
    adaptive difficulty. The host drives it: start a mode, then feed answers."""

    MODES = ("maqam", "interval", "degree", "jins", "tuning", "callresponse")

    def __init__(self, maqams, theory=None, arabic=False,
                 a4=440.0, tuning_factor=1.0):
        self._maqams = maqams
        self._theory = theory
        self.arabic = arabic
        self._a4 = a4
        self._tuning_factor = tuning_factor
        self.mode = None
        self.active = False
        self.score = 0
        self.asked = 0
        self.streak = 0
        self.best_streak = 0
        # the current question: a dict whose shape depends on the mode
        self._q = None
        # difficulty 1..3, rises with the streak, makes choices closer together
        self.level = 1
        # the maqam the degree/jins modes work within (set by the host)
        self.context_maqam = None
        self.context_tonic_midi = 60
        # set by the host: a key of maqamat.INTONATIONS, what the games sound in
        self.intonation = "24tet"

    # -- helpers -----------------------------------------------------------
    def _t(self, en, ar):
        return ar if self.arabic else en

    def _freq(self, midi, cents=0.0):
        semis = (midi - 69) + cents / 100.0
        return self._a4 * (2.0 ** (semis / 12.0))

    def _maqam_by_name(self, name):
        for m in self._maqams:
            if m.get("n") == name:
                return m
        return None

    def _degrees_cents(self, maqam):
        """Cents above the tonic for each scale degree (one octave), via the
        theory engine if present, else from the maqam's stored degrees."""
        return self._written_cents(_maq.in_intonation(maqam, self.intonation))

    def _written_cents(self, maqam):
        if self._theory is not None:
            try:
                return [self._theory.degree_to_cents(maqam, i)
                        for i in range(len(maqam.get("deg", [])) + 1)]
            except Exception:
                pass
        degs = list(maqam.get("deg", []))
        if degs and degs[-1] < 1200:
            degs = degs + [1200]
        return degs

    def _maqam_name(self, maqam):
        return maqam.get("ar" if self.arabic else "n") or maqam.get("n")

    @staticmethod
    def _sound_alike(a, b):
        """True if two lists of cents cannot be told apart by ear when one is
        played: the same notes, or one simply stopping sooner."""
        n = min(len(a), len(b))
        return n == 0 or all(abs(x - y) < 1.0 for x, y in zip(a[:n], b[:n]))

    def _distractors(self, pool, target, cents_of, count=3):
        """Wrong answers that really are wrong. Several maqams are one scale on
        different tonics (Rast and Yakah, Hijazkar and Shadd Araban), and the
        questions all start from one tonic, so offering both had no right answer."""
        others = [x for x in pool if x is not target]
        random.shuffle(others)
        heard = [cents_of(target)]
        out = []
        for x in others:
            if len(out) == count:
                break
            c = cents_of(x)
            if not any(self._sound_alike(c, h) for h in heard):
                heard.append(c)
                out.append(x)
        return out

    # -- session control ---------------------------------------------------
    def start(self, mode, context_maqam=None, context_tonic_midi=60):
        if mode not in self.MODES:
            return None
        self.mode = mode
        self.active = True
        self.score = 0
        self.asked = 0
        self.streak = 0
        self.level = 1
        if context_maqam is not None:
            self.context_maqam = context_maqam
            self.context_tonic_midi = context_tonic_midi
        return self.next_question()

    def stop(self):
        self.active = False
        summary = self.summary()
        self.mode = None
        self._q = None
        return summary

    def summary(self):
        if self.asked == 0:
            return self._t("No questions answered yet.",
                           u"لم تُجَب أيّ أسئلة بعد.")
        pct = int(round(100.0 * self.score / self.asked))
        return self._t(
            "Score: {s} out of {a} ({p}%). Best streak: {b}.".format(
                s=self.score, a=self.asked, p=pct, b=self.best_streak),
            u"النتيجة: {s} من {a} ({p}٪). أطول سلسلة: {b}.".format(
                s=self.score, a=self.asked, p=pct, b=self.best_streak))

    # -- the question router ----------------------------------------------
    def next_question(self):
        """Build the next question and return a dict the host uses to present it:
            {"say": text, "play": [freqs] or None, "note_seconds":, "gap":,
             "choices": [labels] or None}
        The host plays the phrase, speaks the prompt, then calls answer()."""
        if not self.active:
            return None
        if self.mode == "maqam":
            return self._q_maqam()
        if self.mode == "interval":
            return self._q_interval()
        if self.mode == "degree":
            return self._q_degree()
        if self.mode == "jins":
            return self._q_jins()
        if self.mode == "tuning":
            return self._q_tuning()
        if self.mode == "callresponse":
            return self._q_callresponse()
        return None

    def _phrase_for_maqam(self, maqam, tonic_midi):
        """A short, characteristic ascending+descending phrase of a maqam, as a
        list of frequencies."""
        cents = self._degrees_cents(maqam)
        # the whole octave, up and back. Stopping at the fifth played Rast, Suznak,
        # Mahur and Nayruz identically: they differ only above it.
        top = len(cents) - 1
        idxs = list(range(0, top + 1)) + list(range(top - 1, -1, -1))
        return [self._freq(tonic_midi, cents[i]) for i in idxs]

    # -- mode: maqam recognition ------------------------------------------
    def _q_maqam(self):
        pool = list(self._maqams)
        target = random.choice(pool)
        choices = self._distractors(pool, target, self._written_cents) + [target]
        random.shuffle(choices)
        tonic_midi = self.context_tonic_midi
        freqs = self._phrase_for_maqam(target, tonic_midi)
        self._q = {"answer": self._maqam_name(target),
                   "choices": [self._maqam_name(m) for m in choices]}
        labels = ["%d. %s" % (i + 1, name)
                  for i, name in enumerate(self._q["choices"])]
        prompt = self._t(
            "Which maqam is this? Press 1 to {k} to answer, R to hear it again.",
            u"أيّ مقام هذا؟ اضغط 1 إلى {k} للإجابة، وR لسماعه ثانيةً.").format(
            k=len(choices))
        return {"say": prompt + "  " + "   ".join(labels),
                "play": freqs, "note_seconds": 0.34, "gap": 0.02,
                "choices": self._q["choices"]}

    # -- mode: interval ear-training --------------------------------------
    def _q_interval(self):
        # pick an interval in cents; at higher levels include neutral intervals
        base_pool = [100, 200, 300, 400, 500, 700, 900, 1200]
        neutral_pool = [150, 350, 850, 1050]
        pool = base_pool + (neutral_pool if self.level >= 2 else [])
        target_cents = random.choice(pool)
        root = self.context_tonic_midi + random.randint(-2, 5)
        ascending = random.random() < 0.7
        f1 = self._freq(root)
        if ascending:
            freqs = [f1, self._freq(root, target_cents)]
        else:
            freqs = [self._freq(root, target_cents), f1]
        # build multiple-choice from nearby intervals, ALWAYS including the
        # target. We collect neighbours, pad with random intervals if needed,
        # cap at four, and only then guarantee the answer is present (replacing a
        # non-answer if the cap pushed it out), so the correct choice can never be
        # missing.
        all_int = sorted(set(base_pool + neutral_pool))
        idx = all_int.index(target_cents) if target_cents in all_int else 0
        near = set([target_cents])
        for d in (1, 2):
            if idx - d >= 0:
                near.add(all_int[idx - d])
            if idx + d < len(all_int):
                near.add(all_int[idx + d])
        choices = list(near)
        while len(choices) < 4 and len(choices) < len(all_int):
            c = random.choice(all_int)
            if c not in choices:
                choices.append(c)
        choices = choices[:4]
        if target_cents not in choices:
            # the cap dropped the answer; put it back in a random slot
            choices[random.randrange(len(choices))] = target_cents
        random.shuffle(choices)
        self._q = {"answer": target_cents, "choices": choices}
        labels = ["%d. %s" % (i + 1, interval_name(c, self.arabic))
                  for i, c in enumerate(choices)]
        prompt = self._t(
            "Name this interval. Press 1 to {k}, R to repeat.",
            u"سمِّ هذا البُعد. اضغط 1 إلى {k}، وR للإعادة.").format(k=len(choices))
        return {"say": prompt + "  " + "   ".join(labels),
                "play": freqs, "note_seconds": 0.5, "gap": 0.06,
                "choices": [str(c) for c in choices]}

    # -- mode: scale-degree recognition -----------------------------------
    def _q_degree(self):
        maqam = self.context_maqam or random.choice(self._maqams)
        cents = self._degrees_cents(maqam)
        n = len(cents)
        # play the tonic first (reference), then a degree
        target = random.randint(1, n - 1)
        tonic_midi = self.context_tonic_midi
        freqs = [self._freq(tonic_midi, cents[0]),
                 self._freq(tonic_midi, cents[target])]
        # choices: positions in the scale, counted from 0 (the tonic)
        choices = set([target])
        while len(choices) < min(4, n - 1):
            choices.add(random.randint(1, n - 1))
        choices = list(choices)
        random.shuffle(choices)
        self._q = {"answer": target, "choices": choices}
        ordinals = self._ordinals()
        labels = ["%d. %s" % (i + 1, ordinals(c + 1)) for i, c in enumerate(choices)]
        prompt = self._t(
            "After the tonic, which scale degree was that? Press 1 to {k}, R to repeat.",
            u"بعد القرار، أيّ درجة من السلّم كانت؟ اضغط 1 إلى {k}، وR للإعادة.").format(
            k=len(choices))
        return {"say": prompt + "  " + "   ".join(labels),
                "play": freqs, "note_seconds": 0.5, "gap": 0.08,
                "choices": [str(c) for c in choices]}

    def _ordinals(self):
        en = {1: "tonic", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th",
              6: "6th", 7: "7th", 8: "octave"}
        ar = {1: u"القرار", 2: u"الثانية", 3: u"الثالثة", 4: u"الرابعة",
              5: u"الخامسة", 6: u"السادسة", 7: u"السابعة", 8: u"الجواب"}
        d = ar if self.arabic else en
        return lambda i: d.get(i, str(i))

    # -- mode: jins recognition -------------------------------------------
    def _q_jins(self):
        if self._theory is None or not hasattr(self._theory, "_JINS_LIB"):
            # fall back to maqam mode if no jins library
            return self._q_maqam()
        lib = self._theory._JINS_LIB
        names = list(lib.keys())
        target = random.choice(names)
        steps = lib[target][2]
        tonic_midi = self.context_tonic_midi
        freqs = [self._freq(tonic_midi, c) for c in
                 _maq.jins_in_intonation(target, steps, self.intonation)]
        freqs = freqs + freqs[::-1][1:]  # up and down
        choices = self._distractors(names, target, lambda n: lib[n][2]) + [target]
        random.shuffle(choices)
        self._q = {"answer": target, "choices": choices}
        labels = []
        for i, nm in enumerate(choices):
            disp = lib[nm][1] if self.arabic else lib[nm][0]
            labels.append("%d. %s" % (i + 1, disp))
        prompt = self._t(
            "Which jins (tetrachord) is this? Press 1 to {k}, R to repeat.",
            u"أيّ جنس هذا؟ اضغط 1 إلى {k}، وR للإعادة.").format(k=len(choices))
        return {"say": prompt + "  " + "   ".join(labels),
                "play": freqs, "note_seconds": 0.34, "gap": 0.02,
                "choices": self._q["choices"]}

    # -- mode: tuning / intonation ear ------------------------------------
    def _q_tuning(self):
        # Play two notes; one is "in tune" (a plain semitone step), one is bent a
        # quarter tone. The user says which was the quarter-tone (microtonal) one.
        # This trains the maqam ear that Western training ignores.
        root = self.context_tonic_midi + random.randint(-2, 5)
        plain = self._freq(root, 200)         # a whole tone
        # a neutral (3/4) tone: the second of Bayati
        microtonal = self._freq(root, _maq.jins_in_intonation(
            "Bayati", [0, 150], self.intonation)[1])
        first_is_micro = random.random() < 0.5
        if first_is_micro:
            freqs = [self._freq(root, 0), microtonal,
                     self._freq(root, 0), plain]
            answer = 1
        else:
            freqs = [self._freq(root, 0), plain,
                     self._freq(root, 0), microtonal]
            answer = 2
        self._q = {"answer": answer, "choices": [1, 2]}
        prompt = self._t(
            "Two intervals from the same note. Which one used the quarter tone "
            "(the neutral, in-between note) — the first or the second? "
            "Press 1 for the first, 2 for the second, R to repeat.",
            u"بُعدان من النغمة نفسها. أيّهما استعمل ربع النغمة (النغمة المحايدة "
            u"بينهما) — الأوّل أم الثاني؟ اضغط 1 للأوّل، و2 للثاني، وR للإعادة.")
        return {"say": prompt, "play": freqs, "note_seconds": 0.5, "gap": 0.10,
                "choices": ["1", "2"]}

    # -- mode: call and response ------------------------------------------
    def _q_callresponse(self):
        # Play a short phrase of the current maqam; the user must play it back on
        # the keyboard. Scoring is done by the host comparing the played notes to
        # the target, since only the host sees keystrokes. We store the target.
        maqam = self.context_maqam or random.choice(self._maqams)
        cents = self._degrees_cents(maqam)
        n = len(cents)
        # the degree list includes the octave (same pitch class as the tonic); the
        # note-capture maps a played octave back to the tonic, so we keep the motif
        # within the degrees BELOW the octave to avoid that ambiguity and keep it
        # genuinely singable.
        top = max(1, n - 1)  # highest degree index we'll use (excludes the octave)
        length = 3 + min(self.level, 3)  # 4..6 notes
        # a singable little motif: random walk on scale degrees
        degs = [0]
        for _ in range(length - 1):
            step = random.choice([-1, 1, 1, 2])
            nxt = max(0, min(top - 1, degs[-1] + step))
            degs.append(nxt)
        tonic_midi = self.context_tonic_midi
        freqs = [self._freq(tonic_midi, cents[d]) for d in degs]
        self._q = {"answer_degrees": degs, "played": [],
                   "maqam": maqam.get("n")}
        prompt = self._t(
            "Listen, then play it back with the number keys: 1 is the tonic, 8 "
            "the octave. Press R to hear it again, Enter when you are done.",
            u"استمع ثم اعزفه بمفاتيح الأرقام: 1 للقرار و8 للجواب. اضغط R لسماعه "
            u"ثانيةً، وEnter عند الانتهاء.")
        return {"say": prompt, "play": freqs, "note_seconds": 0.36, "gap": 0.02,
                "choices": None}

    # -- answering ---------------------------------------------------------
    def repeat(self):
        """Return the play/say payload to repeat the current question without
        choosing a new one."""
        if not self._q:
            return None
        # rebuild the playable phrase for the stored question
        # (the host kept the freqs from next_question; simplest is to re-derive)
        return None  # host repeats by replaying the freqs it already has

    def answer(self, choice_index):
        """Record an answer for a multiple-choice mode. choice_index is 1-based
        as the user pressed it. Returns (correct, feedback_text). correct is
        None when that number is not one of the choices: nothing is counted and the
        question stays open, so a slip of the finger does not spoil the score."""
        if not self._q or "answer" not in self._q:
            return (None, "")
        choices = self._q["choices"]
        if not 1 <= choice_index <= len(choices):
            return (None, self._t(
                "Choose a number from 1 to {k}.",
                u"اختر رقماً من 1 إلى {k}.").format(k=len(choices)))
        self.asked += 1
        picked = choices[choice_index - 1]
        correct = (picked == self._q["answer"])
        return self._grade(correct, self._answer_label())

    def _answer_label(self):
        a = self._q.get("answer")
        if self.mode == "interval":
            return interval_name(a, self.arabic)
        if self.mode == "jins" and self._theory is not None:
            lib = getattr(self._theory, "_JINS_LIB", {})
            if a in lib:
                return lib[a][1] if self.arabic else lib[a][0]
        if self.mode == "degree":
            return self._ordinals()(a + 1)
        if self.mode == "tuning":
            return self._t("the first" if a == 1 else "the second",
                           u"الأوّل" if a == 1 else u"الثاني")
        return str(a)

    def score_callresponse(self, played_degrees):
        """Grade a call-and-response attempt by comparing degree sequences.
        Returns (correct_bool, feedback_text). Partial credit is given for
        getting the contour right even if not every note matches."""
        if not self._q or "answer_degrees" not in self._q:
            return (False, "")
        self.asked += 1
        target = self._q["answer_degrees"]
        exact = (played_degrees == target)
        if exact:
            return self._grade(True, "")
        # partial: how many positions match, and is the shape (up/down) right?
        matches = sum(1 for a, b in zip(played_degrees, target) if a == b)
        same_len = len(played_degrees) == len(target)
        contour_ok = self._contour(played_degrees) == self._contour(target)
        # count it correct if length matches and most notes are right
        good = same_len and matches >= max(1, len(target) - 1)
        if good:
            fb = self._t("Close enough — well played!",
                         u"قريب بما يكفي — أحسنت العزف!")
            return self._grade(True, "", praise=fb)
        # not correct, but encourage
        parts = []
        if contour_ok:
            parts.append(self._t("the shape was right",
                                 u"كان الشكل صحيحاً"))
        parts.append(self._t("{m} of {n} notes matched".format(
            m=matches, n=len(target)),
            u"تطابقت {m} من {n} نغمات".format(m=matches, n=len(target))))
        fb = self._t("; ", u"، ").join(parts) + "."
        return self._grade(False, "", fb=fb[0].upper() + fb[1:])

    def _contour(self, degs):
        return [(-1 if b < a else (1 if b > a else 0))
                for a, b in zip(degs, degs[1:])]

    def _grade(self, correct, answer_label, praise=None, fb=None):
        if correct:
            self.score += 1
            self.streak += 1
            if self.streak > self.best_streak:
                self.best_streak = self.streak
            # raise difficulty every 4 in a row
            if self.streak and self.streak % 4 == 0 and self.level < 3:
                self.level += 1
            return (True, praise or random.choice(self._praises()))
        else:
            self.streak = 0
            if self.level > 1 and self.asked % 3 == 0:
                self.level = max(1, self.level - 1)
            lead = self._t("Not quite.", u"ليس تماماً.")
            if answer_label:
                lead += " " + self._t(
                    "It was {a}.".format(a=answer_label),
                    u"كان {a}.".format(a=answer_label))
            if fb:
                lead += " " + fb
            return (False, lead)

    def _praises(self):
        if self.arabic:
            return [u"أحسنت!", u"صحيح!", u"ممتاز!", u"رائع!", u"بالضبط!"]
        return ["Correct!", "Well done!", "Exactly!", "Nicely heard!", "Spot on!"]
