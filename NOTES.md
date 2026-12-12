# Epoch Lens — Model Verification, Cost Budget & Self-Test Notes

Verified on **2026-12-12 (UTC)** against Pollinations public catalog and OpenAPI endpoints (no authenticated generation requests were executed and **0 Pollen** was spent).

## Verification Sources

- **Pollinations live model catalog:** `https://gen.pollinations.ai/models` (568 total models verified on `2026-12-12`)
- **Pollinations OpenAPI schema:** `https://gen.pollinations.ai/openapi.json`
- **Pollinations LLM docs:** `https://gen.pollinations.ai/docs/llm.txt`
- **Agent Skills specification:** `https://agentskills.io`

---

## 1. Default Model Verification (`paid_only: false`)

Every model on the default path was verified directly against `https://gen.pollinations.ai/models` on **2026-12-12** to confirm existence, `paid_only: false`, supported endpoints, and unit pricing:

| Pipeline Step | Default Model ID | Category | `paid_only` | Health (2026-12-12) | Verified Unit Price (Pollen) |
| --- | --- | --- | :---: | --- | --- |
| Era & camera-lock planner | `openai/gpt-5.4-nano` | `text` (`in: text, image`) | **`false`** | `healthy` (99.99% / 55,047 req) | `0.00000015` / prompt text token · `0.0000009375` / completion token |
| Anchor base image (theme mode) | `tongyi-mai/z-image-turbo` | `image` (`in: text`) | **`false`** | `healthy` (99.98% / 10,135 req) | `0.004` flat / image |
| Chained fixed-camera era edits | `black-forest-labs/flux.2-klein-4b` | `image` (`in: text, image`) | **`false`** | `healthy` (100.0% / 3,647 req) | `0.005` flat / image |
| Multimodal vector verification | `cohere/embed-v4.0` | `embedding` (`in: text, image`) | **`false`** | `listed: true` | `0.00000009` / text token · `0.0000003525` / image token |

### Verified Free Alternatives (`paid_only: false`, checked 2026-12-12)

- **Text planner:** `deepseek/deepseek-v4.1-flash` (`0.00000015` in / `0.0000006` out), `openai/gpt-5.4-mini` (`0.0000005625` in / `0.000003375` out)
- **Theme anchor image:** `black-forest-labs/flux.1-schnell` (`0.002` flat/image), `openmoss/moss-image` (`0.004` flat/image)
- **Chained image edits (`/v1/images/edits`):**
  - `microsoft/mai-image-2.7-flash` (`paid_only: false`, healthy 100% / 719 req; token-priced: `promptTextTokens=0.0000013125`, `promptImageTokens=0.000001875`, `completionImageTokens=0.0000075`)
  - `black-forest-labs/flux.1-kontext-pro` (`paid_only: false`, healthy 100% / 511 req; `0.03` flat/image, higher structural fidelity)
- **Multimodal embeddings:** `cohere/embed-v4.0` is currently the **only** `paid_only: false` embedding model in `/models` supporting `input_modalities: ["text", "image"]` (`google/gemini-embedding-2` is `paid_only: true`).

---

## 2. Step-by-Step API Endpoints & Verified Schemas

All requests target `https://gen.pollinations.ai` with `Authorization: Bearer <token>` (never query-string `?key=` and never legacy `image.pollinations.ai`).

| Step | Method + URL | Default Model | Key Request Fields (OpenAPI-verified) |
| --- | --- | --- | --- |
| 1. Era & camera-lock planning | `POST https://gen.pollinations.ai/v1/chat/completions` | `openai/gpt-5.4-nano` | `model`, `messages` (text or text+`image_url` in photo mode), `response_format: {"type": "json_object"}`. Note: `temperature` is intentionally omitted because `openai/gpt-5.4-nano` does not list `temperature` in `supported_parameters`. |
| 2. Anchor generation *(theme mode only)* | `POST https://gen.pollinations.ai/v1/images/generations` | `tongyi-mai/z-image-turbo` | `model`, `prompt`, `size` (`1024x768`), `output_format` (`png`), `response_format` (`b64_json`), optional `seed`. |
| 3. Chained era edits | `POST https://gen.pollinations.ai/v1/images/edits` | `black-forest-labs/flux.2-klein-4b` | `model`, `prompt`, `image: [{"image_url": "data:image/...;base64,..."}]` (OpenAPI `CreateImageEditRequest`), `size` (`1024x768` or `auto`), `output_format` (`png`), `response_format` (`b64_json`), optional `seed`. |
| 4. Vector similarity verification | `POST https://gen.pollinations.ai/v1/embeddings` | `cohere/embed-v4.0` | `model`, `input: {"type": "image_url", "image_url": {"url": "data:image/...;base64,..."}}`, `input_type: "document"`, `dimensions: 1024` (Cohere supports 256/512/1024/1536), `encoding_format: "float"`. |

### Authentication Resolution Order

1. **`polli` CLI sign-in (primary):** reads `"apiKey"` from `~/.pollinations/credentials.json` created by `polli auth login` (Pollinations Pay / BYOP device flow).
2. **`POLLINATIONS_API_KEY` environment variable (fallback):** used only when no `polli` CLI credential file is present.
3. **Neither found:** prints installation & login guidance (`npm install -g @pollinations/cli` + `polli auth login`, plus `POLLINATIONS_API_KEY` fallback) to stderr and exits with status `1`. `--dry-run` exits `0` without auth and reports only the auth source (`polli`, `env`, or `none`)—never any credential value.

---

## 3. Single Full Run Pollen Cost Estimate (Smoke-Test Budget)

### A. Theme Mode — Default 4 Eras (`1920, 1970, 2026, 2126`)

