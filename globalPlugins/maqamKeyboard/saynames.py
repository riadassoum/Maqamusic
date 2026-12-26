# -*- coding: UTF-8 -*-
"""What maqamat, ajnas, rhythms, instruments and effects are called in the
language NVDA speaks.

Everywhere else in the add-on these things keep one internal name, "Rast" or
"Darbuka": in settings, recordings, projects, comparisons and what is sent to the
audio engine. Only the last step, saying or showing a name, asks this module. So
a project made in Arabic opens in English, and the other way round.

say(name)        the name to speak or show; text it does not know stays as it is
internal(text)   the way back, for something typed in either language
"""

import re

try:
    from . import iqaat, maqamat
except ImportError:             # run on its own, as the tests do
    import iqaat
    import maqamat


def arabic():
    return maqamat._is_arabic()


# Built-in instruments, kits and presets, and the names Maqamusic gives to tracks.
_OWN = {
    "Qanun": u"قانون", "Oud": u"عود", "Buzuq": u"بزق", "Santur": u"سنطور", "Ney": u"ناي",
    "Accordion": u"أكورديون", "Strings": u"وتريات", "Organ": u"أورغ", "Rabab": u"ربابة",
    "Kawala": u"كولة", "Saz": u"ساز", "Mizmar": u"مزمار", "Harmonium": u"هارمونيوم",
    "Cello": u"تشيلو", "Marimba": u"ماريمبا", "Pad": u"خلفية صوتية", "Bell": u"جرس",
    "E-Piano": u"بيانو كهربائي", "Bass": u"باص", "Choir": u"كورال", "Tanbur": u"طنبور",
    "Joza": u"جوزة", "Mandolin": u"ماندولين", "Sitar": u"سيتار", "Clarinet": u"كلارينيت",
    "Trumpet": u"ترومبيت", "Sine Flute": u"فلوت بسيط", "Glass": u"زجاج", "Zurna": u"زورنا",
    "Bowed Pad": u"خلفية بالقوس", "Music Box": u"صندوق موسيقي", "Deep Drone": u"طنين عميق",
    "Percussion Kit": u"طقم إيقاع", "Percussion": u"إيقاع", "Drum kit": u"طقم طبول",
    "Drums": u"طبول", "Violin": u"كمان", "Riqq": u"رقّ", "Darbuka": u"دربكة", "Daff": u"دفّ",
    "Drone": u"طنين", "Voice": u"غناء", "Room": u"غرفة", "Rhythm": u"إيقاعات",
    "Bus": u"مسار تجميع", "Track": u"مسار", "Folder": u"مجلد", "Recording": u"تسجيل",
    "Merged": u"مدموج", "Harmony": u"هارموني", "Layer": u"طبقة",
    "Channel": u"قناة", "Melody": u"لحن", "Harp": u"هارب", "Nylon guitar": u"غيتار نايلون",
    "Acoustic guitar": u"غيتار أكوستيك",
    # maqamat that only occur as names of a combination or a family
    "Huzam": u"هزام", "Iraq": u"عراق", "Husseini": u"حسيني", "Nawa Athar": u"نوا أثر",
    "Zanjaran": u"زنجران", "Ushaq Masri": u"عشاق مصري",
}

