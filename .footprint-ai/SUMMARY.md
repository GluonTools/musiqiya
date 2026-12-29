<!-- footprint-ai tokens:64700862 -->
# AI footprint

💬 This repository was built with about **64.7 M tokens** of AI assistance (542,916 generated; the rest is context the assistant read, 62,641,721 of it from its cache).

| Estimate | low | central | high |
|---|---|---|---|
| ⚡ Energy | 0.29 kWh | **1.2 kWh** | 6.6 kWh |
| ☁️ CO₂e (United States grid, 2025, 384 g/kWh) | 0.11 kg | **0.46 kg** | 2.5 kg |
| 💧 Water | 0.38 L | **4.3 L** | 40 L |

The token counts are exact; the energy per token is an assumption (no provider publishes it), so read the range, not the central figure alone.

## What that compares to

| | Same as | low | central | high |
|---|---|---|---|---|
| ☁️ CO₂e | 🚗 km in an average petrol car | 0.66 (1 in 2) | **2.7** | 14.9 |
|  | 🚄 km by high-speed train in France (TGV) | 48.5 | **199** | 1,098 |
|  | ✈️ one-way flights Paris–London, one passenger (≈344 km) | 0.0021 (1 in 467) | **0.0088 (1 in 114)** | 0.049 (1 in 21) |
|  | 🗽 one-way flights Paris–New York, one passenger (≈5,840 km) | 0.00013 (1 in 7,717) | **0.00053 (1 in 1,878)** | 0.0029 (1 in 341) |
| ⚡ Energy | 🫖 kettles of 1 L boiled | 2.9 | **11.9** | 65.7 |
|  | 📱 smartphone charges | 15.3 | **62.7** | 346 |
|  | 🧺 washing-machine cycles (their electricity) | 0.53 (1 in 2) | **2.2** | 11.9 |
|  | 🔌 km in an electric car | 1.5 | **6.2** | 34.4 |
| 💧 Water | 🚿 minutes under a standard shower head | 0.04 (1 in 25) | **0.45 (1 in 2)** | 4.2 |
|  | 🧺 washing-machine cycles (their water) | 0.011 (1 in 95) | **0.12 (1 in 8)** | 1.1 |
|  | 🛁 baths | 0.0047 (1 in 211) | **0.054 (1 in 19)** | 0.49 (1 in 2) |

Typical values from public sources, to give a sense of scale, not a measurement: each one's source is in [equivalents.json](https://github.com/GluonTools/footprint-ai/blob/main/equivalents.json).

## How it was counted

- Counted on 1 machine(s)
- Plus 2 entries added by hand
- Energy = tokens × Wh per token (by kind: output, input, cache writes, cache reads) × the data centre's PUE; CO₂e = energy × the grid's intensity; water = cooling water + the power plants' water. Every number, its source and a worked example: [footprint-ai's method](https://github.com/GluonTools/footprint-ai#method).
- Method v2, coefficients db379fa81fe6, updated 2026-12-29
- Computed by [footprint-ai](https://github.com/GluonTools/footprint-ai) from `.footprint-ai/ledger.json` (no prompts, code or paths are kept).
