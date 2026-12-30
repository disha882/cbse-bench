# CBSE-Bench Phase II: Local Gemma 4 26B Evaluation Report

**Date:** 2026-12-29 17:12 IST (**Preliminary**)  
**Benchmark:** CBSE-Bench V3 (`v3_main1670`, Class 10 CBSE 2022–2025; `v3_heldout2026` 330 Qs pending)  
**Judge Standard:** Vercel AI Gateway (`zai/glm-5.3-flash`, upstream `boundless`, `boundless_reasoning_low_v3_spans_v1`, `source_spans_v3_1`, V7 grouped-credit validation)  
**Local Candidate Model:** `gemma4:26b` via Ollama on Remote PC (`NVIDIA GeForce RTX 5070 Ti`, 16 GB VRAM, 31.38 GB RAM) over SSH tunnel (`127.0.0.1:11435 -> 11434`)

---

## 1. Executive Summary

- **Local `gemma4:26b` achieves near-parity with Cloud API models at $0.00 generation cost:**
  - Across **1,167 valid grades** (`638` deterministic + `386` Vercel direct valid + `165` OR-resolved), **Local `gemma4:26b` scored 98.65%** on the **246-question strict 4-way common set** (`765.5 / 776.0`), matching **Gemini 3.5 Flash Lite (98.65%)** and trailing **Cloud Gemma 4 26B (98.84%)** by only **0.19%** and **Meta Muse Ember (99.42%)** by **0.77%**.
  - On the **419-question pairwise set** vs Gemini 3.5 Flash Lite, Local Gemma 4 26B outperformed Gemini in Mathematics (**98.59% vs 96.55%**, **+2.04%**).
  - On the **347-question pairwise set** vs Cloud Gemma 4 26B, Local scored **97.97% vs 98.45%** (identical **99.29%** in Mathematics).
- **Evaluation cost efficiency:** Using deterministic objective grading (`638` Qs at **$0.00**) + Vercel GLM 5.3 Flash V3 (`636` written Qs) + offline `max(a, b)` OR resolution (`165` Qs at **$0.00**), total Vercel evaluation spend so far is **$0.1317** out of the dedicated **$1.00** local allocation.
- **Provider consistency:** A 120-question overlap experiment comparing **Sarvam AI (`glm5.3-flash`)** vs **Vercel (`zai/glm-5.3-flash`)** on identical `gemma4:26b` answers showed **93.26% exact mark agreement**, **100.0% within-one-mark agreement**, **MAE 0.0618**, and **100.0% evidence validity** on both providers.

---

## 2. Hardware & Infrastructure Setup

| Component | Specification | Role |
| :--- | :--- | :--- |
| **Laptop (Controller)** | RTX 3050 (6 GB VRAM), 15.7 GB RAM | Runs `run_model.py`, `ea465_local_vercel.py`, SSH client |
| **Remote PC (`Chiranjeeevi`)** | NVIDIA GeForce RTX 5070 Ti (16,303 MiB VRAM), 31.38 GB RAM, 153.37 GB free | Hosts Ollama (`gemma4:26b`, `gemma4:12b`, `qwen3:8b`, `gpt-oss:20b`, `gemma4:latest`, `qwen3.5:27b`) |
| **Transport** | SSH local port forward (`127.0.0.1:11435 -> <remote-pc-ip>:11434`) | Zero API gen fee (~$0.15 est. electricity); requires `ServerAliveInterval=30` |

> **Why not run 12B/26B on the laptop?** A 6 GB VRAM GPU cannot hold 12B (`7.6 GB`) or 26B weights without heavy CPU offloading, causing severe latency spikes and timeouts. Offloading inference to the 16 GB RTX 5070 Ti resolved VRAM bottlenecks.

---

## 3. Phase II Screening: 5 Local Models vs 3 Cloud APIs

### 3.1 Objective Screening (126 Questions: 42 Maths, 42 Science, 42 SST; 63 MCQ, 63 Assertion-Reason)

