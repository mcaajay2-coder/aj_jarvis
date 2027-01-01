# Development status

The Windows build includes a working dashboard and the published native computer-control engine. Launch `Start AJ JARVIS.cmd` or `release\AJ JARVIS\AJ JARVIS.exe`.

| Area | Delivered |
| --- | --- |
| Providers | Eleven selectable routes including Groq, NVIDIA NIM, Anthropic, Gemini, OpenRouter, OpenAI, Together AI, DeepSeek, Ollama, LM Studio and custom. Discover or enter a model, save or forget a key, switch models, record response latency and reported tokens. |
| Local system | Workspace file listing, text creation, editing with diff confirmation, backups, direct Windows launches and switching for Teams, Office apps, Chrome, Edge, VS Code, WhatsApp, Notepad and Calculator, CPU and memory readings. |
| Computer control | Key-free overlay demo, Dry run, Act, Guide, native tray, live task controls and the upstream screen/voice options. |
| Voice | Windows dictation, read aloud, interruption of speech output, and an explicitly activated 30-second local “Hey Jarvis” listener. Recognition depends on installed speech languages and microphone hardware. |
| Knowledge | Import PDF text, Office files, Markdown, and source text. Local SQLite full-text search returns named passages. The user chooses a passage to attach. |
| Memory | Add, edit, remove, export, and attach local notes. Chat history is session-only. |
| Packaging | Project-local source launcher and Windows onedir distribution with native engine and its original third-party notices. |

Automatic routing selects Windows, Groq or NVIDIA by task. Supported quick-launch buttons remain available while the assistant waits for a model. Screen analysis uses a one-shot primary-screen preview. The native overlay keeps separate permissions, model profiles and voice settings.

Future work includes semantic vector retrieval, spending limits, Groq Whisper, persistent wake listening, scheduled workflows, Office/email integrations and mobile access.

Cloud inference, multilingual speech accuracy and model-driven real desktop input require separate live validation. No cloud account credentials ship with this project.
