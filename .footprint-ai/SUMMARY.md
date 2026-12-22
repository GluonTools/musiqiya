<!-- footprint-ai tokens:51871257 -->
# AI footprint

💬 This repository was built with about **51.9 M tokens** of AI assistance (384,532 generated; the rest is context the assistant read, 50,648,156 of it from its cache).

| Estimate | low | central | high |
|---|---|---|---|
| ⚡ Energy | 0.2 kWh | **0.81 kWh** | 4.8 kWh |
| ☁️ CO₂e (United States grid, 2025, 384 g/kWh) | 0.075 kg | **0.31 kg** | 1.8 kg |
| 💧 Water | 0.26 L | **2.9 L** | 29 L |

The token counts are exact; the energy per token is an assumption (no provider publishes it), so read the range, not the central figure alone.

## What that compares to

| | Same as | low | central | high |
|---|---|---|---|---|
| ☁️ CO₂e | 🚗 km in an average petrol car | 0.44 (1 in 2) | **1.8** | 10.8 |
|  | 🚄 km by high-speed train in France (TGV) | 32.8 | **136** | 796 |
|  | ✈️ one-way flights Paris–London, one passenger (≈344 km) | 0.0015 (1 in 690) | **0.006 (1 in 167)** | 0.035 (1 in 28) |
|  | 🗽 one-way flights Paris–New York, one passenger (≈5,840 km) | 8.8e-05 (1 in 11,406) | **0.00036 (1 in 2,757)** | 0.0021 (1 in 470) |
| ⚡ Energy | 🫖 kettles of 1 L boiled | 2.0 | **8.1** | 47.6 |
|  | 📱 smartphone charges | 10.3 | **42.7** | 251 |
|  | 🧺 washing-machine cycles (their electricity) | 0.36 (1 in 3) | **1.5** | 8.7 |
|  | 🔌 km in an electric car | 1.0 | **4.2** | 24.9 |
| 💧 Water | 🚿 minutes under a standard shower head | 0.027 (1 in 37) | **0.31 (1 in 3)** | 3.0 |
|  | 🧺 washing-machine cycles (their water) | 0.0071 (1 in 140) | **0.081 (1 in 12)** | 0.8 |
|  | 🛁 baths | 0.0032 (1 in 312) | **0.037 (1 in 27)** | 0.36 (1 in 3) |

Typical values from public sources, to give a sense of scale, not a measurement: each one's source is in [equivalents.json](https://github.com/GluonTools/footprint-ai/blob/main/equivalents.json).

## How it was counted

- Counted from 0 session(s)
- Plus 2 entries added by hand
- Energy = tokens × Wh per token (by kind: output, input, cache writes, cache reads) × the data centre's PUE; CO₂e = energy × the grid's intensity; water = cooling water + the power plants' water. Every number, its source and a worked example: [footprint-ai's method](https://github.com/GluonTools/footprint-ai#method).
- Method v2, coefficients db379fa81fe6, updated 2026-12-22
- Computed by [footprint-ai](https://github.com/GluonTools/footprint-ai) from `.footprint-ai/ledger.json` (no prompts, code or paths are kept).