| Model | Hosting | Valid / 126 | Accuracy (Valid) | Maths | Science | SST | Mean Latency |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Meta Muse Ember 1.1** | Cloud API | 108 / 126 | **98.15%** | — | — | — | 4.23 s |
| **Cloud Gemma 4 26B** | Cloud API | 95 / 126 | **96.84%** | — | — | — | 24.04 s |
| **Local Gemma 4 12B** (`low`) | Local RTX 5070 Ti | 67 / 126 | 95.52% | — | — | — | 39.87 s |
| **Gemini 3.5 Flash Lite** | Cloud API | 99 / 126 | 94.95% | — | — | — | 2.16 s |
| **Local Gemma 4 26B** (`default`) | Local RTX 5070 Ti | 117 / 126 | **94.87%** | **97.4%** | **92.3%** | **94.9%** | 7.76 s |
| **Local Qwen3 8B** (`low`) | Local RTX 5070 Ti | 92 / 126 | 94.57% | 100.0% | — | — | 28.42 s |
| **Local Gemma 4 E4B** (`low`) | Local RTX 5070 Ti | 92 / 126 | 91.30% | — | — | — | 14.02 s |
| **Local GPT-OSS 20B** (`low`) | Local RTX 5070 Ti | 94 / 126 | 82.98% | 93.8% | — | — | 1.14 s |

- **Strict Top-4 Common Set (71 Qs):** Local `gemma4:26b` **98.59% (70/71)** = Meta Muse Ember **98.59% (70/71)** > Gemini 3.5 Flash Lite **95.77%** = Qwen3 8B **95.77%**.
- **Strict All-6 Common Set (54 Qs):** Local `gemma4:26b` **98.15% (53/54)** = Meta Muse Ember **98.15% (53/54)**.

### 3.2 Written Rubric Screening (40 Questions, Unified Neutral `qwen3.5:27b` Judge, Provisional)

| Local Model | Score | Percentage |
| :--- | ---: | ---: |
| **Local Gemma 4 26B** (`default`) | **125.5 / 132.0** | **95.08%** |
| **Local Gemma 4 E4B** (`low`) | 104.5 / 132.0 | 79.17% |
| **Local Qwen3 8B** (`low`) | 96.0 / 132.0 | 72.73% |
| **Local GPT-OSS 20B** (`low`) | 94.0 / 132.0 | 71.21% |

---

## 4. Full Main (`1,670` Qs) Local Gemma 4 26B Evaluation

### 4.1 Current Generation & Grading Status

| Stage | Count | Notes |
| :--- | ---: | :--- |
| **Main Questions Total** | 1,670 | 764 deterministic objective + 906 written rubric (2022–2025) |
| **Local Answers Generated (`success`)** | **1,338** | 638 deterministic + 700 written rubric |
| **Generation Failed / Truncated** | 48 | Timeouts / 8,192-token thinking truncations (to retry with `--reasoning-effort low`) |
| **Awaiting Generation** | 284 | Paused while remote PC is offline |
| **Deterministic Graded (`$0.00`)** | **638 / 638** | 616 valid + 22 `manual_review` abstentions |
| **Vercel Written Graded** | **636 / 700** | 386 valid + 250 raw `manual_review` (29 deferred failures, 35 pending) |
| **Offline OR Resolution (`max(a,b)`)** | **165** | Resolved `both_attempted` OR choices at `$0.00` (leaves **85** rubric + **22** det = **107** `manual_review`) |
| **Total Valid Local Grades** | **1,167** | **2,516.0 / 2,589.0 (97.18%)**; isolated under `data/grades/local_phase2_vercel/gemma4-26b/main/` |

### 4.2 Strict 4-Way Common Question Set (`246` Questions, `776.0` Marks)

| Model | Overall % | Earned / Possible | English (25 Q) | Maths (82 Q) | Science (76 Q) | SST (63 Q) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Meta Muse Ember** (API) | **99.42%** | 771.5 / 776.0 | 99.19% | 99.34% | 99.73% | 99.43% |
| **Gemma 4 26B** (API) | **98.84%** | 767.0 / 776.0 | 98.11% | 99.12% | 98.67% | 99.43% |
| **Local Gemma 4 26B** | **98.65%** | 765.5 / 776.0 | 97.30% | 99.12% | 98.67% | 99.43% |
| **Gemini 3.5 Flash Lite** (API) | **98.65%** | 765.5 / 776.0 | 98.92% | 96.93% | 99.47% | 99.71% |

### 4.3 Pairwise Head-to-Head Comparisons (Maximized Common Question Sets)

