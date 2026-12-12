# Product Plan: Vocaloom

> **Vocaloom**, a voice and conversation studio, built on a fork of Voicebox.

> Fork: `OffordHub/voicebox` · Based on upstream Voicebox **v0.7.0** (2026-11-27) · Working branch: `dev`
> Last updated: 2026-11-30

This plan adds our features on top of Voicebox. Everything is built on the `dev` branch and
merged into `main` only through reviewed pull requests.


## 0. Decisions so far

| Topic | Decision |
|---|---|
| Product name | **Vocaloom** (positioning: a voice and conversation studio) |
| A voice | **Persona**, created either as a **Quick Persona** (one clip) or a **Detailed Persona** (guided, multi-section) |
| Stories | Renamed **Scenes** |
| New section | **Conversations**: capture, speaker split, summaries |
| App shell | "Vocaloom" at the top left; "Account Name" with a settings icon at the top right |
| Consent | Required checkbox with a stored timestamp ("This is my voice" or "I have this person's permission"); Detailed Personas also keep a spoken consent clip. Wording to be reviewed by a lawyer before sale |
| Export | Choose **full mixed soundtrack** or **one file per character**; clips numbered in order |

### Build order (updated 2026-12-01)
1. Fix stray words at the start of generations (clean samples) ✅
2. Voice quality track:
   a. Voiceprints and sample checks (wrong-person detection, consistency) ✅
   b. Style tags (incl. "Singing", excluded from speech cloning) and smart sample selection ✅
   c. Video and long-recording importer (with "who is this?" matching)
   d. Voice Coverage ring and checklist
