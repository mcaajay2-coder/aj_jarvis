# Windows requirements

The runnable build targets x64 Windows with Edge WebView2 Runtime and .NET Framework 4.8. The packaged folder includes the assistant's Python runtime and the native desktop engine. Keep the executable, `_internal`, and `engine` folders together. A microphone and installed Windows speech recognizer are needed for speech input. Available speech languages depend on the installed Windows components.

Cloud conversations need connectivity, an API key and a model available to that account. Screen-driven automation needs a model that accepts images and tool calls. A chat-only model can still serve dashboard conversations. Ollama and LM Studio need a separately running local server with a loaded model. Local commands, workspace editing, saved memory and document search run without a model.

Rebuilding the dashboard uses Python 3.12, uv and the packages pinned in `jarvis/requirements.txt`. Fresh extraction of the native engine needs a 7-Zip executable with NSIS support. Rebuilding the Tauri engine from source additionally needs the upstream Node, Rust, MSVC and Windows SDK toolchain described in the upstream README.
