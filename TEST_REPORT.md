# AJ JARVIS verification

## Shorter messages, pauses and RAM

All 73 dashboard tests passed. New ones cover long chats, empty and oversized messages, a sentence with a pause in the middle, and the RAM reading. On this PC the RAM reading took 0.31 seconds in one run, against 12.4 seconds for a first version that used psutil. The longer pause and the second listening turn were not run with a real microphone, and no live model call was made.

## Answers from the web

All 69 dashboard tests passed. New ones cover the answer and its sources, a look-up when the model answers a dated question from memory, a restart into a waiting update, headlines, no connection, a busy model, and pages that contain instructions. The first live question in the installed app took 28.6 seconds and found no date: some IPv6 addresses of Bing did not answer (9 of 39 connections; none of 39 on IPv4), and only headlines were read. Jarvis now tries IPv4 first, limits each connection to a second and reads the best pages. Six real searches without a model then took 2.7 to 4.6 seconds, one run each, while the tests ran beside them. The same question in the installed app then gave the right date and city with two sources in 5.6 seconds, in one run. Tamil answers, voice and other questions were not run with the model.

The setup steps in the README were run in a fresh clone from GitHub, with an existing 7z.exe given by path: setup and packaging both finished. The app built there was not opened, and the `winget` installs were not run.

## Browser tabs and the floating assistant's fast path

All 57 dashboard tests and 13 new bridge tests passed, with 545 neighbouring bridge tests (3 skipped). The patched engine session also ran under the bundled Python with a stand-in Jarvis: a two-step request finished with no desktop model call, and Dry run and confirm-every-step never reached Jarvis. Reading six real Chrome tabs took 0.86 seconds in one run. No real tab was closed and no real floating-assistant request was run.

In 20 earlier local runs with a model call, 868 of 1,666 seconds went to the desktop model, 340 to screen steps and 210 to pauses.

## Planner, voice and redesign

All dashboard tests passed. They cover the planner, its fallback model, skill limits, the theme and song rules, quiet voices after Jarvis speaks, and confirmation of planned messages. The local listening loop ran in Windows PowerShell with a stand-in recognizer: noise no longer ends a turn. Seven views of the page were rendered in headless Edge with a stand-in API.

An early version of one test reached Groq with the saved key and the text “open Notepad and write a poem”. Tests now block that. Not run: a real microphone turn, planning accuracy and speed on live Groq, and each skill on the real desktop.

## Direct Teams messages and task handoff

All 42 dashboard tests passed. They use a stand-in Teams window and a loopback socket, so no test reaches the real Teams or a running engine. On the installed Teams, without typing, Jarvis found 25 chat rows, matched the user's own chat once and read the message box. A full row scan took 0.57 seconds and the message box 0.79 seconds, one run each.

Writing to the Teams box through UI Automation had no effect, so Jarvis types into it instead. Typing and pressing Send in the real Teams were not run. The handoff to a real engine was not run because its MCP switch is off. scripts/test.sh was not run: only the dashboard, its packaging script and documents changed.

## Shared desktop settings

The dashboard source is local to the AJ Jarvis worktree and absent from main. Before the repair, the new regression test failed on the local baseline because reopening a session reused the previous model. The current tests simulate process launches and credential rotation. They do not submit desktop content or run an Act task.

| Check | Result |
| --- | --- |
| `.venv/Scripts/python.exe -m unittest jarvis.test_app` | 26 passed |
| `node --check jarvis/ui.js`, `npx tsc --noEmit`, `git diff --check` | All exited successfully with no diagnostics |
| `npx vitest run tests/welcomeView.test.ts tests/plansNotYet.test.ts` | 101 passed |
| `bridge/.venv/Scripts/python.exe -m pytest -q bridge/tests/test_model_config.py` | 87 passed, 13 skipped |
| `.venv/Scripts/python.exe .local/unified-smoke.py` | Packaged startup preference, route selection, generated-image OCR, volume, brightness and status passed |
| `.local/install-unified.ps1` | Installed files matched the build. Verified the current Google and next OpenRouter session labels with the original overlay still running. |

The full scripts/test.sh suite was not repeated for this dashboard-only change. Earlier on this Windows machine the full overlay run left four timing failures and a settings snapshot mismatch after focused reruns. Full bridge and build-script runs were stopped for runtime, and two redaction timing checks failed. Cargo test and Clippy were unavailable without Cargo. CI-only actionlint, Jiuwen, driver patch tests, Linux Xvfb replay, Linux remote safety, macOS WebKit and macOS live checks were not run for this dashboard change. No live provider switch or real desktop task was attempted because the existing Act session was kept intact.

