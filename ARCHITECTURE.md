# AJ JARVIS architecture

The Windows dashboard runs in an embedded Edge WebView2 window. Its HTML, CSS, and JavaScript ship inside the application. The Python backend exposes named operations through pywebview. The dashboard does not start a public web server.

| Component | Responsibility |
| --- | --- |
| `jarvis/app.py` | Conversation state, local commands, workspace selection, notes, passage search, activity, speech, and launching the overlay |
| `jarvis/providers.py` | Endpoint validation, Windows Credential Manager, model discovery, chat completions, and Anthropic Messages |
| `jarvis/routing.py` | Screen intent detection, question complexity and one-shot JPEG preview |
| `jarvis/windows_control.py` | Allowlisted native app launch, window lookup and activation |
| `jarvis/workspace.py` | Workspace-relative paths, text-file checks, backups, version checks before edits, document extraction |
| `bridge/openskydive_bridge/providers.json` | Shared provider metadata for the dashboard, source overlay, and bridge |
| `src`, `src-tauri`, `bridge` | Upstream overlay UI, native host, computer-use agent interface and permission gates |
| `jarvis/index.html`, `ui.js`, `style.css` | Local desktop dashboard and animated core |
| SQLite | Preferences, approved notes, full-text document passages and bounded activity metadata |

Local commands dispatch to fixed operations. General chat goes to the active model with up to twelve prior messages from the current session. Only an explicit attachment includes a library passage or memory. Saving a model or starting a new chat clears conversation context.

The distribution bundles the published openSkydive 0.3.4 Windows executable and its runtime. The dashboard starts a separate per-provider overlay profile. Groq, NVIDIA, Together AI, and custom endpoints use the released engine's custom-server route. A source rebuild also lists the three new providers directly. Endpoint and credential changes take effect on the next overlay launch. Quit an active overlay from its tray menu before switching its provider.

Desktop execution stays in the upstream native engine, including its screenshots, action previews, pause and stop controls, and task history. Dashboard workspace restrictions apply to the dashboard file editor. The desktop overlay has the broader capabilities of applications accessible to the Windows user.