# General MIDI, in program order.
_GM = u"""بيانو كبير أكوستيك|بيانو أكوستيك ساطع|بيانو كبير كهربائي|بيانو هونكي تونك|بيانو كهربائي 1
بيانو كهربائي 2|هاربسيكورد|كلافي|سيليستا|غلوكنشبيل|صندوق موسيقي|فيبرافون|ماريمبا|زيلوفون
أجراس أنبوبية|دولسيمر|أورغ درابار|أورغ إيقاعي|أورغ روك|أورغ كنسي|أورغ قصبي|أكورديون|هارمونيكا
أكورديون تانغو|غيتار أكوستيك (نايلون)|غيتار أكوستيك (معدني)|غيتار كهربائي (جاز)
غيتار كهربائي (صافٍ)|غيتار كهربائي (مكتوم)|غيتار أوفردرايف|غيتار ديستورشن|هارمونيك الغيتار
باص أكوستيك|باص كهربائي (بالإصبع)|باص كهربائي (بالريشة)|باص بلا دساتين|باص سلاب 1|باص سلاب 2
باص سنث 1|باص سنث 2|كمان|فيولا|تشيلو|كونترباص|وتريات تريمولو|وتريات منقورة|هارب الأوركسترا
تيمباني|مجموعة وتريات 1|مجموعة وتريات 2|وتريات سنث 1|وتريات سنث 2|كورال آه|أصوات أوه|صوت بشري سنث
ضربة أوركسترا|ترومبيت|ترومبون|توبا|ترومبيت مكتوم|هورن فرنسي|مجموعة نحاسيات|نحاسيات سنث 1
نحاسيات سنث 2|ساكسوفون سوبرانو|ساكسوفون ألتو|ساكسوفون تينور|ساكسوفون باريتون|أوبوا|هورن إنكليزي
باسون|كلارينيت|بيكولو|فلوت|ريكوردر|ناي بان|نفخ في زجاجة|شاكوهاتشي|صفير|أوكارينا|لحن رئيسي 1 (مربّع)
لحن رئيسي 2 (سنّ المنشار)|لحن رئيسي 3 (كاليوبي)|لحن رئيسي 4 (تشيف)|لحن رئيسي 5 (تشارانغ)
لحن رئيسي 6 (صوت بشري)|لحن رئيسي 7 (خامسات)|لحن رئيسي 8 (باص ولحن)|خلفية 1 (عصر جديد)
خلفية 2 (دافئة)|خلفية 3 (متعدّدة الأصوات)|خلفية 4 (كورال)|خلفية 5 (بالقوس)|خلفية 6 (معدنية)
خلفية 7 (هالة)|خلفية 8 (متموّجة)|مؤثر 1 (مطر)|مؤثر 2 (موسيقى أفلام)|مؤثر 3 (كريستال)
مؤثر 4 (أجواء)|مؤثر 5 (سطوع)|مؤثر 6 (عفاريت)|مؤثر 7 (أصداء)|مؤثر 8 (خيال علمي)|سيتار|بانجو
شاميسن|كوتو|كاليمبا|قربة|كمان شعبي|شهناي|جرس رنّان|أغوغو|طبول فولاذية|وودبلوك|طبل تايكو|توم لحني
طبل سنث|صنج معكوس|ضجيج دساتين الغيتار|صوت نفَس|شاطئ البحر|زقزقة عصافير|رنين هاتف|مروحية|تصفيق
طلقة نارية""".replace(u"\n", u"|").split(u"|")

_GM_FAMILIES = {
    "Piano": u"بيانو", "Chromatic Percussion": u"إيقاع منغَّم", "Guitar": u"غيتار",
    "Ensemble": u"مجموعة", "Brass": u"نحاسيات", "Reed": u"آلات قصبية", "Pipe": u"آلات نفخ",
    "Synth Lead": u"لحن رئيسي سنث", "Synth Pad": u"خلفية سنث", "Synth Effects": u"مؤثرات سنث",
    "Ethnic": u"آلات شعبية", "Percussive": u"آلات إيقاعية", "Sound Effects": u"مؤثرات صوتية",
    "Instrument": u"آلة",
}

