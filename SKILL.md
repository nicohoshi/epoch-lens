---
name: epoch-lens
description: Turn a local photo or a one-line scene description into an offline, fixed-camera multi-era visual comparison viewer using Pollinations—chaining camera-locked image edits across eras (/v1/images/edits), verifying framing consistency with multimodal vector embeddings (cohere/embed-v4.0) with automatic retry on drift, and bundling an offline interactive curtain-slider HTML page, era images, and a verification report. Use when the user asks to visualize a place, room, street, or photo across different historical eras, futures, or parallel timelines from the same camera angle.
license: MIT
compatibility: Requires Python 3 (standard library only), network access to gen.pollinations.ai, and Pollinations sign-in via the polli CLI (or a fallback POLLINATIONS_API_KEY secret key).
metadata:
  author: epoch-lens
  version: "1.0.0"
---

# Epoch Lens

Transform any local photograph or one-line scene theme into a **fixed-camera multi-era time-lapse** powered entirely by Pollinations free-tier (`paid_only: false`) models:

1. **Era & Camera-Lock Planning** — plans locked geometric invariants and era-specific prompts (`openai/gpt-5.4-nano` via `POST /v1/chat/completions`, with deterministic fallback if planning fails)
2. **Anchor Frame** — uses the user's real photograph (`--photo`) or generates a baseline era frame (`tongyi-mai/z-image-turbo` via `POST /v1/images/generations`)
3. **Chained Fixed-Camera Edits** — evolves each era from the previous era image (`black-forest-labs/flux.2-klein-4b` via `POST /v1/images/edits`), locking camera viewpoint and composition while transforming period details
4. **Vector Similarity Verification** — embeds every frame (`cohere/embed-v4.0` via `POST /v1/embeddings`) and checks cosine similarity against both the previous frame and the anchor frame; automatically retries once with a reinforced camera lock (or re-anchoring) if similarity drops below threshold, and honestly flags `low_similarity` if drift persists
5. **Offline Interactive Bundle** — writes `epoch-lens.html` (self-contained before/after curtain slider + timeline crossfade scrubber with strict HTML escaping and CSP), all era image files, `report.md`, and `verification.json`

## When to use this skill

Use this skill when the user wants to compare the **same camera viewpoint** across multiple eras, decades, or alternate timelines—for example:

- *"Show Venice St. Mark's Square from the same camera angle in 1920, 1970, 2026, and 2126."*
- *"Transform this photo `./my-street.jpg` across 1900, 1965, 2026, and 2150."*
- *"Take `./desk.png` and show how the same desk looks in 1985, 2005, 2026, and 2060."*
- *"Preview the Pollinations API calls for an Epoch Lens of a Kyoto alley without spending Pollen."*

## Inputs

Extract these from the user's request (either a `theme` or `--photo` is required; use defaults for anything omitted):

| Input | CLI flag | Default | Notes |
| --- | --- | --- | --- |
| **Scene / Theme** | positional `theme` | *(required unless `--photo`)* | One-line place or scene; optional context when `--photo` is provided |
| **Input Photo** | `--photo` | *(none)* | Local image file used as the fixed-camera anchor frame |
| **Anchor Label** | `--anchor-label` | `Original` | Display label for the input photo frame in `--photo` mode |
| **Eras** | `--eras` | `1920,1970,2026,2126` | Comma-separated eras (2–8 items), or `auto` to let the planner choose 4 eras |
| **Style** | `--style` | `photorealistic architectural and street photography, natural lighting` | Visual style guidance |
| **Language** | `--language` | *(auto-detect)* | Set to user's language for titles, captions, and report notes (prompts stay in English) |
| **Size** | `--size` | `1024x768` (theme) / `auto` (photo) | `WIDTHxHEIGHT` or `auto` |
| **Seed** | `--seed` | *(none)* | Optional integer seed for reproducible runs |
| **Text model** | `--text-model` | `openai/gpt-5.4-nano` | Any `paid_only: false` text/vision model on `gen.pollinations.ai` |
| **Base image model** | `--image-model` | `tongyi-mai/z-image-turbo` | Used only for the first frame in theme mode |
| **Edit model** | `--edit-model` | `black-forest-labs/flux.2-klein-4b` | Must support `/v1/images/edits` (e.g., `microsoft/mai-image-2.7-flash`, `black-forest-labs/flux.1-kontext-pro`) |
| **Embed model** | `--embed-model` | `cohere/embed-v4.0` | Multimodal image embedding model supporting `/v1/embeddings` |
| **Similarity gates** | `--min-sim-prev` / `--min-sim-anchor` | `0.55` / `0.45` | Minimum cosine similarity thresholds before 1 automatic retry |
| **Output dir** | `-o` / `--output-dir` | `./epoch-lenses/<slug>` | Destination folder for the offline bundle |
| **Dry run** | `--dry-run` | `false` | Prints every planned HTTP request without calling the API or spending Pollen |