## Provider repair

All 18 regression tests passed. An isolated packaged dashboard switched rapidly between Groq and NVIDIA and saved, read and removed a temporary Windows credential. The installed executable matched the tested build.

Groq had a saved key paired with an NVIDIA model. After correcting the profile to `openai/gpt-oss-20b`, two live arithmetic checks returned the expected answer in 0.61 and 0.68 seconds. NVIDIA had no saved key, so authenticated vision inference remains unverified. These results supersede the initial setup checks below.

## Windows control and provider checks

The updated dashboard passed 17 regression tests. Windows confirmation now checks the foreground window and recognizes the Calculator app inside its Windows host. An existing application in the background gets a separate status. The dashboard uses the bridge's guarded activation helper, which skips the request if focus changed during startup.

For each of the following commands the WebView2 test submitted the prompt and independently checked the Windows foreground process. The checks used actual installed applications. No messages were sent.

In a separate installed-build check, Windows denied a background activation request and the dashboard accurately reported that Teams stayed in the background. Repeating from the focused dashboard brought Teams to the foreground in 4.97 seconds. The five runs below used the source dashboard. Windows can still decline a foreground request.

| Command | Observed foreground | Elapsed |
| --- | --- | ---: |
| Open Calculator | Calculator | 5.73 s |
| Open Microsoft Teams | Teams | 1.84 s |
| Switch to Calculator | Calculator | 0.64 s |
| Hey Jarvis, please open Notepad | Notepad | 4.73 s |
| Teams open pannu | Teams | 1.23 s |

These five trials had a median of 1.84 s. They include UI rendering and polling. The preceding run reported background windows on four of five attempts. A separate run verified ten temporary note writes, ten file listings, ten system status responses and ten date/time responses. Median backend times were 49.60, 19.13, 33.38 and 0.15 ms respectively. File content was checked on disk. The status check compared total RAM and the date check compared the local date.

No Groq or NVIDIA credential was available during setup. The Groq model catalogue returned HTTP 401 to an unauthenticated request. NVIDIA returned 33 public models, including the updated suggested vision model. Neither check establishes authenticated inference. The **Test model** action tests a live model with synthetic content when a key is available.

## Automatic routing update

All 14 dashboard tests passed. The new tests cover Groq reasoning effort and context, NVIDIA image payload isolation, offline Windows commands during a pending model request, missing credentials, provider failures, and resuming NVIDIA after saving Groq. A WebView2 smoke test with simulated providers and a generated test image exercised both discarding and submitting a preview. The discard path made zero additional API calls.

Median backend dispatch times over 30 local calls were 0.008 ms for a greeting, 0.025 ms for the local time and 33.149 ms for system status. These measurements exclude window rendering, app startup and network calls. Cloud speed and accuracy require live account testing.

## Earlier baseline

Tests ran on the Windows x64 project machine with Python 3.12.10, Node 24.15.0 and the openSkydive v0.3.4 release.

| Check | Result |
| --- | --- |
| Dashboard regression suite | All 10 tests passed with `.venv\Scripts\python.exe -m unittest jarvis.test_app -v`. Covers offline note creation, readback, overwrite refusal, diff approval and cancellation, backups, stale edits, Windows path boundaries, persisted memory, searchable imports, provider routing, exact launch intent and recovery of a real overlay profile stored in the original demo folder. |
| Local application launch | Before the change the dashboard returned no command match for “open microsoft teams”. The new Windows route launched Teams and detected its window in 1.02 seconds in one run. This measures window visibility, not readiness of individual chats. |
| Windows Credential Manager | A disposable credential passed the save, lookup and removal round trip. The test generates its value at runtime. |
| Provider contract | A loopback HTTP fixture served model discovery and two chat turns, including prior context and usage metadata. Starting a new chat cleared prior context. |
| Office imports | A DOCX paragraph, a PowerPoint slide title and an Excel cell were extracted from newly created documents and checked against their original text. |
| Dashboard interaction | The WebView2 UI smoke test sent a create-note command through the composer, read the success reply and opened Workspace, AI providers, Computer control, Personal memory, Knowledge and Activity. |
| Native engine | The release checksum matched `ef45e45d9e42da41e360bbaa99d829bff3429052ce8a0055db65611c5224b66f`. With the demo profile, the bundled `--doctor --json` reported model, model key and agent runtime OK. The optional PyTorch accelerator was off. The bridge's key-free dry-run script emitted four step events followed by `done`. |
| Packaging | Built with PyInstaller in windowed onedir mode. The packaged executable opened a native window and Windows UI Automation found the dashboard greeting. |
| Source overlay build | `npm.cmd ci` and `npm.cmd run build` passed, including TypeScript checking and Vite production bundling. |
| Upstream UI tests | The full Vitest run had 2,868 passes and six failures. The two targeted provider-list snapshots were regenerated and inspected. They add only the three new provider names. A repeat of the 25 screen tests had 21 passes, three 30-second bar-render timeouts, and one settings snapshot timing mismatch. |
| Upstream Python bridge | The focused model configuration, protocol, permissions, input arbitration and redaction suites had 646 passes, 13 skips and three redaction timing failures. Two timing failures persisted on a dedicated redaction rerun. The full upstream bridge run was stopped at 5% and has no overall result. |
| Upstream build scripts | `py -3.12 -m unittest discover -s scripts/tests` ran 235 cases with 21 errors and 50 skips. License-fixture setup invokes Cargo, which is absent on this machine. |
| Rust | Cargo tests and Clippy were unavailable. The packaged application uses the published Windows engine. |