# What the Percussion Kit says for each key (synth._DRUM_NAMES).
_DRUMS = {
    "kick": u"كيك", "rim": u"حافة", "snare": u"سنير", "hand clap": u"تصفيقة",
    "low tom": u"توم منخفض", "closed hi-hat": u"هاي هات مغلق", "floor tom": u"توم أرضي",
    "open hi-hat": u"هاي هات مفتوح", "mid tom": u"توم متوسط", "high tom": u"توم عالٍ",
    "crash": u"كراش", "ride": u"رايد", "china": u"تشاينا", "ride bell": u"جرس الرايد",
    "tambourine": u"رقّ", "splash": u"سبلاش", "cowbell": u"جرس البقر",
    "high bongo": u"بونغو عالٍ", "low bongo": u"بونغو منخفض", "conga": u"كونغا",
    "cabasa": u"كاباسا", "maracas": u"ماراكاس", "claves": u"كلافيس", "woodblock": u"وودبلوك",
    "triangle": u"مثلّث", "shaker": u"شيكر", "finger cymbal": u"صاجات",
    "electronic click": u"نقرة إلكترونية", "slap": u"صفعة", "scratch push": u"سكراتش دفع",
    "scratch pull": u"سكراتش سحب", "sticks": u"عصوان", "square click": u"نقرة مربّعة",
    "metronome click": u"نقرة الميترونوم", "metronome bell": u"جرس الميترونوم",
    "pedal hi-hat": u"هاي هات بالدوّاسة", "vibraslap": u"فيبراسلاب",
    "high timbale": u"تيمبال عالٍ", "low timbale": u"تيمبال منخفض", "high agogo": u"أغوغو عالٍ",
    "low agogo": u"أغوغو منخفض", "short whistle": u"صفّارة قصيرة",
    "long whistle": u"صفّارة طويلة", "short guiro": u"غويرو قصير", "long guiro": u"غويرو طويل",
    "mute cuica": u"كويكا مكتومة", "open cuica": u"كويكا مفتوحة", "mute triangle": u"مثلّث مكتوم",
    "jingle bell": u"جلاجل", "bell tree": u"شجرة أجراس", "castanets": u"صنوج إسبانية",
    "mute surdo": u"سوردو مكتوم", "open surdo": u"سوردو مفتوح", "bell": u"جرس",
    "high metal": u"معدن عالٍ", "cymbal": u"صنج", "drum": u"طبل",
}

# The effects of the live keyboard and their ready-made racks (fx.py).
_EFFECTS = {
    "Noise gate": u"بوّابة الضجيج", "Equaliser": u"معادل الصوت", "Compressor": u"ضاغط",
    "Saturation": u"تشبيع", "Phaser": u"فيزر", "Chorus / flanger": u"كورس وفلانجر",
    "Delay": u"صدى", "Tremolo": u"تريمولو", "Auto-pan": u"بانوراما متحرّكة",
    "Stereo width": u"اتّساع الاستريو", "Limiter": u"محدِّد",
    "Warm oud": u"عود دافئ", "Breathy ney": u"ناي بنفَس مسموع", "Big qanun": u"قانون رحب",
    "Takht ensemble": u"تخت كامل", "Tight percussion": u"إيقاع محكم", "Old radio": u"راديو قديم",
    "Cassette": u"كاسيت", "Cavern": u"كهف", "Psychedelic": u"سايكدلي",
    "Master polish": u"لمسة أخيرة للمزيج",
}