| Comparison | Common Qs | Possible Marks | Local Gemma 4 26B | API Model | Subject Highlights |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **Local vs Cloud Gemma 4 26B** | 347 | 1,132.0 | **97.97%** | **98.45%** | Maths tied (**99.29%**); English 96.83% vs 97.58%; Science 97.59% vs 98.03%; SST 98.29% vs 98.98% |
| **Local vs Meta Muse Ember** | 336 | 1,122.0 | **97.37%** | **98.71%** | Local leads in Maths (**99.05%** vs 98.86%); Meta leads in Science (99.27% vs 97.09%) & SST (98.69% vs 95.74%) |
| **Local vs Gemini 3.5 Flash Lite** | 419 | 1,365.0 | **97.47%** | **98.02%** | Local leads in Maths (**98.59%** vs 96.55%, **+2.04%**); Gemini leads in SST (98.51% vs 96.57%) |

---

## 5. Judge Provider Comparison: Sarvam AI vs Vercel

1. **20-Case Controlled Pilot (`sarvam_reasoning_low_v3_spans_v1`):**
   - **20 / 20 completed** (`15` valid, `5` manual_review), **18 / 18 (100%)** exact numerical agreement with Vercel GLM 5.3 Flash, **67 / 67 (100%)** verified source-span evidence quotes, mean latency **2.842 s**, total cost **₹0.55994 excl. GST**.
2. **120-Question Production Overlap (`compare-sarvam` on identical local Gemma answers):**
   - **Exact mark agreement:** **93.26%** (`89` comparable scored cases)
   - **Within-one-mark agreement:** **100.0%** (**MAE: 0.0618 marks**)
   - **Evidence validity:** **100.0%** on both providers
   - **Latency (mean / P95):** Sarvam `3.386 s / 6.879 s` vs Vercel `4.617 s / 11.012 s`
   - **Cost per evaluation:** Sarvam `₹0.0372` excl. GST vs Vercel `$0.000179` (~`₹0.015`)
   - *Note:* Production evaluation was switched to Vercel for 100% methodological parity with the official benchmark and lower unit cost (`$0.1317` spent vs `$1.00` dedicated local allocation).

---

## 6. Operational, Speed & Reliability Findings

1. **Subject-Dependent Latency & Thinking Truncation:**
   - Maths and Science questions typically complete in **6.4–11.5 s/Q**, whereas long-form English reading-comprehension passages take **20–45 s/Q** and occasionally hit the `8,192`-token output ceiling in default thinking mode (`empty` content). Targeted retries with `--reasoning-effort low` recover these reliably.
2. **Concurrency Scaling (`gemma4:12b`, 12 Qs, `none`):**
   - `conc=1`: `731 Q/hr`, `conc=2`: `938 Q/hr`, `conc=4`: `1,451 Q/hr`. For `gemma4:26b` in default reasoning mode on 16 GB VRAM, `conc=1` with `--request-timeout 300` prevents VRAM/timeout thrashing.
3. **OR-Choice `manual_review` Rate (~40% Raw -> ~13% After `resolve-or`):**
   - Both Cloud Gemma 4 26B (`40.1%`, `234/820`) and Local Gemma 4 26B (`39.7%`, `213/537`) frequently answer **both** `(a)` and `(b)` on internal `OR` questions. Applying the official `max(a, b)` offline resolver (`ea465_local_vercel.py resolve-or`) resolves **165** cases at **$0.00**, leaving **85** genuine `manual_review` cases (`REVIEW:` / `ambiguous`).
4. **SSH Tunnel Stability:**
   - Long overnight runs require disabling Windows sleep and Wi-Fi adapter power saving on the remote PC, plus `-o ServerAliveInterval=30 -o ServerAliveCountMax=6` on the SSH tunnel.

---

## 7. Next Steps to Finalize Phase II

1. **Finish Main (`284` remaining + `48` failed):** Reconnect SSH tunnel to remote PC, resume `full1670_main`, then run targeted `--reasoning-effort low` retry on failed/empty items.
2. **Evaluate Remaining Main Answers on Vercel:** Run `ea465_local_vercel.py eval --split main --live` and `resolve-or --split main`.
3. **Run 2026 Held-Out (`330` Qs) for Memorisation Analysis:** Generate `heldout330_default` on `gemma4:26b`, evaluate under `ea465_local_vercel.py eval --split heldout --live` (same `$1.00` local budget allocation), and compare 2022–2025 Main vs 2026 Held-out scores.