Live cloud inference, live model-controlled clicks, and spoken recognition with Ajay's microphone were not exercised. The shipped build can use a provider after the user selects an accessible model and supplies any required key. The mock HTTP test does not measure external provider compatibility, account access, quota, or multilingual speech accuracy.


## Direct YouTube search on Windows

The added regression test failed against the prior local dashboard. The dashboard is absent from upstream main. After the change the following checks ran.

- `.venv/Scripts/python.exe -m unittest jarvis.test_app` ran 31 tests, OK.
- From bridge, `.venv/Scripts/python.exe -m pytest -q tests/test_website_commands.py` printed 331 passed, 3 skipped (platform-specific cases).
- `.venv/Scripts/python.exe .local/yt-live.py` matched both Chrome tab titles via Assistant.ask with model requests disabled. The second window was in the background. These runs checked titles only, without testing playback, speech recognition or full page rendering.
- `bridge/.venv/Scripts/python.exe qa/release/speed_profile.py --out YouTube-speed.html Direct=.local/yt-profile` produced [the profile](YouTube-speed.html). Two direct searches, no instrumented prior version. Different queries and browser state make the timing difference inconclusive. There is no measured speedup ratio.
- `.venv/Scripts/pyinstaller.exe --noconfirm --distpath build/youtube --workpath build/yt-work "AJ JARVIS.spec"` built successfully. The first packaged startup exposed missing spoken JSON data. Copied the two files into the staged build and updated both packaging definitions. `.venv/Scripts/python.exe .local/yt-smoke.py` then printed PASS for packaged shared history, memory, startup preference, OpenRouter selection, synthetic local OCR, volume, brightness and status. Installed files verified by SHA-256. The full installer was not regenerated after copying the data. `git diff --check` printed no issues.
- No new full scripts/test.sh run. The focused Python suites covered changed code. Earlier full bridge run stopped early, Vitest had timeouts and a snapshot failure, and Cargo was unavailable. No new cloud inference, live advanced overlay task, microphone, cross-platform or additional window switching tests for this search change. The already running apps were left open as their idle state could not be verified.

## Installed Windows UI verification after restart

Restarted AJ JARVIS and openSkydive. The first two searches opened matching Chrome titles. The original observer expected chrome.exe while the UI returned Chrome, so the first dashboard timing was discarded. Minimize and restore exposed an off-screen WinForms child. Added a regression case for the observed displacement and rebuilt the dashboard. Alt + Space from Chrome restored visible chat and accepted typing after minimizing.

- `.venv/Scripts/python.exe -m unittest jarvis.test_app` ran 32 tests, OK. The new case failed before the repair. `git diff --check` was clean.
- `.venv/Scripts/pyinstaller.exe --noconfirm --distpath build/restore --workpath build/yt-work "AJ JARVIS.spec"` printed Build complete. Installed EXE hash verified.
- `bridge/.venv/Scripts/python.exe qa/release/speed_profile.py --out YouTube-installed.html Dashboard=.local/yt-installed/Dashboard Floating=.local/yt-installed/Floating` generated [the installed profile](YouTube-installed.html). Each mode has one final run. The Windows route duration is rounded from the app display. Elapsed time includes UI automation and Chrome title polling. The remainder is unattributed. Searches differed, so the gap cannot establish a speed advantage. No playback or separate advanced overlay commands tested. No repeat of the full upstream suites described above for this Windows-only dashboard change.

## Quick actions, video and voice

The initial two new tests reported one failure and one error before implementation. After implementation the following checks ran.

