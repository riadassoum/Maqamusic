# -*- coding: UTF-8 -*-
"""Arabic for the sentences that come from below: from parts that run without
NVDA (file readers, the plug-in helpers) and so cannot use its translations, and
for the texts about where to get free sounds. They stay English inside, where the
code looks at them; reason() and page() are asked just before they are said."""

import re

try:
    from . import saynames
except ImportError:
    import saynames

# English, with %s for what varies, and Arabic with {0}, {1} in its place.
_SENTENCES = [
    # opening sound files
    ("no regions found in SFZ", u"لا مناطق في ملف SFZ"),
    ("could not read SFZ: %s", u"تعذّرت قراءة ملف SFZ: {0}"),
    ("no playable regions (samples missing or unreadable)",
     u"لا مناطق قابلة للعزف (العيّنات مفقودة أو تتعذّر قراءتها)"),
    ("could not parse .dspreset XML: %s", u"تعذّر فهم ملف dspreset: {0}"),
    ("no playable samples found in .dspreset", u"لا عيّنات قابلة للعزف في ملف dspreset"),
    ("not an SF2 file", u"هذا ليس ملف SF2"),
    ("SF2 missing sample or preset data (maybe compressed sf3?)",
     u"تنقص ملف SF2 عيّنات أو إعدادات (لعلّه ملف sf3 مضغوط)"),
    ("not a MIDI file (no MThd header)", u"هذا ليس ملف MIDI"),
    ("the MIDI header is cut off", u"ترويسة ملف MIDI مقطوعة"),
    ("The audio file appears to be empty.", u"يبدو أن الملف الصوتي فارغ."),
    ("[Errno 2] No such file or directory: %s", u"الملف غير موجود: {0}"),
    ("[Errno 13] Permission denied: %s", u"لا إذن بالوصول إلى {0}"),
    # the sound output
    ("no audio (not Windows)", u"لا خرج صوتياً"), ("no sound output", u"لا خرج صوتياً"),
    ("no sound device is available (code %s)", u"لا جهاز صوت متاح (الرمز {0})"),
    ("FluidSynth has no sound output", u"لا خرج صوتياً لـFluidSynth"),
    ("FluidSynth did not start", u"لم يبدأ FluidSynth"),
    ("FluidSynth stopped rendering", u"توقف FluidSynth عن العمل"),
    ("FluidSynth engine: %s", u"محرّك FluidSynth: {0}"),
    ("starting FluidSynth: %s", u"عند بدء FluidSynth: {0}"),
    ("This build of Maqamusic needs 64-bit NVDA (2026.1 or later).",
     u"تحتاج هذه النسخة من مقاميوزيك إلى NVDA بنظام 64 بت (2026.1 أو أحدث)."),
    ("libfluidsynth-3.dll was not found", u"الملف libfluidsynth-3.dll غير موجود"),
    ("could not create FluidSynth settings", u"تعذّر إنشاء إعدادات FluidSynth"),
    ("could not create the FluidSynth synth", u"تعذّر إنشاء مولّد الصوت في FluidSynth"),
    ("soundfont not found: %s", u"ملف الساوندفونت غير موجود: {0}"),
    ("FluidSynth could not load %s", u"لم يستطع FluidSynth تحميل {0}"),
    ("FluidSynth is not running: %s", u"FluidSynth لا يعمل: {0}"), ("not started", u"لم يبدأ"),
    ("FluidSynth engine unavailable: %s", u"محرّك FluidSynth غير متاح: {0}"),
    ("SoundFont playback is running through FluidSynth (stable looping, instant master volume).",
     u"يُعزف الساوندفونت عبر FluidSynth (تكرار ثابت للعيّنات، واستجابة فورية لمستوى الصوت)."),
    # the plug-in helpers
    ("the audio helper is not running", u"برنامج الصوت المساعد لا يعمل"),
    ("the audio helper is busy with another plug-in", u"برنامج الصوت المساعد مشغول بملحق آخر"),
    ("the audio helper stopped responding and was shut down",
     u"لم يعد برنامج الصوت المساعد يستجيب فأُغلق"),
    ("audio helper script is missing", u"برنامج الصوت المساعد مفقود"),
    ("could not start the audio helper: %s", u"تعذّر بدء برنامج الصوت المساعد: {0}"),
    ("the audio helper did not respond", u"لم يستجب برنامج الصوت المساعد"),
    ("the audio helper stopped", u"توقف برنامج الصوت المساعد"),
    ("BASS was not found", u"مكتبة BASS غير موجودة"),
    ("bass.dll not found. Looked in: %s", u"الملف bass.dll غير موجود. مواضع البحث: {0}"),
    ("BASS_Init failed (code %s)", u"تعذّر بدء BASS (الرمز {0})"),
    ("initialising BASS: %s", u"عند بدء BASS: {0}"),
    ("BASS_VST unavailable", u"مكتبة BASS_VST غير متاحة"),
    ("BASS_VST is not available", u"مكتبة BASS_VST غير متاحة"),
    ("not found", u"غير موجود"), ("plug-in not found: %s", u"الملحق غير موجود: {0}"),
    ("no such instrument", u"لم تعد هذه الآلة محمَّلة"),
    ("this sound belongs to another instrument", u"هذا الصوت لآلة أخرى"),
    ("the plug-in refused the sound", u"رفض الملحق هذا الصوت"),
    ("effect not found", u"المؤثر غير موجود"), ("load an instrument first", u"حمّل آلة أولاً"),
    ("could not create reverb (code %s)", u"تعذّر إنشاء الترديد (الرمز {0})"),
    ("the audio engine did not answer in time", u"لم يستجب محرّك الصوت في الوقت المناسب"),
    ("no plug-in was found in it", u"لا ملحق فيه"),
    ("this sound was saved by the other plug-in helper", u"حفظ هذا الصوت برنامج مساعد آخر"),
    ("Windows could not open the file; it may need another file that is not installed (code %s)",
     u"لم يستطع ويندوز فتح الملف؛ لعلّه يحتاج إلى ملف آخر غير مثبَّت (الرمز {0})"),
    ("it is not a VST2 plug-in that this helper can use (code %s)",
     u"ليس ملحق VST2 يمكن استعماله هنا (الرمز {0})"),
    ("it is an effect, not an instrument (code %s)", u"هو مؤثر لا آلة (الرمز {0})"),
    ("the plug-in would not load (code %s)", u"لم يقبل الملحق التحميل (الرمز {0})"),
    ("Native plug-in support is not running.", u"دعم الملحقات لا يعمل."),
    ("Native plug-in support is not available: %s", u"دعم الملحقات غير متاح: {0}"),
    ("unknown reason", u"السبب غير معروف"),
    # the audio engine; it speaks only English
    ("A looped clip holds too many notes; its end is left out.",
     u"في مقطع متكرّر نغمات أكثر مما ينبغي؛ أُسقط آخره."),
    ("A plug-in has not answered for 30 seconds. Some plug-ins hang in off-line mode; try again "
     "with offline set to false.", u"لم يستجب أحد الملحقات منذ 30 ثانية."),
    ("A recording is running.", u"التسجيل جارٍ."),
    ("A render is running.", u"يجري الآن تحويل إلى ملف صوتي."),
    ("A scan is already running.", u"البحث عن الملحقات جارٍ أصلاً."),
    ("FluidSynth could not be loaded (error %s", u"تعذّر تحميل FluidSynth (الخطأ {0}"),
    ("FluidSynth could not be loaded.", u"تعذّر تحميل FluidSynth."),
    ("FluidSynth could not load %s.", u"لم يستطع FluidSynth تحميل {0}."),
    ("FluidSynth did not start.", u"لم يبدأ FluidSynth."),
    ("No audio device is open.", u"لا جهاز صوت مفتوح."),
    ("No recording device is open, so audio tracks cannot record.",
     u"لا جهاز تسجيل مفتوح، فلا يمكن للمسارات الصوتية أن تسجّل."),
    ("No track is armed for recording.", u"لا مسار مهيّأ للتسجيل."),
    ("The SFZ file could not be opened: %s", u"تعذّر فتح ملف SFZ: {0}"),
    ("The SFZ file has no region that can be played: %s",
     u"لا منطقة قابلة للعزف في ملف SFZ: {0}"),
    ("The SoundFont could not be opened: %s", u"تعذّر فتح ملف الساوندفونت: {0}"),
    ("The audio device could not be opened: %s", u"تعذّر فتح جهاز الصوت: {0}"),
    ("The audio device did not start: %s", u"لم يبدأ جهاز الصوت: {0}"),
    ("The audio devices could not be listed.", u"تعذّر سرد أجهزة الصوت."),
    ("The audio system could not be started: %s", u"تعذّر بدء نظام الصوت: {0}"),
    ("The engine is too busy to take this command.", u"محرّك الصوت مشغول ولا يستطيع قبول هذا الأمر."),
    ("The file could not be created: %s", u"تعذّر إنشاء الملف: {0}"),
    ("The file could not be opened: %s", u"تعذّر فتح الملف: {0}"),
    ("The file could not be written. The disk may be full: %s",
     u"تعذّرت كتابة الملف. لعلّ القرص ممتلئ: {0}"),
    ("The file is not a readable WAV, AIFF, FLAC or MP3 file: %s",
     u"هذا ليس ملف WAV أو AIFF أو FLAC أو MP3 صالحاً للقراءة: {0}"),
    ("The finished file could not be put in place; it may be open in another program: %s",
     u"تعذّر وضع الملف الناتج في مكانه؛ لعلّه مفتوح في برنامج آخر: {0}"),
    ("The input device has more than 16 channels.", u"لجهاز الدخل أكثر من 16 قناة."),
    ("The input device is not connected: %s", u"جهاز الدخل غير موصول: {0}"),
    ("The output device is not connected: %s", u"جهاز الخرج غير موصول: {0}"),
    ("The instrument is too big for the memory.", u"الآلة أكبر من أن تسعها الذاكرة."),
    ("The plug-in could not be loaded.", u"تعذّر تحميل الملحق."),
    ("The plug-in refused to start.", u"رفض الملحق أن يبدأ."),
    ("The position cannot change while recording.", u"لا يمكن تغيير الموضع أثناء التسجيل."),
    ("The recording folder could not be created: %s", u"تعذّر إنشاء مجلد التسجيل: {0}"),
    ("The recordings of the violin are damaged.", u"تسجيلات الكمان تالفة."),
    ("The recordings of the violin are missing.", u"تسجيلات الكمان مفقودة."),
    ("The render has no length.", u"ليس لما تريد تحويله طول."),
    ("The render was cancelled.", u"أُلغي التحويل."),
    ("The sample is empty: %s", u"العيّنة فارغة: {0}"),
    ("The samples could not be read: %s", u"تعذّرت قراءة العيّنات: {0}"),
    ("The samples of this sound are not loaded.", u"عيّنات هذا الصوت غير محمَّلة."),
    ("The saved settings of %s could not be restored.", u"تعذّرت استعادة الضبط المحفوظ لـ{0}."),
    ("The window of %s could not be opened.", u"تعذّر فتح نافذة {0}."),
    ("The scan could not be started.", u"تعذّر بدء البحث عن الملحقات."),
    ("The stretched sound could not be written; the disk may be full.",
     u"تعذّرت كتابة الصوت الممدود؛ لعلّ القرص ممتلئ."),
    ("The value was not understood: %s", u"قيمة غير مفهومة: {0}"),
    ("The output of %s would run in a circle; it goes to the master instead.",
     u"خرج {0} يدور في حلقة مغلقة؛ فحُوِّل إلى المسار الرئيسي."),
    ("A send of %s goes to a track that does not exist and is left out.",
     u"أُهمل إرسال من {0} إلى مسار غير موجود."),
    ("A send of %s to %s would run in a circle and is left out.",
     u"أُهمل إرسال من {0} إلى {1} لأنه يدور في حلقة مغلقة."),
    ("A clip of %s could not be stretched: %s", u"تعذّر مدّ مقطع من {0}: {1}"),
    ("The engine cannot write the format %s.", u"لا يستطيع المحرّك كتابة الصيغة {0}."),
    ("There is not enough memory for this.", u"لا ذاكرة كافية لذلك."),
    ("There is nothing to render: no mix and no known stem.", u"لا شيء لتحويله."),
    ("This build cannot scan for plug-ins.", u"لا تستطيع هذه النسخة البحث عن الملحقات."),
    ("This engine was built without support for %s plug-ins.", u"لا يدعم هذا المحرّك ملحقات {0}."),
    ("This is not a SoundFont 2 file that can be played: %s",
     u"هذا ليس ملف ساوندفونت 2 يمكن عزفه: {0}"),
    ("Unexpected error: %s", u"خطأ غير متوقع: {0}"),
    ("Windows could not load the file, error %s", u"لم يستطع ويندوز تحميل الملف، الخطأ {0}"),
    ("it did not answer in time", u"لم يستجب في الوقت المناسب"),
    ("it crashed while being checked", u"انهار أثناء الفحص"),
    ("the plug-in crashed while starting", u"انهار الملحق عند بدئه"),
    # the layer editor's text format
    ("line %s: a track line looks like [track \"Name\" program=0]",
     u"السطر {0}: يُكتب سطر المسار هكذا: [track \"Name\" program=0]"),
    ("line %s: note before any [track] header", u"السطر {0}: نغمة قبل أيّ سطر [track]"),
    ("line %s: bad %s directive: %s", u"السطر {0}: خطأ في التوجيه {1}: {2}"),
    ("line %s: bad track field '%s'", u"السطر {0}: خطأ في حقل المسار '{1}'"),
    ("line %s: a note needs at least start, duration and pitch",
     u"السطر {0}: لا بدّ للنغمة من بداية ومدّة واسم على الأقل"),
    ("line %s: start and duration must be whole numbers (ticks)",
     u"السطر {0}: يجب أن تكون البداية والمدّة عددين صحيحين (بوحدات تِك)"),
    ("line %s: a note can't start before 0", u"السطر {0}: لا يمكن أن تبدأ نغمة قبل الصفر"),
    ("line %s: bad cents value '%s'", u"السطر {0}: قيمة cents غير صحيحة '{1}'"),
    ("line %s: bad channel '%s'", u"السطر {0}: قناة غير صحيحة '{1}'"),
    ("line %s: pitch %s out of range 0-127", u"السطر {0}: النغمة {1} خارج المدى من 0 إلى 127"),
    ("line %s: don't understand pitch '%s'", u"السطر {0}: نغمة غير مفهومة '{1}'"),
    ("no track found in this layer", u"لا مسار في نصّ هذه الطبقة"),
    # installing libraries and plug-ins
    ("That folder does not exist.", u"هذا المجلد غير موجود."),
    ("Could not create the add-on's native folder.", u"تعذّر إنشاء مجلد native في الإضافة."),
    ("Nothing was installed. %s", u"لم يُثبَّت شيء. {0}"),
    ("No FluidSynth or BASS DLLs were found in that folder. Make sure you extracted the "
     "downloaded archive first.",
     u"لا ملفات DLL لـFluidSynth أو BASS في هذا المجلد. تأكّد من أنك فككت ضغط الملف المنزَّل أولاً."),
    ("Nothing to install was found in your Downloads folder. Download the files first, or "
     "choose the folder yourself.",
     u"لا شيء قابلاً للتثبيت في مجلد التنزيلات. نزّل الملفات أولاً، أو اختر المجلد بنفسك."),
    ("No plug-ins (.dll, .vst3 or .clap) were found in that folder.",
     u"لا ملحقات (dll أو vst3 أو clap) في هذا المجلد."),
    ("Native audio libraries:", u"مكتبات الصوت الأصلية:"),
    ("FluidSynth: installed (%s).", u"FluidSynth: مثبَّت ({0})."),
    ("FluidSynth: not installed.", u"FluidSynth: غير مثبَّت."),
    ("SoundFont playback will use FluidSynth automatically, which removes the loop-point "
     "click and makes the master volume instant.",
     u"سيُستعمل FluidSynth تلقائياً لعزف الساوندفونت، فتزول النقرة عند نقطة التكرار ويستجيب "
     u"مستوى الصوت فوراً."),
    ("Download the newest Windows 64-bit archive (its name looks like "
     "fluidsynth-2.x.x-win10-x64.zip). Open it and look in its bin folder: copy "
     "libfluidsynth-3.dll AND every other .dll beside it (they are FluidSynth's own "
     "dependencies) into your Downloads folder, then let Maqamusic install them.",
     u"نزّل أحدث ملف مضغوط لويندوز 64 بت (اسمه من قبيل fluidsynth-2.x.x-win10-x64.zip). افتحه "
     u"وابحث في مجلد bin: انسخ libfluidsynth-3.dll وكل ملفات dll الأخرى بجواره (فهي لازمة له) إلى "
     u"مجلد التنزيلات، ثم اطلب من مقاميوزيك تثبيتها."),
    ("Get it from: %s", u"مصدره: {0}"),
    ("BASS: installed (%s).", u"BASS: مثبَّت ({0})."),
    ("Still missing for full VST support: %s", u"ما زال ينقص لدعم VST كاملاً: {0}"),
    ("BASS (for VST instruments): not installed.", u"BASS (لآلات VST): غير مثبَّت."),
    ("Download the 64-bit bass.dll, bassmidi.dll and bass_vst.dll into your Downloads folder, "
     "then let Maqamusic install them. BASS is free for non-commercial use.",
     u"نزّل bass.dll وbassmidi.dll وbass_vst.dll بنظام 64 بت إلى مجلد التنزيلات، ثم اطلب من "
     u"مقاميوزيك تثبيتها. مكتبة BASS مجانية للاستعمال غير التجاري."),
    ("Everything in Maqamusic works without these; they are pure upgrades. Maqamusic never "
     "downloads anything by itself. If a library is missing, you supply the file and Maqamusic "
     "puts it in place for you; if it is already installed, there is nothing to do.",
     u"يعمل كل شيء في مقاميوزيك دون هذه المكتبات؛ فهي تحسينات فحسب. ولا ينزّل مقاميوزيك شيئاً من "
     u"تلقاء نفسه. إن نقصت مكتبة أحضرت أنت الملف ووضعه مقاميوزيك في مكانه، وإن كانت مثبَّتة فلا "
     u"شيء عليك."),
    ("Files live in: %s", u"مكان الملفات: {0}"),
    ("BASS core (bass.dll): %s", u"المكتبة الأساسية BASS ‏(bass.dll): {0}"),
    ("BASSMIDI add-on (bassmidi.dll): %s", u"الملحق BASSMIDI ‏(bassmidi.dll): {0}"),
    # free plug-ins
    ("Free VST instruments you can use with Maqamusic:",
     u"آلات VST مجانية يمكنك استعمالها مع مقاميوزيك:"),
    ("Download any of these, put them in your Maqamusic VST folder, then load them from the "
     "native-audio menu. Maqamusic bundles none of them; each is free and you choose what to "
     "install.",
     u"نزّل ما شئت منها وضعه في مجلد VST الخاصّ بمقاميوزيك، ثم حمّله من قائمة الصوت الأصلي. لا يرفق "
     u"مقاميوزيك أياً منها؛ كلها مجانية، وأنت تختار ما تثبّته."),
    ("A whole shelf of free, high-quality instruments (strings, choir, peculiar textures). Free "
     "with an account; superb quality. Some patches suit oriental music beautifully. VST3.",
     u"مكتبة واسعة من الآلات المجانية عالية الجودة (وتريات وكورال وأصوات غريبة). مجانية بعد إنشاء "
     u"حساب، وجودتها ممتازة، ويناسب بعض أصواتها الموسيقى الشرقية كثيراً. من نوع VST3."),
    ("A free sample-player plug-in. On its own it plays free .dspreset instrument packs — many "
     "oud, ney, qanun and percussion packs exist. The single most useful free host for oriental "
     "sample libraries.",
     u"ملحق مجاني لعزف العيّنات. يعزف حزم آلات مجانية بصيغة dspreset، ومنها كثير للعود والناي "
     u"والقانون والإيقاع. وهو أنفع مشغّل مجاني لمكتبات العيّنات الشرقية."),
    ("A free, rock-solid SFZ sample player. Loads the huge world of free SFZ instruments, "
     "including Middle-Eastern ones. Pairs well with free SFZ oud and qanun sets.",
     u"مشغّل عيّنات SFZ مجاني ومتين. يفتح لك عالماً واسعاً من آلات SFZ المجانية، ومنها الشرقية، "
     u"ويناسب مجموعات العود والقانون المجانية بهذه الصيغة."),
    ("A free orchestral library with a free player. Solid strings, winds and percussion for "
     "arranging around a maqam line. Public-domain samples.",
     u"مكتبة أوركسترا مجانية مع مشغّلها. وتريات وآلات نفخ وإيقاع جيّدة للتوزيع حول لحن مقامي. "
     u"عيّناتها ملك عامّ."),
    ("A superb free spectral-warping synthesizer. Deep, modern, and its free tier is very "
     "generous. Great for pads and basses under a maqam melody.",
     u"سنثسايزر مجاني رائع، عميق وحديث، ونسخته المجانية سخيّة. ممتاز للخلفيات والباص تحت لحن مقامي."),
    ("A powerful, fully free and open-source synthesizer with a big preset library. Open source "
     "(GPL). Reliable and CPU-friendly.",
     u"سنثسايزر قوي مجاني بالكامل ومفتوح المصدر (GPL)، فيه مكتبة كبيرة من الإعدادات المسبقة. موثوق "
     u"وخفيف على المعالج."),
    ("A free, open-source FM synth (a DX7 in a plug-in). Bell, reed and metallic tones that sit "
     "interestingly against oriental scales. Open source.",
     u"سنثسايزر FM مجاني مفتوح المصدر (جهاز DX7 في ملحق). أصوات أجراس وقصب ومعادن تتآلف تآلفاً "
     u"لافتاً مع السلالم الشرقية."),
    ("A free classic-style virtual-analogue synth. Easy, warm, dependable — a good first synth "
     "to try with Maqamusic.",
     u"سنثسايزر مجاني على الطراز التناظري القديم. سهل ودافئ وموثوق، وبداية جيّدة مع مقاميوزيك."),
    ("A free emulation of a classic analogue polysynth. Lush and free. Good for warm chord beds.",
     u"محاكاة مجانية لسنثسايزر تناظري قديم متعدّد الأصوات. غنيّ الصوت، ويصلح لخلفيات التآلفات الدافئة."),
    ("Free acoustic-piano instruments. A clean, free piano to accompany maqam lines. Free "
     "download.",
     u"بيانو أكوستيك مجاني نقيّ الصوت لمرافقة الألحان المقامية."),
    # free SoundFonts
    ("Free SoundFonts you can use with Maqamusic:",
     u"ملفات ساوندفونت مجانية يمكنك استعمالها مع مقاميوزيك:"),
    ("Maqamusic does not download or bundle any of these; you choose what to install.",
     u"لا ينزّل مقاميوزيك أياً منها ولا يرفقه؛ أنت تختار ما تثبّته."),
    ("Oud, qanun, ney, saz and Middle-Eastern percussion in one SF2. The most directly useful "
     "font for this add-on. Note: its author assembled it from fonts found online whose original "
     "licences are unclear, so treat it as fine for personal use and check before publishing "
     "anything commercially.",
     u"عود وقانون وناي وساز وآلات إيقاع شرقية في ملف SF2 واحد. وهو الأنفع لهذه الإضافة. تنبيه: جمعه "
     u"صاحبه من ملفات وجدها على الإنترنت ورخصها الأصلية غير واضحة، فهو مناسب للاستعمال الشخصي، "
     u"وتحقّق قبل أيّ نشر تجاري."),
    ("A curated library of free instruments where each entry states its licence - the best place "
     "to look for more oriental instruments.",
     u"مكتبة منتقاة من الآلات المجانية يُذكر مع كل منها ترخيصها، وهي أفضل مكان للبحث عن مزيد من "
     u"الآلات الشرقية."),
    ("A qanun sampled specifically with Turkish and Arabic maqam tuning in mind, offered freely "
     "by its author.",
     u"قانون سُجّلت عيّناته خصّيصاً لدوزنة المقامات التركية والعربية، يقدّمه صاحبه مجاناً."),
    ("An excellent, genuinely free general-MIDI font with a permissive licence. A good all-round "
     "replacement for the small bundled font.",
     u"ملف جنرال ميدي ممتاز ومجاني حقاً، ورخصته متساهلة. بديل جيّد شامل للملف الصغير المرفق."),
    ("The classic free general-MIDI font (MIT-style licence), large and well-balanced.",
     u"ملف جنرال ميدي المجاني المعروف (رخصة من نوع MIT)، كبير ومتوازن."),
    ("A very popular, well-balanced free General MIDI bank by S. Christian Collins. Small, "
     "clean, and a great everyday choice.",
     u"مجموعة جنرال ميدي مجانية واسعة الانتشار ومتوازنة، من إعداد S. Christian Collins. صغيرة نقيّة، "
     u"وخيار ممتاز للاستعمال اليومي."),
    ("A large, full-sounding General MIDI set used by many players (the FluidSynth default). "
     "Richer tone at a bigger download.",
     u"مجموعة جنرال ميدي كبيرة ممتلئة الصوت، تستعملها مشغّلات كثيرة. صوتها أغنى وتنزيلها أكبر."),
    ("The high-quality General MIDI bank shipped with MuseScore. Detailed instruments; a larger "
     "download.",
     u"مجموعة جنرال ميدي عالية الجودة المرفقة مع MuseScore. آلاتها دقيقة وتنزيلها أكبر."),
    ("A big, lush General MIDI bank by Don Allen, favoured for its orchestral tone. Large "
     "download, very full sound.",
     u"مجموعة جنرال ميدي ضخمة غنيّة من إعداد Don Allen، محبوبة لصوتها الأوركسترالي. تنزيلها كبير "
     u"وصوتها ممتلئ جداً."),
    ("A polished General MIDI bank by Maxime Abbey with a warm, game-music character.",
     u"مجموعة جنرال ميدي متقنة من إعداد Maxime Abbey، دافئة وقريبة من موسيقى الألعاب."),
    ("Free to use (see the author's page).", u"مجانية الاستعمال (انظر صفحة صاحبها)."),
    ("MIT-style (free).", u"مجانية (رخصة من نوع MIT)."),
    ("Free (see MuseScore).", u"مجانية (انظر MuseScore)."),
    ("Free for personal use (see source).", u"مجانية للاستعمال الشخصي (انظر المصدر)."),
    ("Free (see the author's page).", u"مجانية (انظر صفحة صاحبها)."),
    ("Bundled General MIDI (Maqamusic)", u"جنرال ميدي المرفق (مقاميوزيك)"),
]

