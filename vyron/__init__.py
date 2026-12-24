"""VYRON - a personal desktop-automation agent for Windows.

Alpha 0.11.0: local "hey VYRON" wake word (off by default,
on-device only), silence auto-stop, anti-stuck watchdogs, and short
spoken replies, over the Alpha 0.10.2 hero-orb dashboard -
allowlisted apps, folders, websites, web search, system
information, browser operation (YouTube play, first Google result,
read current page), confirmation-gated inside actions (GitHub
repository creation, typing a draft, sending a chat message after
explicit confirmation of the exact text and page), and push-to-talk
voice (Groq Whisper speech-to-text, offline Windows
text-to-speech), and brief greeting/chat replies.
"""

__version__ = "0.11.0-alpha"
__all__ = ["__version__"]
