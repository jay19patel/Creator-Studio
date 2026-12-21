"""Single source of truth for video content tags — used by the manual
dropdown on /channel, the LLM auto-tagger in app/llm.py, and the response
breakdown. Keep this list in sync with any UI/prompt that mentions tags.
"""

VIDEO_TAGS = ["untagged", "funny", "tutorial", "trading", "vlog", "educational", "other"]