| Step | Model | Calls | Calculation | Est. Pollen |
| --- | --- | ---: | --- | ---: |
| Era planning | `openai/gpt-5.4-nano` | 1 | `800 × 0.00000015 + 900 × 0.0000009375` | `0.000964` |
| Anchor frame (`1920`) | `tongyi-mai/z-image-turbo` | 1 | `1 × 0.004` | `0.004000` |
| Chained edits (`1970`, `2026`, `2126`) | `black-forest-labs/flux.2-klein-4b` | 3 | `3 × 0.005` | `0.015000` |
| Vector verification (4 images) | `cohere/embed-v4.0` | 4 | `4 × 1,600 img tokens × 0.0000003525` *(est.)* | `0.002256` |
| **Baseline total (0 retries)** | | **9** | | **`0.022220`** |

- **Per similarity retry (max 1 retry per edited era):** `+1` edit (`0.005000`) + `+1` embedding (`~0.000564`) = **`+0.005564` Pollen**.
- **Worst-case total (all 3 edited eras retry once):** `0.022220 + 3 × 0.005564` ≈ **`0.038912` Pollen**.

### B. Photo Mode — Local Anchor Photo + Default 4 Eras (`1920, 1970, 2026, 2126`)

| Step | Model | Calls | Calculation | Est. Pollen |
| --- | --- | ---: | --- | ---: |
| Era planning (with photo context) | `openai/gpt-5.4-nano` | 1 | `~1,200 × 0.00000015 + 900 × 0.0000009375` | `0.001024` |
| Chained edits (4 eras from photo) | `black-forest-labs/flux.2-klein-4b` | 4 | `4 × 0.005` | `0.020000` |
| Vector verification (anchor + 4 eras) | `cohere/embed-v4.0` | 5 | `5 × 1,600 img tokens × 0.0000003525` *(est.)* | `0.002820` |
| **Baseline total (0 retries)** | | **10** | | **`0.023844`** |

- **Recommended smoke-test budget:** Reserve **`0.05` Pollen** for a single live smoke test (comfortably covers either theme mode or photo mode even with retries).

---

## 4. Recommended Catalog Submission Category

- **Recommended category:** **`image`** (matches other visual-creation Agent Skills in `operations/app-management/app.json`, while introducing chained `/v1/images/edits` + `cohere/embed-v4.0` vector verification + offline curtain-comparison viewer—an unoccupied format in the catalog).
- **Quest field reminder:** Per `round2-research.md`, Quest `#20020` closed on `2026-12-11` (`CLOSED / COMPLETED`). Leave the **Quest** field empty when submitting as a regular Agent Skill, then claim the standing `app_listed` (`10 Pollen`) reward after catalog approval.

---

## 5. Offline Self-Test Results (2026-12-12, 0 Pollen Spent)

All self-tests ran locally with zero live API calls and zero Pollen spent, using isolated temporary `HOME` directories so `~/.pollinations` was never modified.

| # | Test Case | Command / Method | Expected | Result |
| --- | --- | --- | --- | --- |
| 1 | Theme mode `--dry-run` (no auth) | `HOME=<empty> python3 scripts/make_epoch_lens.py --dry-run "Venice St. Mark's Square looking toward the basilica"` | Exit `0`; prints `Auth source: none`, all 4 `POST /v1/...` endpoints, all 4 default models, cost breakdown | **PASS** |
| 2 | Photo mode `--dry-run` (synthetic PNG) | `HOME=<empty> python3 scripts/make_epoch_lens.py --dry-run --photo <tmp>/sample-room.png "sunlit studio desk" --eras "1920,1970,2026,2126"` | Exit `0`; skips `/v1/images/generations`, plans 4 `/v1/images/edits` + 5 `/v1/embeddings` + `00-original.png` | **PASS** |
| 3 | Live run with no auth | `HOME=<empty> python3 scripts/make_epoch_lens.py "Venice St. Mark's Square"` | Non-zero exit (`1`); stderr includes `npm install -g @pollinations/cli`, `polli auth login`, `POLLINATIONS_API_KEY` fallback, and does not reference `polli auth token` | **PASS** |
| 4 | Fake `polli` credentials priority & no leakage | Temp `HOME/.pollinations/credentials.json` (`sk_FAKE_TEST_TOKEN_DO_NOT_LEAK_987654321`) + competing `POLLINATIONS_API_KEY` in env, `--dry-run` | Exit `0`; reports `Auth source: polli` (beats env); neither secret appears anywhere in stdout/stderr | **PASS** |
| 5 | `POLLINATIONS_API_KEY` env fallback & no leakage | Empty temp `HOME` + `POLLINATIONS_API_KEY=sk_ENV_ONLY_SECRET_DO_NOT_LEAK_123456`, `--dry-run` | Exit `0`; reports `Auth source: env`; token does not appear in stdout/stderr | **PASS** |
| 6 | Offline HTML & Markdown bundle generation | 4 locally generated solid-color PNGs + `verification.json` (including `pass_after_retry`, `low_similarity`, and XSS payloads `<script>alert(1)</script>` / `<img onerror=...>`) → `python3 scripts/make_epoch_lens.py --rebuild-html <tmp>/offline-bundle` | Exit `0`; generates `epoch-lens.html` (23,154 bytes) with CSP `<meta>`, base64 `data:image/png;base64,...`, curtain + timeline controls, honest `LOW SIMILARITY` warning banner, strict HTML escaping, and complete `report.md` | **PASS** |
| 7 | Core verification math & fallback unit checks | Direct Python assertions on `cosine_similarity`, float & base64 float32 `extract_embedding_vector`, and malformed-JSON `parse_planner_response` fallback | Cosine scores exact (`1.0`, `0.0`), base64 float32 decoded accurately, invalid planner JSON falls back cleanly to default 4-era sequence | **PASS** |