- `.venv/Scripts/python.exe -m unittest jarvis.test_app` printed 36 tests, OK. Included an isolated, simulated Google MCP handshake and tool calls, disconnected-state handling, synthetic voice events, local actions and first video parsing.
- `node --check jarvis/ui.js` and `git diff --check` produced no diagnostics. PyInstaller with `--distpath build/agent --workpath build/yt-work "AJ JARVIS.spec"` completed. Installed executable and UI hashes verified.
- Dashboard checked free space and opened a Python tutorial. Alt + Space showed the shared thread. Tanglish GitHub search returned FastAPI repositories. Floating chat opened an Excel tutorial. Both YouTube players started advertising. The title was observed before the actual tutorial, so this does not verify the first frame of the lesson. Browser UI inspection timed out once before screenshot verification.
- `bridge/.venv/Scripts/python.exe qa/release/speed_profile.py --out Jarvis-playback.html Dashboard=.local/first-video/Dashboard Floating=.local/first-video/Floating` produced [the installed playback profile](Jarvis-playback.html). One run per mode. Lookup and launch times are rounded UI readings. Remaining time includes polling and Chrome title detection. Different videos, ads and browser state mean the difference could be noise. There was no earlier first-video feature to compare.
- `.venv/Scripts/python.exe .local/test-speech.py` returned READY, WAKE and TEXT What time is it from synthetic Windows WAV input. `.venv/Scripts/python.exe .local/speech-flow.py` printed PASS for synthetic wake, question, Windows answer and speech synthesis. The installed microphone listener reported ready and the Windows Run entry was verified. Playing synthetic speech through the PC speaker did not trigger an observed turn. User microphone accuracy and the next Windows login have not been verified. The PC was not rebooted.
- The Apps UI showed both connections. No OAuth client was supplied, so no live Google login or data retrieval. No full upstream rerun, cross-platform suite, live desktop agent or cloud reasoning run for this Windows dashboard change. Prior full-suite limitations are recorded above.

## Tamil, local requests and a question bank

Windows 11, 1 January 2027. `jarvis/questions.txt` now holds 218 requests from basic to high level. Nothing in these measurements was carried out on the PC.

- `.venv/Scripts/python.exe -m unittest jarvis.test_app`, split over four processes: 83 tests, all passed. `node --check jarvis/ui.js` printed nothing.
- `.venv/Scripts/python.exe scripts/jarvis-eval.py`: 156 of 156 requests meant for the PC part were right, and none of the others was taken for a command. The rules were adjusted to this list, so the blind tests say more: two sets of sentences that the rules had not seen gave 77 right, 36 left to the model and none wrong. Both sets are now in the list.
- The same script with `--model`, one call per request. After the first round it also checks the language of the answer. One run per request, so a difference of one or two is noise.

| Model | Before, all its requests | After, mostly the ones that failed |
| --- | --- | --- |
| openai/gpt-oss-120b (used first) | 20 of 21 | 8 of 9 |
| qwen/qwen3.8-27b | 9 of 21 | 17 of 18 |
| openai/gpt-oss-20b | 9 of 20 | 14 of 17, and one miss was a fair answer that the list was too strict about |

- What the measurement found: Qwen was never told the form of a step, so every request that needed one failed. English questions were answered in Tamil. Sums were looked up online. A song title that is an ordinary Tamil word was not seen as a title, which the PC part now reads by itself. Median answer time was 0.4 to 0.9 s.
- Known miss: gpt-oss-20b lowered the volume for "வால்யூம் ரொம்ப கம்மியா இருக்கு" (it is too low). It is used only when the first model is busy.
- Whisper on five public Tamil recordings (FLEURS): letter errors fell from 19% with the earlier model and hint to 12% with whisper-large-v3. Three English sentences from a synthetic Indian voice came back right.
- A check of the system performance took 1.2 s and an installed-app question 0.1 s, one run each.

Not run: a real microphone, a Tamil Windows voice (none is installed on this PC), real changes of brightness, volume, Wi-Fi or Bluetooth, and the full `scripts/test.sh`, as this change is limited to the dashboard.

## Hey Jarvis and a window that stays out of sight

Measured with 242 clips made with five Windows voices, two of them Indian, at several speeds, levels and noise. The clips also served to choose the limits, so expect a little less in a real room.

| Listener | Phrase heard | Woke at ordinary sentences | Woke at sentences made to sound alike |
| --- | --- | --- | --- |
| Before: Windows speech, a fresh one for each clip | 82 of 82 | 29 of 60 | 66 of 100 |
| openWakeWord alone at 0.5 | 69 of 82 | 0 of 60 | 8 of 100 |
| Now: both, the shipped code | 79 of 82 | 0 of 60 | 14 of 100 |