# Presets, parameters and values of the studio's built-in plug-ins. They are the
# engine's own words, so this table is only asked about built-in plug-ins.
_PLUGIN = {
    # presets
    "Bright qanun": u"قانون ساطع", "Classic": u"كلاسيكي", "Clear tone": u"نغمة صافية",
    "Deep jet": u"نفّاثة عميقة", "Deep space": u"فضاء عميق", "Dotted eighth": u"ثُمن منقوط",
    "Fast shimmer": u"تلألؤ سريع", "Fifth above, mixed": u"خامسة إلى أعلى، ممزوجة",
    "Flat": u"مستوٍ", "Four": u"أربعة", "Gentle": u"لطيف", "Glue for the mix": u"تماسك المزيج",
    "Hall": u"قاعة", "Hollow": u"أجوف", "Louder": u"أعلى صوتاً", "Loudness": u"الجهارة",
    "Mosque": u"مسجد", "Much louder": u"أعلى صوتاً بكثير", "Neutral": u"محايد",
    "No change": u"بلا تغيير", "Octave down": u"أوكتاف إلى أسفل", "Old tape": u"شريط قديم",
    "Only the reverb, for a send": u"الترديد وحده، لمسار إرسال",
    "Oud and plucked strings": u"عود وأوتار منقورة", "Percussion punch": u"إيقاع بارز",
    "Ping pong": u"بينغ بونغ", "Ping pong quarters": u"بينغ بونغ أرباع", "Plate": u"صفيحة",
    "Plucked synth": u"سنث منقور", "Quarter tone down": u"ربع نغمة إلى أسفل",
    "Quarter tone up": u"ربع نغمة إلى أعلى", "Recorded violin": u"كمان مسجَّل", "Reed": u"قصبة",
    "Remove rumble": u"إزالة الدمدمة", "Room noise behind a voice": u"ضجيج غرفة خلف الصوت",
    "Safety only": u"للأمان فقط", "Slapback": u"صدى مرتدّ قصير", "Slow sweep": u"تموّج بطيء",
    "Small room": u"غرفة صغيرة", "Studio": u"استوديو", "Tape": u"شريط",
    "Tape wobble": u"ترنّح الشريط", "Telephone": u"هاتف", "Tube edge": u"حدّة الصمّام",
    "Violin section": u"مجموعة كمانات", "Vocal": u"غناء", "Vocal clarity": u"وضوح الغناء",
    "Warm lead": u"لحن رئيسي دافئ", "Warm tape": u"شريط دافئ", "Warmth": u"دفء",
    "Wide": u"واسع", "Wide ensemble": u"مجموعة واسعة", "Vibrant": u"نابض",
    "Analog synthesizer": u"سنثسايزر", "Stereo tools": u"أداة الاستريو", "Mono": u"أحادي",
    "Swapped": u"القناتان متبادلتان",
    # parameters and their groups
    "Analog drift": u"انجراف تناظري", "Attack": u"البدء", "Attack time": u"زمن البدء",
    "Automatic makeup": u"تعويض تلقائي للمستوى", "Balance": u"التوازن",
    "Bass decay": u"خفوت الجهير", "Body": u"الصندوق", "Body resonance": u"رنين الصندوق",
    "Body size": u"حجم الصندوق", "Breath noise": u"صوت النفَس", "Brightness": u"السطوع",
    "Ceiling": u"السقف", "Centre frequency": u"التردّد الأوسط", "Cents": u"السنتات",
    "Channels": u"القنوات", "Character": u"الطابع",
    "Damping time after release": u"زمن الإخماد بعد الرفع", "Decay": u"الخفوت",
    "Decay time": u"زمن الخفوت", "Delay time": u"زمن التأخير", "Depth": u"العمق",
    "Detector": u"الكاشف", "Detune": u"فرق الدوزنة",
    "Detune between strings": u"فرق الدوزنة بين الأوتار", "Deviation": u"الانحراف",
    "Distortion": u"التشويه", "Drive": u"الدفع", "Drum": u"الطبل",
    "Duck under the side chain": u"الانخفاض تحت التحكّم الجانبي", "Dynamics": u"الديناميكا",
    "EQ": u"المعادل", "Envelope": u"الغلاف", "Feedback": u"التغذية الراجعة",
    "Filter": u"المرشِّح", "Filter attack": u"بدء المرشِّح",
    "Filter cutoff": u"تردّد قطع المرشِّح", "Filter decay": u"خفوت المرشِّح",
    "Filter envelope": u"غلاف المرشِّح", "Filter follows key": u"المرشِّح يتبع النغمة",
    "Filter sustain": u"ثبات المرشِّح", "Fine tuning": u"الدوزنة الدقيقة",
    "Follow the tempo": u"اتّباع السرعة", "Frequency": u"التردّد", "Gain": u"الكسب",
    "Glide": u"الانزلاق", "High cut": u"قطع الحادّ", "High cut frequency": u"تردّد قطع الحادّ",
    "High cut slope": u"انحدار قطع الحادّ", "High damping": u"إخماد الحادّ",
    "High mid": u"الوسط العالي", "High mid frequency": u"تردّد الوسط العالي",
    "High mid gain": u"كسب الوسط العالي", "High mid width Q": u"عرض الوسط العالي Q",
    "High shelf": u"رفّ الحادّ", "High shelf frequency": u"تردّد رفّ الحادّ",
    "High shelf gain": u"كسب رفّ الحادّ", "Hold": u"الإبقاء",
    "Hysteresis": u"فرق الفتح والإغلاق", "Input gain": u"كسب الدخل", "Instrument": u"الآلة",
    "Invert left": u"قلب طور اليسار", "Invert right": u"قلب طور اليمين",
    "Jingle level": u"مستوى الصنوج", "Knee": u"نعومة الانعطاف", "Loop": u"التكرار",
    "Low cut": u"قطع المنخفض", "Low cut frequency": u"تردّد قطع المنخفض",
    "Low cut slope": u"انحدار قطع المنخفض", "Low mid": u"الوسط المنخفض",
    "Low mid frequency": u"تردّد الوسط المنخفض", "Low mid gain": u"كسب الوسط المنخفض",
    "Low mid width Q": u"عرض الوسط المنخفض Q", "Low shelf": u"رفّ المنخفض",
    "Low shelf frequency": u"تردّد رفّ المنخفض", "Low shelf gain": u"كسب رفّ المنخفض",
    "Makeup gain": u"تعويض المستوى", "Mid": u"الوسط", "Mid frequency": u"تردّد الوسط",
    "Mid gain": u"كسب الوسط", "Mid width Q": u"عرض الوسط Q", "Mix": u"المزج",
    "Mode": u"الوضع", "Modulation": u"التضمين", "Mono below": u"أحادي تحت",
    "Movement": u"الحركة", "Mute while tuning": u"الكتم أثناء الدوزنة", "Note": u"النغمة",
    "Note length": u"طول النغمة", "Original key": u"المفتاح الأصلي",
    "Oscillator 1 wave": u"موجة المذبذب 1", "Oscillator 2 level": u"مستوى المذبذب 2",
    "Oscillator 2 semitones": u"أنصاف نغمات المذبذب 2", "Oscillator 2 wave": u"موجة المذبذب 2",
    "Oscillators": u"المذبذبات", "Output gain": u"كسب الخرج", "Pitch": u"الطبقة الصوتية",
    "Pitch shift": u"تغيير الطبقة الصوتية", "Play": u"العزف", "Plectrum": u"الريشة",
    "Plectrum click": u"نقرة الريشة", "Plectrum hardness": u"صلابة الريشة",
    "Plucking position": u"موضع النقر", "Pre-delay": u"التأخير المسبق",
    "Pulse width": u"عرض النبضة", "Ratio": u"النسبة", "Reading": u"القراءة",
    "Reduction": u"مقدار الخفض", "Reference A": u"تردّد لا المرجعي", "Release": u"الإفلات",
    "Release time": u"زمن الإفلات", "Resonance": u"الرنين",
    "Ring of the upper register": u"رنين الطبقة العليا", "Ring time": u"زمن الرنين",
    "Room size": u"حجم الغرفة", "Semitones": u"أنصاف النغمات",
    "Side chain": u"التحكّم الجانبي", "Side chain low cut": u"قطع المنخفض في التحكّم الجانبي",
    "Skin bridge": u"جسر الجلد", "Slap level": u"مستوى الصفعة", "Sound source": u"مصدر الصوت",
    "Space": u"الفضاء", "Speed": u"السرعة", "Stages": u"المراحل", "Stereo": u"الاستريو",
    "Stereo spread": u"انتشار الاستريو", "Strings": u"الأوتار",
    "Strings per note": u"عدد الأوتار لكل نغمة", "Sustain": u"الثبات", "Threshold": u"العتبة",
    "Tone": u"اللون", "Tremolo depth": u"عمق التريمولو", "Tuning": u"الدوزنة",
    "Velocity response": u"الاستجابة للشدّة", "Vibrato": u"الفيبراتو",
    "Vibrato delay": u"تأخّر الفيبراتو", "Vibrato depth": u"عمق الفيبراتو",
    "Vibrato speed": u"سرعة الفيبراتو", "Voices": u"الأصوات", "Volume": u"المستوى",
    "Width": u"الاتّساع", "Wooden body": u"الصندوق الخشبي",
    # choices
    "Average": u"المتوسط", "Peak": u"الذروة", "Fold": u"طيّ", "Left only": u"اليسار فقط",
    "Right only": u"اليمين فقط", "Side only": u"الجانبان فقط",
    "Loop until released": u"تكرار حتى الرفع", "Once": u"مرّة واحدة", "Whole file": u"الملف كله",
    "One": u"واحد", "Two": u"اثنان", "Three": u"ثلاثة", "Pulse": u"نبضة",
    "Saw": u"سنّ المنشار", "Sine": u"جيبية", "Soft": u"ناعم", "Standard": u"قياسي",
    "Transistor": u"ترانزستور", "Tube": u"صمّام", "Triangle": u"مثلّثة", "Square": u"مربّعة",
    "Noise": u"ضجيج", "On": u"مفعّل", "Off": u"متوقف", "None": u"لا شيء", "Yes": u"نعم",
    "No": u"لا", "Auto": u"تلقائي",
}

