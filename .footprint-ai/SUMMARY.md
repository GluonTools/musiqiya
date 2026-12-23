<!-- footprint-ai tokens:58067309 -->
# AI footprint

💬 This repository was built with about **58.1 M tokens** of AI assistance (486,817 generated; the rest is context the assistant read, 56,312,495 of it from its cache).

| Estimate | low | central | high |
|---|---|---|---|
| ⚡ Energy | 0.25 kWh | **1 kWh** | 5.8 kWh |
| ☁️ CO₂e (United States grid, 2025, 384 g/kWh) | 0.098 kg | **0.4 kg** | 2.2 kg |
| 💧 Water | 0.33 L | **3.8 L** | 35 L |

The token counts are exact; the energy per token is an assumption (no provider publishes it), so read the range, not the central figure alone.

## What that compares to

| | Same as | low | central | high |
|---|---|---|---|---|
| ☁️ CO₂e | 🚗 km in an average petrol car | 0.57 (1 in 2) | **2.4** | 13.2 |
|  | 🚄 km by high-speed train in France (TGV) | 42.4 | **174** | 974 |
|  | ✈️ one-way flights Paris–London, one passenger (≈344 km) | 0.0019 (1 in 533) | **0.0077 (1 in 130)** | 0.043 (1 in 23) |
|  | 🗽 one-way flights Paris–New York, one passenger (≈5,840 km) | 0.00011 (1 in 8,812) | **0.00047 (1 in 2,147)** | 0.0026 (1 in 384) |
| ⚡ Energy | 🫖 kettles of 1 L boiled | 2.5 | **10.4** | 58.3 |
|  | 📱 smartphone charges | 13.4 | **54.8** | 307 |
|  | 🧺 washing-machine cycles (their electricity) | 0.46 (1 in 2) | **1.9** | 10.6 |
|  | 🔌 km in an electric car | 1.3 | **5.5** | 30.5 |
| 💧 Water | 🚿 minutes under a standard shower head | 0.035 (1 in 29) | **0.4 (1 in 3)** | 3.7 |
|  | 🧺 washing-machine cycles (their water) | 0.0092 (1 in 108) | **0.1 (1 in 10)** | 0.97 |
|  | 🛁 baths | 0.0042 (1 in 241) | **0.047 (1 in 21)** | 0.44 (1 in 2) |

Typical values from public sources, to give a sense of scale, not a measurement: each one's source is in [equivalents.json](https://github.com/GluonTools/footprint-ai/blob/main/equivalents.json).

## How it was counted

- Counted on 1 machine(s)
- Plus 2 entries added by hand
- Energy = tokens × Wh per token (by kind: output, input, cache writes, cache reads) × the data centre's PUE; CO₂e = energy × the grid's intensity; water = cooling water + the power plants' water. Every number, its source and a worked example: [footprint-ai's method](https://github.com/GluonTools/footprint-ai#method).
- Method v2, coefficients db379fa81fe6, updated 2026-12-23
- Computed by [footprint-ai](https://github.com/GluonTools/footprint-ai) from `.footprint-ai/ledger.json` (no prompts, code or paths are kept).
