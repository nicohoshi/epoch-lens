# Examples

Real Pollinations API-generated `epoch-lens` output bundles live here (era
images, interactive `epoch-lens.html` curtain viewer, `report.md`, and
`verification.json` with vector-similarity scores).

## bakery-corner

Theme mode, generated live on 2026-12-12:

```bash
python3 scripts/make_epoch_lens.py \
  "a quiet old street corner with a small bakery and a tram stop"
```

One fixed camera, four eras — 1920 → 1970 → 2026 → 2126. The bakery
storefront, awning, streetlamp, tram stop and curb geometry stay locked
while materials, vehicles, clothing and light evolve. All chained frames
passed the vector-similarity gate on the first attempt
(sim_prev 0.76 / 0.79 / 0.83). Total cost: 0.0258 Pollen.

Open [`bakery-corner/epoch-lens.html`](./bakery-corner/epoch-lens.html) in a
browser and drag the curtain slider to compare any two eras.