_UNITS = (("Hz", u"هرتز"), ("kHz", u"كيلوهرتز"), ("dB", u"ديسيبل"), ("ms", u"ملّي ثانية"),
          ("s", u"ثانية"), ("cents", u"سنت"), ("semitones", u"من أنصاف النغمات"),
          ("octaves", u"أوكتاف"), ("times", u"مرّات"), ("to 1", u"إلى 1"))


def _gm_names():
    try:
        from . import mqm
    except ImportError:
        import mqm
    return dict(zip(mqm.GM_NAMES, _GM))


def _table():
    """{lower-case internal name: Arabic}; what comes later wins."""
    out = {}
    for part in (_DRUMS, _GM_FAMILIES, _gm_names(), _EFFECTS, _OWN,
                 {i["n"]: i["ar"] for i in iqaat.IQAAT}, maqamat.JINS_AR,
                 {m["n"]: m["ar"] for m in maqamat.MAQAMS}):
        out.update((k.lower(), v) for k, v in part.items())
    return out


_cache = {}


def _tables(plugin):
    """(internal to Arabic, Arabic to internal)"""
    if plugin not in _cache:
        there = _table()
        if plugin:
            there.update((k.lower(), v) for k, v in _PLUGIN.items())
        back = {}
        for k, v in there.items():
            if v not in back or k in _spelt():      # "Sikah" before "SikahTri"
                back[v] = k
        _cache[plugin] = there, back
    return _cache[plugin]


