---
name: spectra-workflow
description: Use when the user asks to open, inspect, process, review, or export absorption/emission spectra in Spectra Workbench (光谱处理工具) using the spectra MCP tools, including human-in-the-loop checkpoints and exporting reproducible pipeline bundles.
---

# Spectra Workbench Interactive Workflow

This skill defines the standard SOP for operating Spectra Workbench through its MCP tools (`spectra_*`) with **mandatory human-in-the-loop checkpoints** so the user can inspect the live desktop GUI and optionally adjust curves manually between steps.

## Core Principles

1. **Always keep the GUI visible and synced**:
   - Open data via `spectra_open(..., select_all=True, focus_window=True)`.
   - After ANY pause where the user might have touched the GUI (`Ctrl+Z`, drag, delete noisy curve, change selection), **call `spectra_get_state()` FIRST** before applying the next processing step.
2. **Background subtraction defaults**:
   - Default to **`mode="wavelength"`** (subtract constant at a long-wavelength flat region).
   - If the user did not specify a wavelength, inspect with `spectra_inspect()` first and propose the flat tail wavelength (or let `spectra_subtract_baseline(mode="wavelength")` auto-pick it).
   - If the user provides a blank/solvent reference spectrum, use `mode="reference"` with `reference=<id/name/path>`.
3. **Never block inside a tool call**: Pause cleanly in the conversation after calling `spectra_preview()`.
4. **Default export bundle** (saved alongside the original data file):
   - Always include by default: `<stem>_pipeline.json`, `<stem>_repro.py`, and `<stem>_processed.csv`.
   - Set `include_figure=True` **only when the user asks for an exported image**.
   - Set `save_template=True` when the user wants a reusable path-free workflow template for future batches.

## Standard Procedure (Baseline → First-Peak Normalization → Export)

1. **Open & Pop Up GUI**
   - Call `spectra_open(paths=[...], clear_existing=False, select_all=True, focus_window=True)`.
   - Call `spectra_inspect(detect_peaks=True)` to inspect:
     - wavelength range (`wl_min`, `wl_max`)
     - suggested flat long-wavelength baseline (`suggested_baseline_nm`, `tail_stats`)
     - 800 nm detector jump (`jump_800_delta`)
     - candidate first exciton peak (`first_peak`)
   - If there is an obvious 800 nm jump and the user wants standard absorption cleanup, mention it or apply `spectra_transform(action="fix_jump_800")` before baseline subtraction.

2. **Background / Baseline Subtraction**
   - Default: `spectra_subtract_baseline(mode="wavelength", wave_nm=<user_or_suggested_nm>)`.
   - Reference blank (if requested): `spectra_subtract_baseline(mode="reference", reference=<blank>)`.

3. **Checkpoint 1 — Pause for User Review**
   - Call `spectra_preview(dpi=150)`.
   - Present a concise summary:
     - number of curves processed
     - exact baseline wavelength (or reference curve name) and subtracted values per curve
     - remind the user they can inspect the live desktop window and directly undo / delete / tweak if desired
   - **STOP and wait for user approval** before normalizing.

4. **Re-Sync & Normalize**
   - Once the user replies to continue, **first call `spectra_get_state()`** to reflect any manual edits made in the GUI.
   - Apply normalization:
     - Standard first-exciton peak: `spectra_normalize(mode="first_peak")`.
     - Or explicit wavelength if requested: `spectra_normalize(mode="wavelength", wave_nm=<nm>)`.
   - Call `spectra_preview(dpi=150)`.

5. **Checkpoint 2 — Confirm Peak Detection & Export Preference**
   - Report detected `peaks` (`peak_nm`) and any `failed` spectra.
   - If the user has not already said whether they want a figure exported, ask briefly whether to include `<stem>_plot.png` (default: No — export `_pipeline.json`, `_repro.py`, and `_processed.csv` only).
   - **STOP and wait for confirmation** unless the user already approved direct export after normalization.

6. **Export Workflow Bundle**
   - Call `spectra_export_pipeline(include_pipeline=True, include_repro_script=True, include_processed_data=True, include_figure=<bool>, save_template=<bool>)`.
   - Report the exact exported file paths in the original data directory.

## Reusing a Saved Pipeline on New Data

- Use `spectra_replay_pipeline(pipeline_path=..., files=[...])` to apply a saved `_pipeline.json` or `_template.json` to new spectra inside the live GUI, then follow with `spectra_preview()` and `spectra_export_pipeline()`.