## Available script

- **`scripts/make_epoch_lens.py`** — Self-contained Python 3 script (standard library only, zero `pip` installs) that orchestrates era planning, chained `/v1/images/edits`, `cohere/embed-v4.0` similarity verification with retry, and offline HTML/Markdown bundle rendering.

## Workflow

Follow these steps in order:

1. **Determine the input mode.**
   - If the user provided a local image path, use **photo mode** (`--photo <path>`, plus optional scene context as positional `theme`).
   - Otherwise, use **theme mode** with the user's scene description. Ask a brief clarifying question only if both a photo path and a scene description are missing.
2. **Configure eras and language.**
   - If the user named specific years or timelines (e.g., *"1890, 1950, 2026, 2150"* or *"Victorian, 1980s Synthwave, Solarpunk"*), pass them to `--eras`.
   - If the user asked the agent to pick eras for the subject, pass `--eras auto` (automatically falls back to `1920,1970,2026,2126` if planning fails).
   - If the user wrote in a non-English language, pass `--language "<Language>"` so captions and UI titles match their language while image prompts remain in English.
3. **Respect dry-run and authentication order:**
   - If the user asks to preview requests or check cost without spending Pollen, pass `--dry-run`.
   - For a live run, `scripts/make_epoch_lens.py` resolves credentials in this order:
     1. **`polli` CLI sign-in (primary):** reads `apiKey` from `~/.pollinations/credentials.json` created by `polli auth login`.
     2. **`POLLINATIONS_API_KEY` env var (fallback):** used only if no `polli` CLI sign-in is found.
   - If the script exits non-zero due to missing authentication, tell the user to install `@pollinations/cli` (`npm install -g @pollinations/cli`) and run `polli auth login` (or `polli --json auth login --no-browser` in headless sessions), or export `POLLINATIONS_API_KEY` as a fallback—and stop. Never search the machine for keys, never print credential values, and never run nonexistent commands like `polli auth token`.
4. **Run the generator script** from the skill root (or using its resolved path):
   - Theme mode:
     ```bash
     python3 scripts/make_epoch_lens.py "<theme>" \
       --eras "1920,1970,2026,2126" \
       --output-dir "<output-dir>"
     ```
   - Photo mode:
     ```bash
     python3 scripts/make_epoch_lens.py --photo "<path/to/photo.jpg>" "<optional context>" \
       --eras "1920,1970,2026,2126" \
       --output-dir "<output-dir>"
     ```
5. **Verify the output bundle.** Confirm the output folder contains:
   - `epoch-lens.html` (offline curtain & timeline comparison viewer)
   - `report.md` (era notes, prompts, similarity scores, cost estimate)
   - `verification.json` (structured similarity audit log)
   - All era image files (`01-*.png`, etc., plus `00-original.*` in photo mode)
6. **Report results honestly.** Summarize:
   - Paths to `epoch-lens.html`, `report.md`, and the era images
   - Each era's cosine similarity scores (`sim_prev`, `sim_anchor`), whether any retry occurred, and clearly highlight any frame flagged `low_similarity`
   - Estimated Pollen cost from `report.md`

## Gotchas

- **Authentication & key types:** `polli auth login` uses Pollinations Pay (BYOP) device authorization and stores an `sk_...` secret key at `~/.pollinations/credentials.json`. Publishable App Keys (`pk_...`) return `401 Unauthorized` on direct generation requests.
- **Similarity thresholds:** Extreme stylistic jumps (e.g., 1920 realistic street to 2126 underwater sci-fi) naturally lower cosine similarity; if a frame is flagged `low_similarity` after its automatic retry, keep the honest warning and suggest either intermediate eras or `--edit-model black-forest-labs/flux.1-kontext-pro` (`paid_only: false`, `0.03` Pollen/image) for tighter structural fidelity.
- **Safe offline preview:** `--dry-run` makes zero network calls, works without authentication, and prints only the auth source (`polli`, `env`, or `none`)—never any token value.
- **Offline HTML rebuild:** `python3 scripts/make_epoch_lens.py --rebuild-html <bundle-dir>` regenerates `epoch-lens.html` and `report.md` from local files with zero API calls.
- **Model catalog details:** See `NOTES.md` for live-verified `paid_only: false` status, unit pricing, endpoints, and single-run budget estimates.