_NUMBERED = re.compile(r"^(.*\S)( \d+)$")


def say(name, plugin=False):
    """The name to speak or show. plugin: a word of a built-in plug-in."""
    if not name or not arabic():
        return name
    table = _tables(plugin)[0]
    if name.lower() in table:
        return table[name.lower()]
    if " / " in name:           # two ajnas that make no maqam of their own
        return " / ".join(say(x, plugin) for x in name.split(" / "))
    m = _NUMBERED.match(name)   # a number tells two of one name apart
    if m and m.group(1).lower() in table:
        return table[m.group(1).lower()] + m.group(2)
    return name


def _spelt():
    """{lower-case: as it is written inside}"""
    if "spelt" not in _cache:
        out = {}
        for part in (_DRUMS, _GM_FAMILIES, _gm_names(), _EFFECTS, _PLUGIN, _OWN):
            out.update((k.lower(), k) for k in part)
        for part in (iqaat.IQAAT, maqamat.MAQAMS):
            out.update((x["n"].lower(), x["n"]) for x in part)
        _cache["spelt"] = out
    return _cache["spelt"]


def internal(text, plugin=False):
    """The internal name of something typed or shown in either language."""
    text = (text or "").strip()
    found = _tables(plugin)[1].get(text, text.lower())
    return _spelt().get(found, text)


def matches(words, *texts):
    """Do all the words occur, in the texts as they are or as they are said?"""
    everything = " ".join(t + " " + say(t) + " " + say(t, True) for t in texts if t).lower()
    return all(w in everything for w in words)


# ---- parameter values of built-in plug-ins ----
def value(text):
    """"400 Hz" as it is spoken."""
    said = say(text, plugin=True)
    if said != text or not arabic():
        return said
    m = re.match(r"^([-+]?[\d.]+) (.+)$", text)
    unit = m and dict(_UNITS).get(m.group(2))
    return "%s %s" % (m.group(1), unit) if unit else text


def raw_value(text):
    """What value() says, or a name in either language, as the engine reads it."""
    text = text.strip()
    for unit, said in sorted(_UNITS, key=lambda u: -len(u[1])):
        if text.endswith(said):
            return text[:-len(said)].strip() + " " + unit
    return internal(text, plugin=True)


# ---- note names ----
_NOTE = re.compile(r"^([A-G])([#b]?)(-?\d+)?((?: half-| )(?:flat|sharp))?$")
_LETTERS = {"C": u"دو", "D": u"ري", "E": u"مي", "F": u"فا", "G": u"صول", "A": u"لا", "B": u"سي"}
_SIGNS = {"#": u" دييز", "b": u" بيمول", " flat": u" بيمول", " sharp": u" دييز",
          " half-flat": u" نصف بيمول", " half-sharp": u" نصف دييز"}


