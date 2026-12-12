# epoch-lens

[![Made with pollinations.ai](https://raw.githubusercontent.com/pollinations/pollinations/main/packages/ui/src/brand/badge-made-with.svg)](https://pollinations.ai/?ref=badge)

An [Agent Skill](https://agentskills.io) that turns **any local photograph or one-line scene description** into a fixed-camera, multi-era **interactive comparison scroll** using free-tier (`paid_only: false`) [Pollinations](https://gen.pollinations.ai) models.

Unlike independent text-to-image slideshows, `epoch-lens` chains real **image-to-image edits** (`POST /v1/images/edits`) so the same window, street line, and horizon stay locked in place as decades—or centuries—transform around them, then audits every transition with **multimodal vector embeddings** (`cohere/embed-v4.0`) and packs everything into a **single-file offline HTML curtain viewer**.

## How It Works

1. **Plan eras & locked invariants** (`openai/gpt-5.4-nano` via `POST /v1/chat/completions`) — defines fixed camera geometry and per-era edit prompts (automatically falls back to the default `1920 / 1970 / 2026 / 2126` sequence and deterministic camera-lock prompts if planning fails).
2. **Establish the anchor frame** — either your own photograph (`--photo`) or a generated baseline era (`tongyi-mai/z-image-turbo` via `POST /v1/images/generations`).
3. **Chain fixed-camera era edits** (`black-forest-labs/flux.2-klein-4b` via `POST /v1/images/edits`) — each era edits the previous era's image while locking camera framing, perspective, and primary structures.
4. **Verify framing with cross-modal embeddings** (`cohere/embed-v4.0` via `POST /v1/embeddings`) — computes cosine similarity against both the previous frame (`sim_prev`) and the anchor frame (`sim_anchor`). If similarity drops below threshold, `epoch-lens` automatically retries the edit **once** with a reinforced camera lock (or re-anchors directly on the anchor frame); if it remains low, the frame is honestly labeled `low_similarity` rather than pretending to pass.
5. **Pack an offline comparison bundle** — outputs `epoch-lens.html` (draggable Before/After curtain slider + continuous Timeline crossfade scrubber, base64-embedded images, strict HTML escaping & CSP), all era images, `report.md`, and `verification.json`.

## Prerequisites & Authentication

- **Python 3.9+** (standard library only — zero `pip install` dependencies)
- **Pollinations sign-in via the `polli` CLI (recommended):** Uses **Pollinations Pay (Bring Your Own Pollen / BYOP)** — authorize once in your browser and spend directly from your own Pollen balance with no manual API key copying.

```bash
# Install the official Pollinations CLI (requires Node.js 20+)
npm install -g @pollinations/cli

# Sign in via browser device authorization (saves credentials to ~/.pollinations/credentials.json)
polli auth login
```

### Fallback: Environment Variable

If no `polli` CLI session is present (for example in CI or a container), `scripts/make_epoch_lens.py` automatically falls back to `POLLINATIONS_API_KEY`. Create a secret key (`sk_...`) at [enter.pollinations.ai/keys](https://enter.pollinations.ai/keys):

```bash
export POLLINATIONS_API_KEY="sk_your_secret_key_here"
```

## Installing the Skill

This repository root is a spec-compliant [Agent Skills](https://agentskills.io) directory (`SKILL.md` + `scripts/make_epoch_lens.py`). Clone or copy it into your coding agent's skills directory:

### Claude Code

```bash
mkdir -p ~/.claude/skills
git clone <repo-url> ~/.claude/skills/epoch-lens
```

### OpenAI Codex / Agent Skills-compatible agents

```bash
mkdir -p ~/.agents/skills
git clone <repo-url> ~/.agents/skills/epoch-lens
```

Then prompt your agent naturally:

- *"Create an Epoch Lens of Venice St. Mark's Square across 1920, 1970, 2026, and 2126."*
- *"Transform `./my-desk.jpg` from the same camera angle into 1985, 2005, 2026, and 2060."*
- *"Preview the Epoch Lens API requests for a rainy Tokyo alleyway without spending Pollen."*

## Running the Script Directly

```bash
# 1. Dry-run preview (theme mode — zero API calls, zero Pollen spent, no sign-in needed)
python3 scripts/make_epoch_lens.py --dry-run "Venice St. Mark's Square looking toward the basilica"

# 2. Dry-run preview (photo mode)
python3 scripts/make_epoch_lens.py --dry-run --photo ./my-street.jpg --eras "1920,1970,2026,2126"

# 3. Live run — theme mode with default eras (1920, 1970, 2026, 2126)
python3 scripts/make_epoch_lens.py "Venice St. Mark's Square looking toward the basilica"

# 4. Live run — let the planner choose 4 fitting eras automatically
python3 scripts/make_epoch_lens.py "A wooden writer's desk beside a tall window" --eras auto

# 5. Live run — transform your own local photo across custom timelines
python3 scripts/make_epoch_lens.py --photo ./my-street.jpg "quiet neighborhood corner" \
  --eras "1920,1970,2126" \
  --output-dir ./epoch-lenses/my-street
```

### Key CLI Flags

| Flag | Default | Description |
| --- | --- | --- |
| `theme` | *(required unless `--photo`)* | Scene description (or optional context in `--photo` mode) |
| `--photo` | *(none)* | Path to a local anchor photograph |
| `--anchor-label` | `Original` | Display label for the input photo frame |
| `--eras` | `1920,1970,2026,2126` | Comma-separated eras (2–8) or `auto` |
| `--style` | `photorealistic architectural...` | Visual style guidance |
| `--language` | *(auto)* | Language for UI titles, captions, and report notes |
| `--size` | `1024x768` / `auto` | `WIDTHxHEIGHT` (theme default `1024x768`, photo default `auto`) |
| `--seed` | *(none)* | Optional seed for reproducibility |
| `--text-model` | `openai/gpt-5.4-nano` | Planner model (`paid_only: false`) |
| `--image-model` | `tongyi-mai/z-image-turbo` | Anchor image generator in theme mode (`paid_only: false`) |
| `--edit-model` | `black-forest-labs/flux.2-klein-4b` | Chained era editor (`paid_only: false`) |
| `--embed-model` | `cohere/embed-v4.0` | Multimodal similarity embedding model (`paid_only: false`) |
| `--min-sim-prev` | `0.55` | Minimum cosine similarity vs previous frame before 1 retry |
| `--min-sim-anchor` | `0.45` | Minimum cosine similarity vs anchor frame before 1 retry |
| `--html-embed-mode` | `base64` | `base64` (single-file offline HTML) or `relative` (`./01-*.png`) |
| `--output-dir`, `-o` | `./epoch-lenses/<slug>` | Destination folder |
| `--dry-run` | `false` | Print every planned request without calling any API |
| `--rebuild-html` | *(none)* | Rebuild `epoch-lens.html` and `report.md` offline from `verification.json` |

## Output Bundle Structure

Double-click `epoch-lens.html` in any browser—no local server or internet connection required:

```text
epoch-lenses/venice-st-marks-square/
├── epoch-lens.html      # Self-contained offline Curtain Compare + Timeline Crossfade viewer
├── report.md            # Era timeline, prompts, cosine similarity scores, and Pollen estimate
├── verification.json    # Machine-readable similarity audit log and retry history
├── 01-1920.png          # Anchor frame (or 00-original.<ext> + 01..04 in --photo mode)
├── 02-1970.png          # Chained edit from 1920
├── 03-2026.png          # Chained edit from 1970
└── 04-2126.png          # Chained edit from 2026
```

## Estimated Cost

All default models are verified `paid_only: false` on `https://gen.pollinations.ai/models`. A typical 4-era theme-mode run costs roughly **`0.022` Pollen** (about 2.2¢ of Pollen) with zero retries; see [`NOTES.md`](./NOTES.md) for the full itemized breakdown.

## Examples

See [`examples/bakery-corner/`](./examples/bakery-corner/) for a real generated bundle: one bakery street corner across 1920 → 1970 → 2026 → 2126, with the interactive curtain viewer (`epoch-lens.html`), era images, and vector-verification scores. Details in [`examples/README.md`](./examples/README.md).

## Repository Contents

- `SKILL.md` — Agent Skills specification manifest and workflow instructions
- `scripts/make_epoch_lens.py` — Zero-dependency Python 3 generator, verifier, and offline viewer builder
- `NOTES.md` — Verified Pollinations model catalog checks, endpoints, cost model, and self-test results
- `examples/` — Live example outputs from real API runs
- `README.md` — Installation and usage guide
- `LICENSE` — MIT License
