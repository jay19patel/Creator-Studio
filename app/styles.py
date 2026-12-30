"""Script-to-video style presets. Each maps to a render template that
app/tasks.py::task_render_script_video will dispatch to once implemented."""

SCRIPT_VIDEO_STYLES = {
    "tutorial": "Step-by-step screen-recording style, numbered on-screen captions",
    "sci_fi": "Dark background, neon kinetic typography, synthetic VO",
    "explainer": "Whiteboard/illustration style with simple narration",
    "trading_breakdown": "Chart overlays with highlighted entry/exit annotations",
    "listicle": "Fast-cut numbered points, bold captions, upbeat music bed",
    "news_breakdown": "Headline + key facts overlay, fast-cut, source citation on screen",
}

LANGUAGES = {
    "hinglish": "Hinglish: simple everyday Hindi written in English letters",
    "hi": "Hindi in Devanagari script",
    "gu": "Gujarati in Gujarati script",
    "en": "simple English",
}

# Every script the app writes is a lesson: viewers should be able to do it themselves afterwards.
TEACHING_VOICE = (
    "Write it as a friendly tutorial, not a demo or a showcase: teach the viewer step by step so they can do it "
    "themselves after watching. Talk to one viewer as 'you' (aap) in a warm, happy, personal voice, like a teacher "
    "who enjoys the topic and is smiling. One idea per sentence, simple everyday words, say why each step matters, "
    "and end with a one-line recap of what they learned. No hype words and no 'watch this demo'. "
    "Keep every sentence under 14 words so it is easy to say in one breath. In Hindi or Hinglish write the way friends "
    "really talk: simple spoken Hindi with the usual English tech words, correct gender and verb endings, never bookish "
    "or word-for-word translated Hindi, and spell a word the same way every time (hai, mein, nahi, yeh)."
)

# Second pass over a Hindi / Hinglish script: small local models get verb endings and word order wrong.
HINDI_EDIT = (
    "You are a native Hindi speaker who edits scripts for a popular Indian tech teacher. Rewrite the script below so it "
    "sounds like a friend talking, in the same language and the same letters. Fix every wrong verb ending, gender and word "
    "order, and every phrase nobody says aloud (\"terminal khulo\" becomes \"terminal kholiye\", \"job success ho gayi\" "
    "becomes \"kaam ho gaya\"). Use aap and the -iye form all the way through. Keep common tech words in English. Do not add "
    "steps or facts. Keep the hook first, the recap last, one sentence per line and about the same length. "
    "Reply with only the script, no markdown.\n\n"
)