def note(name):
    """"Bb", "F#3" or "E3 half-flat" the Arab way, with the octave at the end."""
    m = _NOTE.match(name or "") if arabic() else None
    if m is None:
        return name
    letter, sign, octave, quarter = m.groups()
    return (_LETTERS[letter] + _SIGNS.get(sign, "") + _SIGNS.get(quarter, "")
            + (" " + octave if octave else ""))


# ---- the character of a maqam (maqamat.MAQAM_INFO) ----
_MOODS = {
    "Rast":
        u"وقور رصين معتزّ بنفسه؛ حجر الأساس بين المقامات",
    "Bayati":
        u"دافئ حنون، كثير الحضور في الغناء الشعبي والإنشاد",
    "Hijaz":
        u"يستحضر الصحراء؛ شوق وروحانية",
    "Saba":
        u"حزن عميق موجع، وثالثته ضيّقة ضيقاً لا نظير له",
    "Kurd":
        u"شجيّ رقيق، بسيط وعصريّ الوقع",
    "Nahawand":
        u"قريب من السلّم الصغير الغربي؛ رومانسي وعاطفي",
    "Ajam":
        u"قريب من السلّم الكبير الغربي؛ مشرق رحب مهيب",
    "Sikah":
        u"ليّن متأمّل، يستقرّ على ربع نغمة",
    "Huzam":
        u"متّقد العاطفة مع مسحة حزن، من عائلة السيكاه",
    "Iraq":
        u"من عائلة السيكاه؛ يستقرّ على ربع نغمة، رزين متأمّل",
    "Suznak":
        u"راست يزيده الحجاز في أعلاه شوقاً",
    "Nikriz":
        u"غامض متوتّر، فيه بُعد زائد",
    "Athar Kurd":
        u"دراميّ غريب اللون، رابعته مرفوعة",
    "Hijazkar":
        u"متناظر فخم، حجاز في نصفيه",
    "Bayati Shuri":
        u"بياتي ينقلب حجازاً في أعلاه؛ مركّب معبّر",
    "Farahfaza":
        u"لون رقيق من السلّم الصغير، قريب من النهاوند",
    "Mahur":
        u"راست بسابعة طبيعية؛ مشرق حيويّ يُظهر براعة العازف",
    "Awj Ara":
        u"سلّم الحجازكار مصوَّراً على سي نصف بيمول؛ راقٍ هابط السير",
    "Shawq Afza":
        u"نصفه السفلي كبير وأعلاه حجاز؛ واسمه يعني ازدياد الشوق",
    "Lami":
        u"مقام رقيق من عائلة الكرد",
    "Saba Zamzam":
        u"قريب من الصبا، أشدّ إشراقاً وأقل قسوة",
    "Bayati Husseini":
        u"بياتي مكرّر على الخامسة؛ لون الحسيني المعروف، نبيل مطمئنّ",
    "Nayruz":
        u"راست في أسفله وبياتي فوق الخامسة؛ ظلّ رقيق ريفيّ من الراست",
    "Yakah":
        u"صورة قديمة من النيروز على صول القرار، راست في أسفله وبياتي في أعلاه؛ رزين راسخ رنّان",
    "Awj Iraq":
        u"سيكاه على سي نصف بيمول وحجاز في أعلاه، يبدأ من الجواب؛ شجيّ باحث",
    "Shadd Araban":
        u"حجاز مضاعف من اليكاه (صول القرار)؛ احتفاليّ صارم",
    "Suzidil":
        u"تناظر الحجازكار (حجاز على القرار وعلى الخامسة) من نغمة لا؛ مزخرف متوتّر",
    "Hijazkar Kurd":
        u"كرد ينزل من لون حجازكار حول الجواب؛ قاتم دراميّ",
    "Bastanigar":
        u"سيكاه في أسفله ولون صبا في أعلاه؛ حزين منطوٍ على نفسه",
    "Rahat al-Arwah":
        u"هزام على سي نصف بيمول؛ حنون مُواسٍ، كما يدلّ اسمه",
}


def mood(name):
    """(family, character) of a maqam to speak, or None."""
    info = maqamat.MAQAM_INFO.get(name)
    if not info:
        return None
    return say(info[0]), (_MOODS.get(name) or info[1]) if arabic() else info[1]