3. App shell and naming (Vocaloom, Account Name, Personas, Scenes)
4. Scene editor: script box, edit lines, cut/duplicate, fade handles, clip volume, effects panel, export
5. Quick vs Detailed Personas
6. Conversations
7. Emotion palette (drag an emotion onto words)
8. Voice Color Mixer (calibrated from the Persona's own voice)

---

## 1. What Voicebox already gives us

| Our goal | Voicebox today | Status |
|---|---|---|
| Multiple voice profiles / avatars | Profiles with multiple samples, avatars, personalities, effects | ✅ Keep |
| Quick clone from one clip | Clone from an uploaded or recorded sample | ✅ Keep (becomes **Quick voice**) |
| Stitch voices into scenes | Stories: multi-track timeline editor | ✅ Keep and extend export |
| Transcription | Whisper (base → large/turbo), MLX on Apple Silicon | ✅ Keep |
| Claude, Cursor, Codex and other AI tools | MCP server (`/mcp`), REST API, OpenAI-compatible `/v1/audio/speech` | ✅ Keep, document, add Claude as LLM |
| Use Claude / OpenAI as the LLM | "Bring your own LLM" (any OpenAI-compatible endpoint) | 🟡 Works via OpenAI-compatible endpoints; add a Claude preset |
| Docker | `docker compose up` | ✅ Keep |
| Mac + Windows apps | Tauri desktop builds (Apple Silicon, Windows; Linux from source) | ✅ Keep |
| Audiobook / audio export | WAV, MP3, M4B with chapters | ✅ Keep |
| Voice design from a description | `qwen_voice_design` engine | ✅ Bonus |
| Guided "Deep define" profile | ❌ | **Build** |
| Style-aware sample selection | ❌ Combines *all* samples into one reference | **Build (required for Deep define)** |
| Self-check (feedback → what to re-record) | ❌ | **Build** |
| Numbers/dates/abbreviations spoken correctly | ❌ No text normalization | **Build** |
| Home screen: Clone / Translate / Transcribe / Stories | ❌ Sidebar only | **Build** |
| Translate / dub into other languages | ❌ (multilingual engines exist, no pipeline) | **Build** |
| Scene export for video editors | ❌ Mixed-down audio only | **Build** |
| Fine-tuning on a Deep-define profile | ❌ | **Research, later** |
| Mobile | ❌ (on upstream roadmap) | **Later** |

### Architecture refresher

- `backend/`: FastAPI server on `localhost:17493`. Engines in `backend/backends/` (one class per
  engine behind a `TTSBackend` protocol), business logic in `backend/services/`, HTTP routes in
  `backend/routes/`, SQLite models in `backend/database/models.py`.
- `app/`: the React interface (TanStack Router: `app/src/router.tsx`). Components per area in
  `app/src/components/`.
- `tauri/`: desktop shell. `web/`: browser build. `docs/`: documentation site.

---

## 2. Two ways to create a voice

### Quick voice (exists, light polish)
Upload or record one 10–30 s clip, as now. Intended for story characters and fast experiments.
Add a consent checkbox ("I have permission to use this voice").

### Deep define (new)
A guided wizard that records ~47 prompts across seven sections, scoring each take:

1. **Consent**: spoken statement, stored with the profile
2. **Phonetic coverage**
3. **Natural speech patterns**
4. **Emotional range**: neutral, curious, enthusiastic, thoughtful, emphatic
5. **Vocabulary diversity**: borrowed words
6. **Numerical expression**
7. **Natural cadence**: unscripted speech, transcribed automatically with Whisper

The prompts, quality scoring and sample-selection logic were prototyped in our standalone app
(`prompts.py`, `audio_tools.py`, `profile_store.py`) and port over directly.

**Backend changes**

- `ProfileSample` gains `section`, `style`, `prompt_id`, `quality_score`, `is_consent`
  (migration in `backend/database/migrations.py`).
- `create_voice_prompt_for_profile()` in `backend/services/profiles.py` currently concatenates
  **every** sample. Change it to select by style, then by quality, unscripted first, capped at
  each engine's useful reference length (~10–15 s). Profiles without tags keep today's behaviour.
- Generation requests gain an optional `style`.
- New endpoint for take-quality scoring, so the UI can say "too quiet / echoey / clipped" and
  ask for a retake.

**Frontend changes**: a `DeepDefineWizard` in `app/src/components/VoiceProfiles/`, reusing
`AudioSampleRecording.tsx`; a mode choice on the new-profile form; and a Style picker on the
generation form for Deep-define profiles.

---

## 3. Self-check

Learns from use which part of a profile needs work.

- Signals: regenerating the same or similar text (a retry), 👍/👎 with a reason.
- Each text is tagged with the sections it leans on (numbers, borrowed words, questions or
  exclamations, long sentences).
- When a section passes a threshold, the profile page shows: "Numerical expression keeps
  causing retries → redo 2 weak clips" or "→ record 6 bonus prompts".
- Backend: a `generation_feedback` table plus `services/self_check.py` (ported from the
  prototype). Retry detection reads the existing `generations` history.
- Frontend: rating buttons on generations, and a "Profile health" panel with a **Go fix it**
  button that opens the wizard at the right prompt.

---

## 4. Text normalization

Turn `$1,250.99`, `4:15 PM`, `March 3rd, 2027`, `18.5%`, `Dr.` and `e.g.` into words before
chunking, for every engine. Port `text_normalizer.py` to `backend/utils/text_normalize.py`,
English first (num2words also supports other languages). Add a toggle in Generation settings,
on by default, and show a "what will be spoken" preview in the UI.

---

## 5. Home screen

A new `/home` route as the landing page, with five large cards:

**Clone a voice** · **Speak** · **Translate / dub** · **Transcribe** · **Stories**

Each card opens the existing screen (or the new Translate flow). It also shows recent profiles
and stories. The sidebar stays for power users.

---

## 6. Translate / dub

Pipeline, assembled mostly from parts Voicebox already has:

1. **Transcribe** the source audio or video with Whisper, with timestamps per segment.
2. **Translate** each segment with the configured LLM (local Qwen3, Claude, OpenAI...).
3. **Speak** each segment in the target language with the *same* voice profile, using a
   multilingual engine (Chatterbox Multilingual, 23 languages; Qwen3-TTS, 10).
4. **Fit timing**: time-stretch each segment to its original slot (pitch-preserving stretch
   already exists for the OpenAI `speed` parameter).
5. **Export**: dubbed audio, SRT subtitles in both languages, and a muxed video via ffmpeg.

Multi-speaker videos: map each detected speaker to a profile, either Quick voices made from
the video itself or existing profiles.

New: `services/dubbing.py`, `routes/dubbing.py`, a `DubbingTab` UI, and a task-queue job
(the queue already exists).

---

## 7. Scenes for video editors

Stories already mix to WAV/MP3/M4B. Add:

- **Stems**: one WAV per track/character.
- **Subtitles**: SRT/VTT generated from story items.
- **Timeline files** for editors: FCPXML (Final Cut, DaVinci Resolve) and EDL (Premiere),
  placing each clip at its story position.
- A zip "scene pack" with all of the above.

---

## 8. Integrations

Already there: the MCP server (Claude Code, Claude Desktop, Cursor, Windsurf, VS Code), the REST
API, the OpenAI-compatible TTS API, and Docker. To add:

- A **Claude preset** in Bring-your-own-LLM (Anthropic exposes an OpenAI-compatible endpoint).
- **New MCP tools**: `translate`, `dub`, `create_story`, `export_scene`.
- **Setup guides** for Claude Code, Codex, Cursor and Docker in one "Connect your tools" page.

---

## 9. Voice models and commercial use

The fork's code is MIT, which allows selling. **Each model's weights have their own license**,
so the product must only enable commercially safe models by default.

| Engine | Weights license | Sellable? |
|---|---|---|
| Chatterbox / Chatterbox Multilingual / Turbo (Resemble AI) | MIT | ✅ (verify per model card) |
| Qwen3-TTS, CustomVoice, VoiceDesign | Apache-2.0 | ✅ (verify per model card) |
| Kokoro 82M | Apache-2.0 | ✅ |
| Whisper (speech-to-text) | MIT | ✅ |
| Qwen3 LLM (refinement) | Apache-2.0 | ✅ (verify) |
| LuxTTS | to verify | ❓ |
| HumeAI TADA | to verify (Llama-based) | ❓ |
| OmniVoice | CC-BY-NC | ❌ non-commercial (already labelled upstream) |

Action: add a `commercial_use` flag to the model registry (`backend/backends/__init__.py`), and a
"commercial-safe models only" setting that is on in the product build.

---

## 10. Product readiness (later)

- **Rebrand.** The MIT license requires keeping the copyright notice, not the name. Use our
  own name and logo; "Voicebox" is the upstream project's name.
- **Consent and safety.** Consent capture for both voice types, keep Chatterbox's Perth
  watermark, and keep the upstream `RESPONSIBLE_USE.md` terms.
- **Fine-tuning** for Deep-define profiles. Our metadata export (`file|transcript`) is the
  standard training format. Evaluate Chatterbox fine-tuning and Qwen3-TTS LoRA once
  30–60 min of profile audio is supported.
- **Mobile**: a companion app that talks to a desktop or hosted server.
- **Staying in sync with upstream.** Keep our changes in new files where possible, and merge
  `jamiepine/voicebox` releases into `main` regularly.

---

## 11. Build order

| Step | Deliverable | What you can try afterwards |
|---|---|---|
| 0 | Run Voicebox from source on the Mac Studio | The full app, running from our fork |
| 1 | Text normalization | Numbers, dates and money read correctly in every engine |
| 2 | Style-aware sample selection + sample tags | Better clones from multi-sample profiles |
| 3 | Deep define wizard | Guided recording inside the app |
| 4 | Self-check | Ratings, retry tracking, "Go fix it" |
| 5 | Home screen | New landing page |
| 6 | Translate / dub | Dub a clip into another language in your voice |
| 7 | Scene export | Stems + subtitles + timeline for video editors |
| 8 | Integration polish | Claude preset, new MCP tools, setup guides |
| 9 | Commercial-safe model gating, rebrand | First sellable build |

Steps 1–2 are small backend changes that make everything after them better. Step 3 depends
on 2. Steps 5–8 are independent and can be reordered.

### Step 0: developer setup on macOS (Apple Silicon)

Needs Python **3.12** (the project pins it), `just`, `bun`, and Rust (desktop shell only).

```bash
brew install python@3.12 just bun rust
git clone https://github.com/OffordHub/voicebox ~/Developer/voicebox
cd ~/Developer/voicebox && git checkout dev
just setup
just dev-web      # backend + browser UI (no Rust needed)
just dev          # backend + desktop app
```

---

## 12. Clean voice samples (stray-word fix)

Qwen3-TTS clones by continuing from the sample audio plus its transcript. When the two
don't match, it speaks the missing words before the requested text. Fix:

- `POST /samples/prepare` keeps the cleanest 8–20 s of a recording, cut only at pauses
  (partial words at the edges dropped, long pauses shortened, silent buffer added), then
  transcribes exactly the kept audio.
- The app runs it automatically after recording or uploading and pre-fills the transcript
  for review. Recordings can be up to 45 s.
- Saved samples keep 0.4 s of trailing silence so the model doesn't run on from the last
  word.

## 13. Conversations

Record or import a conversation, meeting or dictation. Split by speaker (Person 1, Person 2…)
with an on-device diarization model, transcribe, and summarize with the configured LLM.
Tasks: summary, action items, decisions, follow-up email, Q&A. List sorted by date, with
favorite and pin. Turn a speaker into a Persona (with a consent check) and import a
conversation into a Scene. Candidate diarization: sherpa-onnx / pyannote segmentation
(check model licenses).

## 14. Scene editor upgrades

- Script box: paste `Name: line` text and the timeline is built with each line on the
  right Persona.
- Edit a line's text in place, then regenerate that clip.
- Cut/split and duplicate clips; drag fade handles on clip edges; per-clip volume
  (`story_items.volume` already exists).
- Effects as a side panel in the editor, not a separate page.
- Emotion palette: drag an emotion onto a word and stretch it over a range. Start
  per line, then per word range (regenerate the span and crossfade it in).
- Export: full mix or one file per character, plus numbered clips named with their start
  times (iMovie can't import timelines), and FCPXML/EDL plus SRT for Final Cut, Resolve
  and Premiere.

## 15. Voice Color Mixer

Sliders, grouped into fundamentals, detail, delivery and text, to sculpt a Persona's voice
and hear changes immediately.

- **Instant (DSP)**: pitch, depth (formants), resonance, brightness/warmth, nasality,
  sibilance, clarity, breathiness, raspiness, vocal fry, vibrato, pitch variation, speed.
  Uses the WORLD vocoder (pitch, spectral envelope and aperiodicity as separate layers;
  MIT licence) plus EQ.
- **Regenerate**: energy, expressiveness, emotion, confidence, friendliness, emphasis,
  rhythm, stability. Mapped to engine parameters, or to written delivery instructions
  for Qwen3-TTS.
- **Text**: pausing and conversational quality, via the local LLM rewrite.
- **Calibration**: when a Persona is created, the voice is analysed and each slider's home
  position is set to where that voice measures. Moves are relative to it, with "Reset to my
  voice".
- **Variants**: saved mixes linked to the parent Persona ("Ryan – Deeper"), usable anywhere
  a Persona is.
- Big changes can be applied to the reference audio before cloning, rather than to the
  output, for more natural results.

## 16. Voiceprints and sample checks

- Each sample stores a speaker embedding from Chatterbox's voice encoder (MIT, ~6 MB,
  `ResembleAI/chatterbox/ve.safetensors`, runs on CPU). Missing ones are backfilled.
- A new clip is compared with the Persona's **closest** sample, not the average, so a
  Persona with several distinct voices (a child's normal and silly voice) still rejects
  strangers.
- Tolerance adapts per Persona from its own samples (median/MAD, so one wrong sample
  can't loosen it), and is gentler with a single sample.
- Adding a sample that doesn't match: "This doesn't sound like Ryan. It sounds most like
  Sophia." Then **Add it to Sophia instead** / **Create a new Persona from it** / **Yes,
  this is Ryan, continue** (remembered as `confirmed_by_user`).
- Creating a Persona from a voice that already has one: "This sounds like Sophia: add it
  to her instead?"
- The sample list flags samples that don't fit the rest.
- `POST /voiceprint/check`, `GET /profiles/{id}/samples/consistency`.
- Thresholds (`MATCH_SIMILARITY` 0.80, `MISMATCH_SIMILARITY` 0.68) are starting points
  to tune against real family recordings.

## 17. Voice Coverage ring (planned)

A ring next to each Persona's name, Face ID style, filled by segments: Amount, Quality,
Emotional range, Pitch range, Sound (phoneme) coverage, Speaking types. Levels Starter,
Good, Great and Studio (fine-tune ready). Clicking it opens a checklist of what's missing,
with buttons. It is fed by voiceprint consistency, style tags, the voice analysis shared
with the Voice Color Mixer, and the self-check.

## 18. Style tags and smart sample selection

- Samples carry a style: natural, calm, happy, excited, curious, serious, sad, silly,
  whisper, singing. Set when adding a sample and changeable in the sample list.
- `create_voice_prompt_for_profile(style=…)` no longer glues every sample together
  (`backend/services/sample_selection.py`): requested style first, natural only to fill a
  too-short style, best voiceprint fit first, samples flagged as another person skipped
  unless confirmed, singing never used for speech, about 10 s of reference audio.
- Generation requests take an optional `style`, stored on the generation so retries
  keep it. The generate box shows a Style menu listing the Persona's styles.
- Later: Scenes' emotion palette sets the style per line; Detailed Persona tags its
  emotional-range recordings automatically.

## 19. Likeness Lab (voice likeness first)

Priority raised 2026-12-02: family feedback that the clone "doesn't sound exactly like me".

Phase 1 ✅
- **Likeness score** per generated clip (voiceprint): similarity to the Persona's
  closest real sample, scaled so 100% = as close as the person's own recordings are to
  each other.
- **Characteristics report** (`backend/utils/voice_analysis.py`): pitch, pitch
  variation, speaking speed, brightness, breathiness, loudness variation and pauses,
  real samples vs. clip, in plain language, with tips (mic quality, unscripted samples,
  try another engine).
- `GET /history/{id}/likeness`, and "How much like <name>?" in each history item's menu.

Phase 2 ✅
- **Auto-compare:** one test sentence across every downloaded model (2 takes each),
  scored and ranked; "Use this" sets the Persona's default model.
- **Auto-tune:** a Persona's first sample triggers a light background comparison;
  the winner becomes the default unless the user already chose one.
- **Automatic correction** (`backend/utils/voice_correction.py`,
  `services/voice_tuning.py`): each comparison saves a per-model pitch/timing
  correction (median across takes, capped at ±4 semitones and 0.75-1.30× speed),
  applied after generation in every path (Rubber Band via pedalboard). On by default,
  switchable per Persona.
- **Stricter score:** overall = 60% voiceprint + 40% traits (pitch, speed, liveliness,
  tone...), so close models spread out.

Real result (2026-12-02, the user's own voice): Chatterbox take 1 matched with no
noticeable differences; Qwen3-TTS 1.7B came out ~2 semitones low, ~22% flatter and
~31% faster, which explains the family's "doesn't sound exactly like me".

Phase 3 ✅ (2026-12-02, after user feedback that every new take sounded less like him
than the earlier tests, which glued all samples together)
- **Reference amount** per Persona: All samples (default again, capped at ~90 s /
  40 samples), Extended (~30 s), Focused (best ~10 s, the Phase 1-2 behavior).
- Auto-compare tests **models × reference amounts**; "Use this" saves both.
- **Benchmark:** an earlier clip from the Persona's history can be scored and played
  next to the new takes.
- Corrections are tied to the reference amount they were measured with; older ones
  count as Focused.

Next phases
- **Family A/B test:** blind comparison of two clips (optionally including a real
  recording as a control).
- **Fine-tuning:** with 30-60+ min of clean speech (video importer), train a model on
  the person's voice.

Future topic: **accents.** Cloning keeps the speaker's own accent. Changing it works for
designed voices (Qwen instruct); cloned voices are harder. Cross-language speech tends to
carry the English accent.

## 20. Main page as a jump-off point (2026-12-02)

- The generated-clips list moved off the main page to its own **History** page.
- Each Persona pill has always-visible jump-off icons: ✏️ edit the voice (Voices page),
  📖 use it in a story (Stories, with the voice selected), 🎭 create a character from
  it. Export and delete appear on hover.
- **Character voices** (first piece of the Voice Color Mixer): a new Persona with the
  parent's samples plus a pitch (±8 semitones) and speed (0.7-1.4×) offset, applied on
  top of any measured correction. Presets: Giant, Elder, Hero, Kid, Elf.
- Samples keep natural pauses and up to ~29 s by default ("Keep my natural pauses");
  turn it off for the tighter 8-20 s trim.

Open issue: the user's clone still doesn't sound like him with any model or reference
amount. Next steps: test untrimmed samples, then the video importer and a fine-tuning
trial (20-60 min of his own speech).

## 21. Delivery, safer auto-tune, Persona order (2026-12-03)

User feedback: Chatterbox sounded "depressed" and over-punctuated (hitting "day"
aggressively) next to his animated voice; the son's first sample was suggested as his
sister; the son's story voice (default model) beat every compared model.

- **Delivery** per Persona (Voice tuning): Expressiveness (Chatterbox `exaggeration`;
  Voicebox's Mac default is 0.1, very flat), Pacing (`cfg_weight`), Variation
  (`temperature`), with presets Default / Animated / Very lively / Calm. Passed to the
  engine inside the voice prompt (`backend/backends/delivery.py`).
- **Auto-tune only suggests** ("Suggested model: X. Use it"); it never switches models.
- **Suggesting another Persona** needs a strong match (0.86) regardless of the target's
  widened tolerance (`SUGGEST_SIMILARITY`).
- **Drag to reorder** Personas on the main page (`profiles.sort_order`, PUT
  /profile-order).
- Next: delivery in auto-compare, Qwen sampling settings, and fine-tuning for real likeness.


## 22. Translate / Dub, Vocaloom shell, noise cleanup (2026-12-04)

Goal set by the user: everything VoiceStudio does, done better, and competitive with
ElevenLabs. Built independently (VoiceStudio is AGPL).

- **Translate / Dub** (new Translate page, `backend/services/dubbing.py`): upload audio
  or video → split at natural pauses → group phrases by voice (voiceprints) →
  Whisper transcript → batch translation with the configured LLM (local Qwen, or a
  custom endpoint) → **review step** (edit either side, reassign speakers, rename them,
  choose a Persona per speaker) → each line voiced in the target language, sped up at
  most 1.35× (pitch kept) to fit its slot, placed at its original time with no overlap,
  optionally over the original at low volume → dubbed WAV, original + translated SRT,
  and for video an MP4 with the new soundtrack and a subtitle track, or a ZIP of all.
  Jobs persist in `data/dubs/`. Engines: Chatterbox (23 languages), Qwen (10),
  OmniVoice; English-only engines fall back to Chatterbox.
  - Where this beats ElevenLabs Dubbing: runs offline and free per minute, uses your own
    cloned family voices, and lets you edit every line before voicing.
  - Next: lip-sync-aware timing (stretch the video slightly instead of the voice),
    keep background music by separating voice and music (Demucs), per-line retake.
- **Vocaloom header** on every page: name left; account name (click to edit) and a
  settings gear right. **Home row** on the main page: Clone · Speak · Translate ·
  Transcribe · Stories.
- **Background-noise cleanup** for samples: measures speech above the noise floor;
  under 28 dB, steady noise is reduced with capped, smoothed spectral gating before
  trimming (`backend/utils/denoise.py`). Doesn't remove echo.

### Competitive roadmap (vs ElevenLabs), in priority order
1. **Likeness first**: fine-tuning on the user's own videos (video importer → clean
   segments → LoRA / full fine-tune), the single biggest quality gap.
2. **Speech-to-speech** (voice changer): say it your way, hear it in a Persona's voice
   — keeps your exact timing and emotion (Chatterbox VC / Seed-VC class models).
3. **Conversations**: record or import a talk, diarize speakers, summaries, turn lines
   into Scenes.
4. **Voice design from a description** with the Voice Color Mixer (already partly built).
5. **Audio-native Scene editor**: emotion palette per line, retakes, fades, music bed.
6. **Sound effects and music bed** generation for Stories (open models).
7. **Pronunciation dictionary** per Persona (names, places) and accents.
8. **Agents**: a Persona that can hold a live voice conversation (local LLM + streaming
   TTS), e.g. a bedtime-story reader in a parent's voice.
9. **Watermarking and consent records** for every clone (sellable-product trust story).

## 23. Accents and character styles (planned, 2026-12-12)

User idea: pick a style (action-hero Austrian, offbeat New York drawl, British,
Southern, Upper Midwest "Fargo", German, French). Vocaloom (a) rewrites the entry the
way that character would say it and suggests extra in-character phrases, and (b) speaks
it in the Persona's voice with that accent.

- **Naming:** for a product we sell, style presets are archetypes, not real people's
  names (right of publicity), and lines are original, not famous quotes:
  "Action Hero (Austrian)", "Offbeat Drawl", "Upper Midwest", "Southern Charm",
  "British (RP / Cockney)", "German", "French". On the personal build the user can
  name his own presets whatever he likes.
- **(a) Phrasing — easy, uses the existing LLM:** "Say it like…" rewrites the text in
  the style (word choice, rhythm, pauses, idioms), with intensity Light/Medium/Full,
  plus 3–5 suggested in-character lines to insert. Shown as an editable preview before
  speaking. Works with every engine.
- **(b) Accent on the user's own voice — the hard part:** zero-shot cloners copy the
  accent of the reference, so asking for a different accent mostly does nothing.
  Plan, in order:
  1. Engines with style instructions (Qwen3-TTS instruct, OmniVoice instruct) where
     they work with a cloned voice; measure which accents are believable.
  2. **Accent transfer through speech-to-speech:** speak the line with an accented
     designed/preset voice, then convert the timbre to the Persona (accent and timing
     from the source, voice from you). Shares the speech-to-speech engine on the
     roadmap, so build that first.
  3. Accent-labelled reference packs: a few short samples of the user doing the
     accent themselves, kept as a Style (singing-style exclusion already exists).
- **UI:** a Style chip next to Delivery in the generate box; per-line in Scenes.

## 24. Support desk (planned, shared across apps)

See `docs/plans/SUPPORT_DESK.md`. A separate service, not part of Vocaloom, so
Dreamwake and future apps share it.
