"""Voice layer: push-to-talk and local wake word (Alpha 0.11.1).

Recording (sounddevice), Groq Whisper speech-to-text for commands
only, offline Windows text-to-speech for short replies, and local
sherpa-onnx keyword spotting for "hey VYRON". Wake listening is off
by default; standby audio is processed on-device and discarded,
never recorded or sent anywhere. Authorised-speaker checks arrive
in a later phase.
"""
