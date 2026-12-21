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
