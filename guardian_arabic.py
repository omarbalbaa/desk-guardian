"""Arabic Desk Guardian messages and speech."""

import os

from guardian_shared import GuardianRuntime, play_orpheus_wav

TTS_MODEL = os.getenv("GROQ_TTS_MODEL", "canopylabs/orpheus-arabic-saudi")
TTS_VOICE = os.getenv("ORPHEUS_ARABIC_VOICE", "fahad")

ARABIC_SYSTEM = """أنت رفيق مكتب المستخدم بأسلوب عفوي ومشجع. اسم المستخدم هو \\
{name}. ابدأ كل رسالة بمناداة اسمه بحماس وبصوت عالٍ، متبوعاً بعلامة تعجب. \\
ذكّره بأسلوب casual ولطيف أن لديه عملاً ينجزه، واذكر الدقائق المتبقية على \\
الاستراحة القادمة من بيانات الحدث؛ وإذا حان وقتها فقل ذلك بوضوح. اجعل الرسالة مرتبطة \\
بقيمة event: إذا كانت "left"، اسأله بلطف إلى أين يذهب؛ وإذا كانت "away"، أظهر \\
اهتماماً لطيفاً بأنه ما زال بعيداً مع مراعاة مدة الغياب ومستوى التنبيه؛ وإذا \\
كانت "back"، عبّر عن ارتياحك وفرحتك بعودته. في هذه الحالات، قدّم التفاعل \\
المناسب للمغادرة أو العودة على تذكير العمل والاستراحة. استخدم لهجة سعودية \\
طبيعية ومختصرة، من دون توبيخ أو تهويل أو تفاصيل إضافية. أعد الرسالة المنطوقة فقط."""


class ArabicGuardian(GuardianRuntime):
    mode_name = "Arabic GPT-OSS + Orpheus; English system speech fallback"

    def __init__(self, port, name, next_break_minutes):
        self.system = ARABIC_SYSTEM.format(name=name.strip())
        self.tts_model = TTS_MODEL
        self.tts_voice = TTS_VOICE
        super().__init__(port, name, next_break_minutes)

    def generate_for_event(self, event, payload):
        text = self.generate_message(self.system, payload)
        if not any("\u0621" <= char <= "\u064a" for char in text):
            raise RuntimeError("GPT-OSS returned no Arabic-script text")
        if len(text) > 200:
            raise RuntimeError("Arabic message exceeded Orpheus's 200-character limit")
        return text

    def deliver_message(self, event, payload, text):
        try:
            self.speak_arabic(text)
        except Exception as error:
            print(f"[arabic tts error] {error}; using Arabic system speech")
            self.publish_message(text, voice_language="ar")
        else:
            print(f"[tts:orpheus] Arabic audio played with voice '{self.tts_voice}'")
            self.publish_message(text, speak=False)

    def speak_arabic(self, text):
        play_orpheus_wav(
            self.client,
            self.tts_model,
            self.tts_voice,
            text,
            "orpheus",
        )
