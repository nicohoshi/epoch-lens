# Epoch Lens: The Bakery Corner

- **Generated:** 2026-12-12T07:46:46Z
- **Mode:** `theme`
- **Scene / Theme:** a quiet old street corner with a small bakery and a tram stop
- **Planner status:** `model`
- **Interactive viewer:** [`epoch-lens.html`](./epoch-lens.html) (offline-ready curtain & timeline comparison)
- **Verification thresholds:** `sim_prev >= 0.55`, `sim_anchor >= 0.45`

## Locked Camera Invariants

> Locked fixed-camera framing at street-corner level: keep the same camera position, perspective, and exact horizon line. Preserve the same geometric layout of the bakery storefront, sidewalk edges, tram stop sign location, and streetlamp alignment throughout all eras.

## Era Sequence & Vector Similarity Verification

| # | Era | Image | Sim vs Prev | Sim vs Anchor | Retried | Status |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 1920 | [`01-1920.jpg`](./01-1920.jpg) | `—` | `1.0000` | No | `anchor` |
| 2 | 1970 | [`02-1970.jpg`](./02-1970.jpg) | `0.7563` | `0.7563` | No | `pass` |
| 3 | 2026 | [`03-2026.jpg`](./03-2026.jpg) | `0.7880` | `0.6802` | No | `pass` |
| 4 | 2126 | [`04-2126.jpg`](./04-2126.jpg) | `0.8292` | `0.6480` | No | `pass` |

## Era Notes & Prompts

### 1. 1920 — Steam & Tin Signs (1920)

![1920](./01-1920.jpg)

The bakery operates with period details—cobbled street, hand cart near the door, and warm steam cues from bread work. The tram stop feels era-authentic with older shelter proportions and lighter, hazier morning air.

- **Prompt:** Photorealistic street-level architectural photograph, quiet old street corner featuring a small European bakery on the near-left corner and a tram stop on the near-right. Fixed camera composition with strong geometric landmarks: the bakery facade forms a clean rectangular block, window mullions align vertically, a narrow awning with visible scalloped edge projects above the door; a single streetlamp stands near the curb with the tram stop shelter behind it. Cobblestone street with subtle wet sheen, hand-pulled cart parked near the bakery, tram tracks faintly visible curving away, and a trolley/tram waiting at the far end. Natural early-morning light with soft shadows, slightly hazy atmosphere, period-accurate clothing (flat caps, long coats), and a small plume of steam from a bread delivery hatch area. No text overlays, no watermarks, no split-screens, no borders. Ultra-detailed photorealism, natural color, 35mm street photography look.

### 2. 1970 — Neon Calm, Cracked Asphalt (1970)

![1970](./02-1970.jpg)

The street surface darkens with asphalt and weathering, while the bakery’s everyday clutter becomes more 1970s—crates and cloth drapes. A period tram arrives in a different livery, and the overall light turns cooler and more overcast.

- **Prompt:** Edit the previous 1920 image, preserving the exact same camera angle, horizon line, and structural layout (bakery location, storefront geometry, sidewalk edges, streetlamp position, and tram stop shelter placement). Transform only era-specific materials and objects: replace cobblestones with slightly cracked asphalt patches, update storefront signage area without any readable text (neutral painted panel), change window glass to thicker modern panes with mild glare, add vintage 1970s shop props (bread crates, hanging striped cloth awning) and period street furniture. Introduce a 1970s tram unit with different livery and brighter reflectors, and adjust people to 1970s fashion (turtlenecks, flared pants, short hairstyles) while keeping the scene quiet. Lighting shifts to softer overcast late morning with cleaner visibility and slightly greener cast. No text overlays, no watermarks, no split-screens, no borders. Photorealistic architectural and street photography, natural lighting, consistent fixed composition.

### 3. 2026 — Glass, Quiet Mobility (2026)

![2026](./03-2026.jpg)

The corner feels refreshed yet familiar: the bakery front gains modern glass and subtle lighting, and the tram stop shelter turns into a contemporary, transparent structure. A streamlined tram and current-day clothing bring the scene into a quieter, mobility-focused present.

- **Prompt:** Edit the previous 1970 image, preserving the exact same camera angle, horizon line, and structural layout (bakery facade shape, curb lines, streetlamp alignment, and tram stop shelter position). Modernize materials and atmosphere only: replace the bakery’s windows with realistic energy-efficient glass, add subtle LED edge lighting at the awning underside (no readable text), and swap crates for sleek display racks outside the door. Keep the tram stop geometry identical but update the shelter to contemporary transparent panels with metal framing, and place a modern tram with cleaner lines and low-emission styling passing or idling in the distance. Add a few contemporary pedestrians with 2020s clothing (jackets, sneakers) and smart-phone-like silhouettes without any readable screens. Lighting becomes bright natural daylight with mild golden highlights, slightly sharper contrast, and a gentle urban haze. No text overlays, no watermarks, no split-screens, no borders. Photorealistic, high-detail architectural street photography, consistent fixed framing.

### 4. 2126 — Clean Steel, Living Shadows (2126)

![2126](./04-2126.jpg)

The corner is still the same at the structural level, but the materials and ambience advance: smart-glass reflections and regenerative-metal tram shelter details replace the 2026 look. Clean, late-afternoon light stretches longer shadows as a next-gen tram passes with quiet, futuristic presence.

- **Prompt:** Edit the previous 2026 image, preserving the exact same camera angle, horizon line, and structural layout (bakery corner, sidewalk geometry, streetlamp position, and tram stop shelter placement). Transform only era-specific details into 2126: keep the bakery recognizable but make materials futuristic yet respectful—ceramic-metal facade panels with subtle micro-texture, replace windows with optically clear smart glass that shows faint internal reflections (no readable signage). At the tram stop, retain the same shelter footprint but evolve it into sleek regenerative-metal framing with translucent canopy panels and soft ambient light glow (no text). Change vehicles/rail to a next-gen tram with smoother surfaces and faint underglow reflecting on the pavement; add a few distant pedestrians wearing 22nd-century functional garments (lightweight layered fabrics, muted colors) while maintaining the quiet mood. Lighting becomes late-afternoon with longer, clean shadows, a cooler sky tone, and slightly more atmospheric depth from fine particulate haze. No text overlays, no watermarks, no split-screens, no borders. Photorealistic architectural and street photography, natural lighting, faithful fixed composition.

## Models & Estimated Pollen Cost

| Step | Model | Calls | Usage / Rate | Est. Pollen |
| --- | --- | ---: | --- | ---: |
| Era planning | `openai/gpt-5.4-nano` | 1 | 445 prompt + 1262 completion tokens | `0.001250` |
| Anchor image generation | `tongyi-mai/z-image-turbo` | 1 | 1 × 0.0040 Pollen/image | `0.004000` |
| Chained era image edits | `black-forest-labs/flux.2-klein-4b` | 3 | 3 × 0.0050 Pollen/image | `0.015000` |
| Vector similarity verification | `cohere/embed-v4.0` | 4 | 15696 image tokens | `0.005533` |
| **Total** | | | | **`0.025783`** |

*Models configured: text=`openai/gpt-5.4-nano`, image=`tongyi-mai/z-image-turbo`, edit=`black-forest-labs/flux.2-klein-4b`, embed=`cohere/embed-v4.0`.*
