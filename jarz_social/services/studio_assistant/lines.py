"""The language of the assistant: which language to answer in, and every line the assistant writes itself.

The reply language is the language of the person's message (Latin letters in the majority: English; Arabic script:
Arabic). With no words (a photo, the briefing button) it is the app's ``lang`` parameter, then the person's
``studio_lang``, then Arabic. What a person SAID (a title, a task, a caption) is never translated: only the lines this
module words (``say``, ``answer``, ``warnings``, ``ask_back``, briefing rows, error messages).

``T(key, **values)`` words a line in the language set by ``use(lang)`` for the current call (thread local, so two
requests never share it); a missing key is a bug, ``tests`` checks that every key has both languages.
"""

from __future__ import annotations

import re
import threading
from typing import Any

DEFAULT = "ar"
LANGS = ("ar", "en")
_ARABIC = re.compile("[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
_LATIN = re.compile("[A-Za-z]")
_state = threading.local()


def norm(lang: Any) -> str | None:
	"""``"en"`` / ``"ar"`` for a value that means one of them, else None."""
	raw = str(lang or "").strip().lower()[:2]
	return raw if raw in LANGS else None


_NOISE = re.compile(r"https?://\S+|www\.\S+|[@#]\w+|\S*\d\S*")
_WORD = re.compile(r"[A-Za-z؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]+")


def _counts(text: Any) -> tuple[int, int]:
	"""``(arabic words, latin words)`` of a text without its links, @handles, #tags and anything with a digit in it."""
	arabic = latin = 0
	for word in _WORD.findall(_NOISE.sub(" ", str(text or ""))):
		if _ARABIC.search(word):
			arabic += 1
		elif _LATIN.search(word):
			latin += 1
	return arabic, latin


def detect(text: Any) -> str | None:
	"""The language of a text by its WORDS: Arabic when it has two Arabic words or Arabic is 30% of the words (a link, an
	English term or "7pm" in an Arabic note does not flip it), else English; None when there are no words."""
	arabic, latin = _counts(text)
	if not arabic and not latin:
		return None
	return "ar" if arabic >= 2 or arabic * 10 >= (arabic + latin) * 3 else "en"


def clearly_english(text: Any) -> bool:
	"""At least three English words and no Arabic one: the only message that moves a draft out of Arabic."""
	arabic, latin = _counts(text)
	return arabic == 0 and latin >= 3


def resolve(text: Any = None, param: Any = None, person: Any = None, keep: Any = None) -> str:
	"""The reply language: the message's own, else the app's ``lang``, else the person's ``studio_lang``, else Arabic.
	``keep`` is the language of the draft being corrected: an Arabic draft stays Arabic unless the correction is clearly English."""
	found = detect(text)
	if keep == "ar" and found == "en" and not clearly_english(text):
		found = "ar"
	return found or norm(keep) or norm(param) or norm(person) or DEFAULT


def use(lang: Any) -> str:
	"""Set the language of the lines this thread words from now on (until the next ``use``)."""
	_state.lang = norm(lang) or DEFAULT
	return _state.lang


def current() -> str:
	return getattr(_state, "lang", DEFAULT)


def t(key: str, lang: Any = None, **values: Any) -> str:
	pair = TABLE[key]
	text = pair[1] if (norm(lang) or current()) == "en" else pair[0]
	return text.format(**values) if values else text


T = t


# (Arabic, English). Arabic is the original wording of phase 1 and stays word for word.
TABLE: dict[str, tuple[str, str]] = {
	# words used inside other lines
	"or": (" ولا ", " or "),
	"w_date": ("التاريخ", "The date"),
	"w_due": ("ميعاد التسليم", "The due date"),
	"w_slot_date": ("تاريخ البوست", "The post date"),
	"w_shoot_date": ("ميعاد التصوير", "The shoot date"),
	"w_piece": ("البيس", "piece"),
	"w_shoot": ("التصوير", "shoot"),
	"w_task": ("المهمة", "task"),
	"w_shot": ("اللقطة", "shot"),
	"w_post": ("البوست", "post"),
	"w_version": ("النسخة", "version"),
	"w_decision": ("القرار", "decision"),
	"w_idea": ("الفكرة", "idea"),
	"w_ad": ("الإعلان", "ad"),
	"w_option": ("الاختيار", "option"),
	"w_reference": ("المرجع", "reference"),
	"w_owner": ("المسؤول", "The owner"),
	"w_format": ("النوع", "The format"),
	"w_channel": ("القناة", "The channel"),
	"w_stage": ("المرحلة", "The stage"),
	"where_task": ("المهمة {n}", "Task {n}"),
	"due_task": ("ميعاد المهمة {n}", "Due date of task {n}"),
	# warnings
	"date_unclear": ("{what} مش واضح، اختاره بنفسك", "{what} is not clear, pick it yourself"),
	"date_far": ("{what} ({day}) بعيد عن النهارده، راجعه", "{what} ({day}) is far from today, check it"),
	"flavour_unknown": ("النكهة «{raw}» مش في القايمة، ضيفها بنفسك", "The flavour «{raw}» is not in the list, add it yourself"),
	"which_one": ("تقصد أنهي {what}: {options}؟", "Which {what} do you mean: {options}?"),
	"not_found_item": ("مالقيتش {what} «{said}» في القايمة", "I could not find the {what} «{said}» in the list"),
	"person_which": ("{where}: تقصد مين: {names}؟", "{where}: which person do you mean: {names}?"),
	"person_none": ("{where}: مالقيتش «{said}» في الفريق", "{where}: I could not find «{said}» in the team"),
	"tasks_cut": ("أول {n} مهام بس اتحطوا، ابعت الباقي في رسالة تانية", "Only the first {n} tasks were added, send the rest in another message"),
	"shots_cut": ("أول {n} لقطة بس اتحطوا", "Only the first {n} shots were added"),
	"piece_no_version": ("البيس ده لسه ملوش نسخة نعلّق عليها", "This piece has no version to comment on yet"),
	"enum_bad": ("{what}: «{value}» مش قيمة معروفة", "{what}: «{value}» is not a known value"),
	"metric_bad": ("الرقم «{value}» لـ {name} مش صح", "The number «{value}» for {name} is not valid"),
	"check_numbers": ("الأرقام اتقرت من الصورة، راجع كل رقم قبل التأكيد", "The numbers were read from the photo, check every number before confirming"),
	"move_never": (
		"مينفعش تنقل البيس لـ «{to}» من هنا (الموافقة بتتم بالموافقة، والباقي بيحصل لوحده)",
		"A piece cannot be moved to «{to}» from here (approval is its own step, the rest happen by themselves)",
	),
	"link_bad": ("اللينك مش واضح، حطه بنفسك", "The link is not clear, add it yourself"),
	"not_waiting": ("النسخة دي مش مستنية موافقة دلوقتي ({state})", "This cut is not waiting for approval now ({state})"),
	"option_range": ("اختار رقم اختيار من 1 لـ {n}", "Pick an option number from 1 to {n}"),
	"claims_dropped": ("{n} اقتراح اتشال عشان فيه كلام مش معتمد", "{n} option(s) were dropped because they made a claim that is not approved"),
	"caption_rules_dropped": ("{n} اقتراح اتشال عشان مش على قواعد الكابشن (عربي الأول، #JarzEgypt، 5 هاشتاج و2 إيموجي بالكتير، من غير كلمات ممنوعة)", "{n} option(s) were dropped for breaking the caption rules (Arabic first, #JarzEgypt, at most 5 hashtags and 2 emoji, no banned words)"),
	"caption_english": ("الكابشن بالإنجليزي: ده بيكسر قاعدة العربي الأول في الستوديو.", "This caption is in English: it breaks the Studio's Arabic-first rule."),
	"uncited_facts": ("فيه كلام عن المنتج أو سعر من غير ادعاء معتمد وراه، راجعه قبل ما تأكد.", "A line states a product fact, number or offer with no approved claim behind it, check it before confirming."),
	"caption_rules": ("الكابشن مش على قواعد الستوديو: {why}", "The caption breaks the Studio caption rules: {why}"),
	"cap_caption": ("الكابشن فاضي", "The caption is empty"),
	"cap_arabic_first": ("لازم الكابشن يبدأ بحرف عربي", "It must start with an Arabic letter"),
	"cap_jarzegypt": ("ناقص #JarzEgypt", "It needs #JarzEgypt"),
	"cap_format": ("أكتر من 5 هاشتاج أو إيموجيهين", "More than 5 hashtags or 2 emoji"),
	"cap_banned": ("فيه كلام ممنوع: {words}", "It has banned words: {words}"),
	"gen_failed": ("معرفتش أكتب النص دلوقتي، جرب تاني أو اكتبه بنفسك", "I could not write the text now, try again or write it yourself"),
	"no_caption_options": ("مفيش اقتراح كابشن مناسب، اكتبه بنفسك أو جرب تاني", "No suitable caption option, write it yourself or try again"),
	"script_blocked": ("السكريبت فيه كلام مش معتمد فاتشال، جرب تاني", "The script had a claim that is not approved, so it was dropped, try again"),
	# questions (ask_back)
	"ask_idea": ("إيه فكرة الريلز بالظبط؟", "What exactly is the reel idea?"),
	"ask_task_text": ("إيه المهمة بالظبط؟", "What exactly is the task?"),
	"ask_task_done": ("أنهي مهمة خلصتها؟", "Which task did you finish?"),
	"ask_shoot_name": ("اسم التصوير إيه؟", "What is the shoot called?"),
	"ask_shot_note_where": ("الملاحظة على أنهي لقطة؟", "Which shot is the note on?"),
	"ask_note_text": ("الملاحظة نفسها إيه؟", "What is the note itself?"),
	"ask_comment_piece": ("التعليق على أنهي بيس؟", "Which piece is the comment on?"),
	"ask_comment_text": ("التعليق نفسه إيه؟", "What is the comment itself?"),
	"ask_ref": ("ابعت اللينك أو الصورة اللي عايز تحفظها.", "Send the link or the photo you want to save."),
	"ask_piece_title": ("اسم البيس إيه؟", "What is the piece called?"),
	"ask_piece_format": ("البيس ده ريل ولا ستاتيك ولا كاروسيل ولا ستوري؟", "Is this piece a reel, a trial, a static, a carousel or a story?"),
	"ask_piece_which": ("أنهي بيس؟", "Which piece?"),
	"ask_edit_what": ("إيه اللي تغيره بالظبط؟", "What exactly do you want to change?"),
	"ask_assign_who": ("تديه لمين؟", "Who should it go to?"),
	"ask_park_why": ("ليه هتركنه؟", "Why park it?"),
	"ask_move_to": ("تنقله لأنهي مرحلة؟", "Which stage should it move to?"),
	"ask_move_reason": ("إيه السبب؟ النقل ده محتاج سبب", "What is the reason? This move needs one"),
	"ask_post_which": ("أنهي بوست؟", "Which post?"),
	"ask_channel": ("على أنهي قناة؟", "On which channel?"),
	"ask_slot": ("في أنهي يوم وساعة؟", "On which day and at what time?"),
	"ask_wont_why": ("ليه مش هينزل؟", "Why will it not go out?"),
	"ask_numbers": ("قول الأرقام (مشاهدات، ريتش، لايكات...) أو ابعت صورة الإنسايتس", "Say the numbers (views, reach, likes...) or send the Insights photo"),
	"ask_shoot_which": ("أنهي تصوير؟", "Which shoot?"),
	"ask_shot_new_text": ("اللقطة تبقى إيه بعد التعديل؟", "What should the shot say after the change?"),
	"ask_version_which": ("أنهي نسخة؟", "Which cut?"),
	"ask_fix_reason": ("إيه اللي يتصلح؟", "What needs fixing?"),
	"ask_decision_which": ("أنهي قرار؟", "Which decision?"),
	"ask_option_which": ("أنهي اختيار؟", "Which option?"),
	"ask_answer_text": ("إيه الرد؟", "What is the answer?"),
	"ask_idea_which": ("أنهي فكرة؟", "Which idea?"),
	"ask_drop_why": ("ليه تشيلها؟", "Why drop it?"),
	"ask_paid_op": ("عايز تضيف للطابور ولا تشيل منه ولا تغير حالة إعلان؟", "Do you want to add to the queue, remove from it, or change an ad's state?"),
	"ask_ad_which": ("أنهي إعلان؟", "Which ad?"),
	"ask_ad_state": ("الحالة الجديدة إيه؟", "What is the new state?"),
	"ask_caption_for": ("الكابشن لأنهي بوست أو بيس؟", "Which post or piece is the caption for?"),
	"ask_script_for": ("السكريبت لأنهي بيس؟", "Which piece is the script for?"),
	"ask_ref_which": ("من أنهي مرجع؟ ابعت رقمه أو صورته", "From which reference? Send its id or a photo of it"),
	# plain defaults
	"needs_review": ("فيه حاجات محتاجة تراجعها قبل التأكيد", "Some things need your check before you confirm"),
	"unsupported_default": ("ده مش حاجة المساعد بيعملها دلوقتي، اعملها من التطبيق.", "The assistant does not do this yet, do it in the app."),
	"not_understood": ("مفهمتش المطلوب، قولها تاني بشكل تاني.", "I did not understand, please say it another way."),
	"not_yours": ("ده مش متاح لحسابك.", "This is not available for your account."),
	"not_allowed": ("مش مسموح لحسابك تعمل ده.", "You are not allowed to do this."),
	# ready-draft lines (say)
	"say_idea": ("جهزت الفكرة، راجعها وأكد", "I prepared the idea, check it and confirm"),
	"say_task": ("جهزت المهام، راجعها وأكد", "I prepared the tasks, check them and confirm"),
	"say_task_done": ("جهزت إنك خلصت المهمة، أكد", "I marked the task as done, confirm"),
	"say_shoot": ("جهزت التصوير، راجعه وأكد", "I prepared the shoot, check it and confirm"),
	"say_shot_note": ("جهزت الملاحظة على اللقطة، أكد", "I prepared the note on the shot, confirm"),
	"say_comment": ("جهزت التعليق، راجعه وأكد", "I prepared the comment, check it and confirm"),
	"say_reference": ("جهزت المرجع، راجعه وأكد", "I prepared the reference, check it and confirm"),
	"say_piece_new": ("جهزت البيس الجديد، راجعه وأكد", "I prepared the new piece, check it and confirm"),
	"say_piece_edit": ("جهزت التعديل على البيس، راجعه وأكد", "I prepared the change to the piece, check it and confirm"),
	"say_piece_move": ("جهزت نقل البيس، راجعه وأكد", "I prepared the move of the piece, check it and confirm"),
	"say_post_plan": ("جهزت البوست في الكالندر، راجعه وأكد", "I prepared the post for the calendar, check it and confirm"),
	"say_post_move": ("جهزت تغيير ميعاد البوست، أكد", "I prepared the new slot for the post, confirm"),
	"say_post_wont": ("جهزت إن البوست مش هينزل، أكد", "I prepared that the post will not go out, confirm"),
	"say_post_posted": ("جهزت إن البوست نزل، أكد", "I prepared that the post is up, confirm"),
	"say_results_read": ("جهزت قراءة الـ 72 ساعة، راجع كل رقم وأكد", "I prepared the 72-hour read, check every number and confirm"),
	"say_shoot_edit": ("جهزت التعديل على التصوير، راجعه وأكد", "I prepared the change to the shoot, check it and confirm"),
	"say_approve": ("جاهز أوافق على النسخة، أكد مرتين", "Ready to approve the cut, confirm twice"),
	"say_send_back": ("جاهز أرجّع النسخة للتعديل، أكد مرتين", "Ready to send the cut back, confirm twice"),
	"say_decide": ("جاهز أرد على القرار، أكد مرتين", "Ready to answer the decision, confirm twice"),
	"say_idea_keep": ("جاهز أحتفظ بالفكرة، أكد مرتين", "Ready to keep the idea, confirm twice"),
	"say_idea_drop": ("جاهز أشيل الفكرة، أكد مرتين", "Ready to drop the idea, confirm twice"),
	"say_paid": ("جاهز أنفذ التغيير في الإعلانات، أكد مرتين", "Ready to make the paid change, confirm twice"),
	"say_caption": ("جهزت اقتراحات الكابشن، اختار واحد وأكد", "I prepared caption options, pick one and confirm"),
	"say_script": ("جهزت السكريبت، راجعه وأكد", "I prepared the script, check it and confirm"),
	"say_shot_list_from_ref": ("جهزت قايمة اللقطات، راجعها وأكد", "I prepared the shot list, check it and confirm"),
	# confirm-time errors (DraftInvalid)
	"draft_bad": ("المسودة مش صحيحة.", "The draft is not valid."),
	"fill_field": ("املا الخانة دي قبل التأكيد.", "Fill this field before confirming."),
	"person_off": ("الشخص ده مش في الفريق أو متوقف.", "This person is not in the team or is disabled."),
	"date_bad": ("التاريخ مش صح.", "The date is not valid."),
	"date_range": ("التاريخ بعيد عن النهارده (من امبارح لحد 400 يوم قدام).", "The date is too far from today (from yesterday up to 400 days ahead)."),
	"time_bad": ("الوقت مش صح (مثلا 14:30).", "The time is not valid (for example 14:30)."),
	"date_past": ("التاريخ {day} فات، راجعه قبل ما تأكد.", "The date {day} is in the past, check it before you confirm."),
	"slot_past": ("الميعاد ده فات، قول يوم وساعة جاية.", "That time has already passed, give a day and time ahead."),
	"watch_over_len": ("متوسط المشاهدة أطول من طول الفيديو، راجع الأرقام.", "The average watch time is longer than the video, check the numbers."),
	"slot_bad": ("اليوم والساعة مش صح (مثلا 2026-12-05 14:30).", "The day and time are not valid (for example 2026-12-05 14:30)."),
	"idea_format": ("نوع الفكرة مش صح.", "The format is not valid."),
	"flavour_missing": ("نكهة مش موجودة: {names}", "Unknown flavour: {names}"),
	"ref_missing": ("المرجع ده مش موجود.", "This reference does not exist."),
	"no_tasks": ("مفيش مهام تتبعت.", "There are no tasks to send."),
	"tasks_max": ("أقصى عدد مهام {n} في المرة.", "At most {n} tasks at a time."),
	"piece_missing": ("البيس ده مش موجود.", "This piece does not exist."),
	"shoot_missing": ("التصوير ده مش موجود.", "This shoot does not exist."),
	"post_missing": ("البوست ده مش موجود.", "This post does not exist."),
	"pick_task": ("اختار المهمة اللي خلصتها.", "Pick the task you finished."),
	"shots_max": ("أقصى عدد لقطات {n} في المرة.", "At most {n} shots at a time."),
	"shot_len": ("طول اللقطة لازم يكون رقم.", "The shot length must be a number."),
	"pick_shot": ("اختار اللقطة.", "Pick the shot."),
	"pick_piece": ("اختار البيس.", "Pick the piece."),
	"pick_post": ("اختار البوست.", "Pick the post."),
	"pick_version": ("اختار النسخة.", "Pick the cut."),
	"pick_decision": ("اختار القرار.", "Pick the decision."),
	"pick_idea": ("اختار الفكرة.", "Pick the idea."),
	"pick_ad": ("اختار الإعلان.", "Pick the ad."),
	"frame_num": ("رقم الفريم لازم يكون رقم.", "The frame must be a number."),
	"url_http": ("اللينك لازم يبدأ بـ http.", "The link must start with http."),
	"ref_need": ("حط لينك أو صورة أو نص للمرجع.", "Add a link, a photo or some text for the reference."),
	"media_bad": ("نوع الميديا مش صح.", "The media type is not valid."),
	"src_bad": ("مصدر المرجع مش صح.", "The reference source is not valid."),
	"nothing_to_confirm": ("مفيش حاجة تتأكد في الطلب ده.", "There is nothing to confirm in this request."),
	"field_not_here": ("الخانة «{name}» مينفعش تتغير من هنا.", "The field «{name}» cannot be changed here."),
	"move_same": ("البيس ده في «{to}» أصلا.", "The piece is already in «{to}»."),
	"version_not_piece": ("النسخة دي مش تبع البيس ده.", "This cut does not belong to this piece."),
	"second_confirm": ("القرار ده محتاج تأكيد تاني: اضغط تأكيد مرة كمان.", "This decision needs a second confirmation: tap confirm again."),
	"base_needed": ("النسخة اتغيرت أو الكارت قديم، افتح الكارت من جديد.", "The card is out of date, open it again."),
	"decision_closed": ("القرار ده اتقفل خلاص.", "This decision is already closed."),
	"claim_not_approved": ("الكابشن فيه كلام مش معتمد، اختار اقتراح تاني.", "The caption makes a claim that is not approved, pick another option."),
	"script_empty": ("السكريبت فاضي.", "The script is empty."),
	"no_shots": ("مفيش لقطات تتضاف.", "There are no shots to add."),
	"stale": (
		"الحاجة دي اتغيرت من حد تاني بعد ما الكارت اتعمل. افتحها من جديد وقرر تاني.",
		"This was changed by someone else after the card was made. Open it again and decide again.",
	),
	# questions
	"ask_not_available": ("السؤال ده مش متاح لحسابك.", "This question is not available for your account."),
	"ask_no_answer": ("مقدرتش أوصل لإجابة من البيانات المتاحة، جرب تسأل بشكل تاني.", "I could not find an answer in the data I can read, try asking another way."),
	"ask_failed": ("مقدرتش أجاوب على السؤال ده دلوقتي، جرب تاني بعد شوية.", "I could not answer this now, try again in a little while."),
	"ask_empty_question": ("اكتب أو قول السؤال بالتفصيل.", "Type or say the question in detail."),
	# briefing
	"list_sep": ("، ", ", "),
	"b_say_day": ("ملخص النهارده. ", "Today's summary. "),
	"b_say_day_empty": ("مفيش حاجة مستنياك النهارده.", "Nothing is waiting for you today."),
	"b_say_week": ("مراجعة الأسبوع. ", "The week in review. "),
	"b_say_week_empty": ("مفيش حاجة تتراجع الأسبوع ده.", "There is nothing to review this week."),
	"b_posts_today": ("بوستات النهارده", "Posts today"),
	"b_none_posts_today": ("مفيش بوستات النهارده", "No posts today"),
	"b_waits": ("مستنياك", "Waiting for you"),
	"b_none_waits": ("مفيش حاجة مستنياك", "Nothing is waiting for you"),
	"b_to_approve": ("مستني موافقتك", "To approve"),
	"b_decisions": ("قرارات مستنياك", "Decisions waiting"),
	"b_ideas": ("أفكار جديدة", "New ideas"),
	"b_to_rate": ("مستني تقييمك", "To rate"),
	"b_shoots_today": ("تصوير النهارده", "Shoots today"),
	"b_none_shoots_today": ("مفيش تصوير النهارده", "No shoots today"),
	"b_overdue": ("مهام متأخرة", "Overdue tasks"),
	"b_none_overdue": ("مفيش مهام متأخرة", "No overdue tasks"),
	"b_tasks_today": ("مهام النهارده", "Tasks due today"),
	"b_none_tasks_today": ("مفيش مهام النهارده", "No tasks due today"),
	"b_best_last_week": ("أحسن حاجة الأسبوع اللي فات", "Best of last week"),
	"b_none_best": ("لسه مفيش قراءات للأسبوع اللي فات", "No reads for that week yet"),
	"b_views": ("{n} مشاهدة", "{n} views"),
	"b_week_posts": ("بوستات الأسبوع", "The week's posts"),
	"b_none_week_posts": ("مفيش بوستات الأسبوع ده", "No posts this week"),
	"b_week_results": ("أحسن بيسات الأسبوع", "The week's best pieces"),
	"b_week_ratings": ("تقييمات الفريق", "The team's ratings"),
	"b_none_ratings": ("مفيش تقييمات مفتوحة", "No open ratings"),
	"b_rate_ready": ("جاهز يتشغل", "Ready to run"),
	"b_rate_split": ("الفريق مختلف", "Team split"),
	"b_rate_drop": ("يتشال أو يتعدل", "Drop or rework"),
	"b_next_week": ("خطة الأسبوع الجاي", "Next week's plan"),
	"b_none_next_week": ("مفيش حاجة متخططة للأسبوع الجاي", "Nothing planned for next week"),
	"b_unassigned": ("من غير مسؤول", "Unassigned"),
	"b_n_pieces": ("بيس", "pieces"),
	"b_n_posts": ("بوست", "posts"),
	"b_n_tasks": ("مهمة", "tasks"),
	# errors the assistant writes (core)
	"e_empty_input": ("ابعت فويس أو صورة أو اكتب حاجة.", "Send a voice note, a photo or some text."),
	"e_unknown_kind": ("النوع ده مش معروف.", "Unknown kind."),
	"e_not_available": ("المساعد مش متاح لحسابك.", "The assistant is not available for your account."),
	"e_not_allowed_fn": ("مش مسموح لحسابك تستخدم الوظيفة دي.", "You are not allowed to use this assistant function."),
	"e_only_open_draft": ("التصحيح بيتعمل على مسودة مفتوحة بس.", "Only an open draft can be revised."),
	"e_correction_typed": ("التصحيح بيتقال أو بيتكتب، من غير صور.", "A correction is spoken or typed."),
	"e_photo_big": ("الصورة كبيرة (الحد 5 ميجا)، صغّرها وابعتها تاني.", "The photo is too big (5 MB at most), shrink it and send it again."),
	"e_photos_big": ("الصور كبيرة قوي، قلل عددها أو حجمها.", "The photos are too big, send fewer or smaller ones."),
	"e_photo_type": ("الصورة لازم تكون JPEG أو PNG أو GIF أو WebP.", "The photo must be a JPEG, PNG, GIF or WebP image."),
	"e_not_configured": ("المساعد لسه مش متظبط (مفيش مفتاح AI).", "The assistant is not configured yet (no AI key)."),
	"e_save_failed": ("معرفتش أحفظ اللي بعته، جرب تاني.", "Could not save your input, try again."),
	"e_transcribe_failed": ("معرفتش أفهم الفويس، جرب تاني أو اكتبه.", "Could not understand the voice note, please try again or type it."),
	"e_silent": ("الفويس فاضي أو مش واضح، جرب تاني.", "The voice note was silent or unclear, please try again."),
	"e_could_not_read": ("المساعد معرفش يقرا ده، جرب تاني.", "The assistant could not read this, please try again."),
	"e_refused": ("الاستوديو رفض الطلب ده.", "The Studio refused this."),
	"e_discarded": ("الطلب ده اتلغى.", "This request was discarded."),
	"e_nothing_to_confirm": ("مفيش حاجة تتأكد في الطلب ده.", "Nothing to confirm for this request."),
	"e_not_allowed": ("مش مسموح لحسابك تعمل ده.", "You are not allowed to do this."),
	"e_posting_now_wait": ("الطلب ده بيتنفذ دلوقتي. استنى دقيقة وحدّث.", "This request is being posted right now. Wait a minute, then refresh."),
	"e_posting_now": ("الطلب ده بيتنفذ دلوقتي.", "This request is being posted right now."),
	"e_already_posted": ("ده اتنفذ خلاص.", "This was already posted."),
	"e_already_posted_steps": ("خطوات اتنفذت خلاص ومينفعش تتغير أو تتشال: {steps}", "Already posted and cannot be changed or removed: {steps}"),
	"e_discard_partial": (
		"في خطوات اتنفذت وهتفضل زي ما هي ({steps}). كمل الباقي أو سيبه.",
		"Some steps were already posted and stay posted ({steps}). Fix the rest or leave it.",
	),
	"e_briefing_kind": ("نوع الملخص لازم يكون day أو week.", "The briefing kind must be day or week."),
	"e_briefing_date": ("التاريخ لازم يكون زي 2026-12-04.", "The date must be a date like 2026-12-04."),
	# nudges (phase 5)
	"n_post_due": ("بوست «{title}» هينزل خلال ساعة وناقصه حاجة", "The post «{title}» goes out within an hour and is not ready"),
	"n_post_due_body": ("ناقص: {missing}", "Missing: {missing}"),
	"n_missing_caption": ("كابشن", "a caption"),
	"n_missing_approval": ("نسخة معتمدة", "an approved cut"),
	"n_prefill_post_due": ("اكتبلي كابشن لبوست {title}", "Write a caption for the post {title}"),
}
