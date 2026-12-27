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

# Every script the app writes is a lesson: viewers should be able to do it themselves afterwards.
TEACHING_VOICE = (
    "Write it as a friendly tutorial, not a demo or a showcase: teach the viewer step by step so they can do it "
    "themselves after watching. Talk to one viewer as 'you' (aap) in a warm, happy, personal voice, like a teacher "
    "who enjoys the topic and is smiling. One idea per sentence, simple everyday words, say why each step matters, "
    "and end with a one-line recap of what they learned. No hype words and no 'watch this demo'."
)