- After two to four minutes of silence, talk or loud talk, the shipped code heard 60 of 60 phrases.
- A test copy of the app with an empty profile and a sound file for the microphone: started hidden, opened 0.1 s after the phrase and hid again when nothing followed. The minute was shortened to 12 seconds for this run.
- Why the phrase failed on the real microphone is not proven. The old listener was running on the right microphone. It closed the microphone at every noise, gave up for good after one error and left no trace of a near miss. All three are changed.
- Not run: a person's voice, a headset change and sleep on the real PC.

## Mixed Tamil and English speech

30 short requests, 22 spoken by two open Tamil voices (Piper, Rasa) and 8 by two Indian English Windows voices, with light noise. A clip counts when every name in it is right.

| Groq model and setting | Clips | Right as heard | Right after the corrections |
| --- | --- | --- | --- |
| whisper-large-v3, before | 14 | 3 | 7 |
| whisper-large-v3 with the example sentence | 7 | 3 | 6 |
| whisper-large-v3-turbo with the example sentence | 30 | 18 | 22 |

- On the 7 clips that both settings of the first model heard, the old way got 0 right, the example sentence alone 3, and both together 6.
- The free plan allows 100 clips a day per model. The measurement reached it, so the first model has no numbers for the other clips, the English ones among them.
- The corrections were written after seeing these results, so a name they do not know will do worse.
- The same turbo model on this PC's processor needed 38 s for one sentence, so there is no offline fallback for Tamil.
- Planner, nine new requests and one older, one run each: gpt-oss-20b 9 of 10, qwen3.8-27b 6 of 6, gpt-oss-120b 3 of 5 before its free limit ended. One miss had the uncorrected name, one opened Claude twice, which the code now prevents.
- Not run: a person's voice, and a real prompt handed to Claude, ChatGPT, Copilot or Perplexity.

## Sarvam AI for speech

- Written from Sarvam's documentation of 2 January 2027 (saaras:v4 in codemix mode, bulbul:v4-flash and bulbul:v3). The unit tests use made-up answers.
- With a real key Sarvam answered every request with HTTP 402, no credits. So its accuracy in Tamil and Tanglish and its speed are not measured. **Test Sarvam** in Voice checks the key, the voice and the recognition.
- While writing this, one faulty test reached Groq with an empty clip, which Groq refused. All speech services are now blocked in the tests.
- A conversation on 2 January ran on Groq for that reason. It showed "Thank you for watching" and "Amara.org" for sounds without words, a Google search for youtube.com, and Mute for the song title பேசாமலே. The voice check found a voice in all 30 speech clips, also at a tenth of the level, and in none of 28 clips of noise, hum and taps. In heavy noise at least two of the 30 speech clips fell below its limit. Speech from a video or a television still counts as a voice.

## Messages, context and memory

- WhatsApp 2.2649.103.0 was examined on 2 January 2027: reading its page takes 0.02 to 0.1 s, a search result appears in 0.07 s, and a chat opened in 1.3 s. A draft was typed in the owner's own chat and removed. Nothing was sent.
- Seven made-up requests went to the planner once each, with no step carried out: 7 of 7 right. They include “Hi!” as the answer to Jarvis's own question, and “him again” for the last recipient. Groq's limit per minute moved some of them to the second and third model.
- Unit tests use stand-in windows: a wrong chat, a similar name, several matches, a draft, and another app in front all end without Send.
- The owner then sent the first real Teams message by voice. The sending took 2.0 s. Two spoken questions before it, one to confirm and one about the name, took most of the two minutes.
- After that the chat is found first and one short question is left. A turn is written down from half a second into its closing pause, and the voice check, 1.2 s on its first use, loads at the start.
- Not run: a real WhatsApp message, and the spoken turn after these changes.

## Hearing a turn whole, and Hey Moose (2 January 2027)

Computer voices only. No real voice and no speech service took part.

| Check | Before | After |
| --- | --- | --- |
| Microphone gives sound after a turn starts | 0.2 to 1.9 s (4 starts) | already open |
| Sentence kept whole, loud and soft voice, in a quiet room, with a fan, with music, with a far voice | the turn did not end within 6 s beside a fan or music | 228 of 240 on the samples used to tune it. It ends 0.5 to 1.7 s after the last word, and about 4 s when a far voice goes on beside a soft one |
| “Hey Moose” or “Hello Moose”, voices left out of training | none | 166 of 180 |
| Other short calls that pass the small model, before Windows speech checks them | none | 32 of 840 |

“Hey moon” still passes for “Hey Moose”. “Hey Dog” was tried first: Windows speech heard 3 of 50. Not checked: how well Gemini writes down speech, a real voice, and the whole Hey Moose conversation in the installed app.