_SETUP = u"""يستطيع مقاميوزيك أن يستعمل مكتبات BASS الصوتية لعزف آلات VST ومؤثراتها، ولعزف الساوندفونت بزمن استجابة قصير جداً.

قد تكون هذه المكتبات في نسختك من مقاميوزيك أصلاً (انظر «ما هو مثبَّت الآن»). وإلا فهي مجانية للاستعمال غير التجاري، ويمكنك إضافتها بنفسك:

  bass.dll: https://www.un4seen.com/bass.html
  bassmidi.dll: https://www.un4seen.com/
  bass_vst.dll: https://github.com/Falcosoft/BASS_VST/releases

ضع ملفات DLL في مجلد اسمه native داخل مجلد إضافة مقاميوزيك، أو حدّد لمقاميوزيك مكانها في إعداداته.

تأتي الملحقات بنظام 32 بت أو 64 بت، ويجب أن توافقها ملفات DLL:
  ملحقات 32 بت (وهي أكثر آلات VST2 القديمة) تستعمل ملفات 32 بت في مجلد native32 وبايثون الصغير بنظام 32 بت في مجلد python32. وكلاهما يأتي مع مقاميوزيك.
  ملحقات 64 بت تستعمل ملفات 64 بت في مجلد native، وتحتاج إلى بايثون بنظام 64 بت مثبَّت على هذا الحاسوب، لأن NVDA لا يحوي نسخة تصلح لذلك.

وكل ما عدا ذلك في مقاميوزيك يعمل دون شيء من هذا."""

_patterns = []


def _compiled():
    if not _patterns:
        for english, said in _SENTENCES:
            parts = [re.escape(p) for p in english.split("%s")]
            _patterns.append((re.compile("^" + "(.+?)".join(parts) + "$", re.S), said))
    return _patterns


def reason(text):
    """A sentence from below as it is said in NVDA's language."""
    text = str(text)
    if not text or not saynames.arabic():
        return text
    bare = text.strip()
    for pattern, said in _compiled():
        m = pattern.match(bare)
        if m:
            lead = text[:len(text) - len(text.lstrip())]
            return lead + said.format(*[reason(g) for g in m.groups()])
    return text


def page(lines):
    """The lines of a help text."""
    if not saynames.arabic():
        return lines
    if lines and lines[0].startswith("Maqamusic can optionally use the BASS"):
        return _SETUP.split("\n")
    return [reason(line) for line in lines]
