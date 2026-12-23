<!-- footprint-ai tokens:57101847 -->
# AI footprint

💬 This repository was built with about **57.1 M tokens** of AI assistance (477,967 generated; the rest is context the assistant read, 55,404,346 of it from its cache).

| Estimate | low | central | high |
|---|---|---|---|
| ⚡ Energy | 0.25 kWh | **1 kWh** | 5.7 kWh |
| ☁️ CO₂e (United States grid, 2025, 384 g/kWh) | 0.095 kg | **0.39 kg** | 2.2 kg |
| 💧 Water | 0.32 L | **3.7 L** | 34 L |

The token counts are exact; the energy per token is an assumption (no provider publishes it), so read the range, not the central figure alone.

## What that compares to

| | Same as | low | central | high |
|---|---|---|---|---|
| ☁️ CO₂e | 🚗 km in an average petrol car | 0.56 (1 in 2) | **2.3** | 12.9 |
|  | 🚄 km by high-speed train in France (TGV) | 41.4 | **170** | 954 |
|  | ✈️ one-way flights Paris–London, one passenger (≈344 km) | 0.0018 (1 in 546) | **0.0075 (1 in 133)** | 0.042 (1 in 24) |
|  | 🗽 one-way flights Paris–New York, one passenger (≈5,840 km) | 0.00011 (1 in 9,034) | **0.00045 (1 in 2,201)** | 0.0026 (1 in 392) |
| ⚡ Energy | 🫖 kettles of 1 L boiled | 2.5 | **10.2** | 57.1 |
|  | 📱 smartphone charges | 13.0 | **53.5** | 300 |
|  | 🧺 washing-machine cycles (their electricity) | 0.45 (1 in 2) | **1.8** | 10.4 |
|  | 🔌 km in an electric car | 1.3 | **5.3** | 29.9 |
| 💧 Water | 🚿 minutes under a standard shower head | 0.034 (1 in 29) | **0.39 (1 in 3)** | 3.6 |
|  | 🧺 washing-machine cycles (their water) | 0.009 (1 in 111) | **0.1 (1 in 10)** | 0.95 |
|  | 🛁 baths | 0.0041 (1 in 247) | **0.046 (1 in 22)** | 0.43 (1 in 2) |

Typical values from public sources, to give a sense of scale, not a measurement: each one's source is in [equivalents.json](https://github.com/GluonTools/footprint-ai/blob/main/equivalents.json).

## How it was counted

- Counted on 1 machine(s)
- Plus 2 entries added by hand
- Energy = tokens × Wh per token (by kind: output, input, cache writes, cache reads) × the data centre's PUE; CO₂e = energy × the grid's intensity; water = cooling water + the power plants' water. Every number, its source and a worked example: [footprint-ai's method](https://github.com/GluonTools/footprint-ai#method).
- Method v2, coefficients db379fa81fe6, updated 2026-12-23
- Computed by [footprint-ai](https://github.com/GluonTools/footprint-ai) from `.footprint-ai/ledger.json` (no prompts, code or paths are kept).
