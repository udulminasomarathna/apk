# Kivy AI Chat

A mobile-friendly Kivy chat app for Groq with:
- multiple chats and persistent memory
- coding mode with a different system prompt
- model profile switching with automatic Groq model discovery
- image attachment support
- first-run API key dialog with local save
- desktop voice input and text-to-speech buttons when optional packages are installed
- open-app shortcuts on desktop (`open chrome`, `launch calculator`, etc.)
- Buildozer-ready spec

## API key storage
Use the in-app **Groq API key** dialog. The key is saved in the app's private local data folder, so you only enter it once.

## Run on Windows
```bash
pip install -r requirements.txt
python main.py
```

If you want voice input or text-to-speech on Windows, also install the optional extras:
```bash
pip install SpeechRecognition pyttsx3
```

## Buildozer
```bash
buildozer init
buildozer -v android debug
```
