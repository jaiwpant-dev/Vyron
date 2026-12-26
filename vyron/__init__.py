"""VYRON - a personal desktop-automation agent for Windows.

Alpha 0.16.1: STT language fix - Whisper language pinned (Auto/Hindi->hi, English->en) so Hinglish is never misheard as Turkish gibberish, verbose_json detected-language check with one Hindi retry then ask-to-repeat, garbled foreign turns quarantined from conversation context so typed messages stay clean, replies locked to Hinglish/English/Hindi with provider fallback. Over Alpha 0.16.0: Phase 1 conversation quality - separate identity/personality and conversation path, context from persisted chat history with older-turn summary, adaptive reply length (typed full/long when needed, spoken short summary), language-matched Hinglish/English/Hindi, no 800-char typed cap; NVIDIA Build added as second brain (Groq primary, NVIDIA fallback, Gemini last). Over Alpha 0.15.0: UI design specification - light theme, fixed sidebar, welcome orb, dedicated Chat/Tasks/History/Settings pages and Execution Monitor view, persisted settings. Over Alpha 0.14.1 proper chat-first layout - window fits the available screen area so the taskbar never covers the composer, local SQLite chat history behind a sliding sidebar (new/switch/delete/clear), compact orb header, Process panel hidden until toggled, minimal composer. Over Alpha 0.14.0 UI overhaul and 
Alpha 0.13.1: spoken-reply fix - greetings like 'kya haal hai' are chat never status, TTS speaks only the reply (no Done/version/alpha metadata), transcript shown as 'Heard you', garbled transcripts ask for a repeat, chat prompt answers the exact question. Over Alpha 0.13.0 conversational layer - the existing free-tier brain (Groq working, Gemini fallback order unchanged) also chats naturally in Hinglish/English with short session memory (last 8 turns, clearable), varied local greetings offline, honest unsupported-action replies; chat executes nothing. Over Alpha 0.12.1 regression fix (follow-up mic only after voice commands, wake ack never queued, one microphone owner, fewer false wakes, self-check) over Alpha 0.12.0 active wake word ( instant ack sound + rotating spoken ack, best Windows voice, follow-up listening window, barge-in) over Alpha 0.11.2 microphone selection - probe every real input device, loudest channel, saved choice, gain normalization; over Alpha 0.11.1 voice deep-fix - microphone sample-rate fallback
with resampling (Windows devices that reject 16 kHz), live
microphone level bar, adaptive silence threshold, wake-word
download progress with stall timeout and retry, honest stage
errors with hard timeouts, and a voice self-test diagnostic
(python -m vyron.voice_check) - over Alpha 0.11.0 local
"hey VYRON" wake word (off by default, on-device only), silence
auto-stop, anti-stuck watchdogs, short spoken replies, and the
Alpha 0.10.2 hero-orb dashboard -
allowlisted apps, folders, websites, web search, system
information, browser operation (YouTube play, first Google result,
read current page), confirmation-gated inside actions (GitHub
repository creation, typing a draft, sending a chat message after
explicit confirmation of the exact text and page), and push-to-talk
voice (Groq Whisper speech-to-text, offline Windows
text-to-speech), and natural conversation.
"""

__version__ = "0.16.1-alpha"
__all__ = ["__version__"]
