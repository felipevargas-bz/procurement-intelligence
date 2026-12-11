---
name: "Procurement Intelligence"
description: "A calm procurement workbench for requirements, evidence and decisions."
colors:
  paper: "#f5f7fb"
  surface: "#ffffff"
  rail: "#eef1f8"
  ink: "#17243d"
  muted: "#526079"
  line: "#dce2ef"
  control: "#8794af"
  accent: "#4355d7"
  accent-hover: "#3144b5"
  selected: "#edf2ff"
  dark: "#192541"
  light-ink: "#f4f6ff"
  light-muted: "#c7d1eb"
  mint: "#bac6ff"
  danger: "#852f32"
  danger-surface: "#faeaea"
  warning: "#6d491a"
  warning-surface: "#f5ebd5"
  on-accent: "#ffffff"
  paper-dark: "#121a2c"
  surface-dark: "#19243a"
  rail-dark: "#222f48"
  ink-dark: "#edf2ff"
  muted-dark: "#b9c5e1"
  line-dark: "#3c4a69"
  control-dark: "#8997b9"
  accent-dark: "#5365e2"
  accent-hover-dark: "#c5d0ff"
  selected-dark: "#2c3b70"
  danger-dark: "#ffc4c8"
  danger-surface-dark: "#4d2938"
  warning-dark: "#ffda9d"
  warning-surface-dark: "#493b29"
typography:
  headline:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "2rem"
    fontWeight: 650
    lineHeight: 1.18
    letterSpacing: "-0.035em"
  section:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "1.75rem"
    fontWeight: 650
    lineHeight: 1.18
    letterSpacing: "-0.025em"
  title:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 650
    lineHeight: 1.18
    letterSpacing: "-0.018em"
  body:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "DM Sans, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 600
    lineHeight: 1.55
rounded:
  panel: "0.75rem"
  control: "0.45rem"
  tag: "0.3rem"
spacing:
  navigation: "0.5rem"
  panel: "1rem"
  workspace: "1.5rem"
  sheet-gap: "1rem"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    padding: "0.53rem 0.85rem"
    height: "2.75rem"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0.53rem 0.85rem"
    height: "2.75rem"
  text-field:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0.55rem 0.75rem"
    height: "2.75rem"
  stage-navigation:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "0.35rem"
  task-panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "1rem 1.25rem"
  purchase-example:
    backgroundColor: "{colors.selected}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "0.85rem 1rem"
  outcome-clarification:
    backgroundColor: "{colors.warning-surface}"
    textColor: "{colors.warning}"
    rounded: "{rounded.tag}"
    padding: "0.15rem 0.4rem"
---

# Design System: Procurement Intelligence

## Overview

**Creative North Star: "Procurement workbench"**

A focused interface for completing one procurement task at a time. A compact rail locates the work, a breadcrumb identifies the purchase, and the stage control shows where the owner is in the comparison.

Cool surfaces and navy type carry the reading order. Indigo emphasizes the action and current position. Requirements, reviewed facts, source evidence and the resulting decision have distinct places in the workflow.

**Key Characteristics**

- A compact shell with a separate searchable comparison directory
- One active stage with a visible current state
- Readable facts beside original evidence, with a narrow-screen switch
- Shared light and dark semantics and local DM Sans typography

## Colors

### Primary

- **Action indigo** marks primary actions, selected stage numbers and keyboard focus. Its darker light-mode hover and lighter dark-mode emphasis follow the appearance tokens.
- **Selection tint** identifies the current stage and keeps the example and recommendation visually distinct from editable content.

### Neutral

- **Cool canvas** separates the working area from the white light-mode surface or elevated navy dark-mode surface.
- **Navy ink** and **supporting ink** carry the text hierarchy. **Divider** delineates adjacent material. **Control stroke** marks editable fields.
- **Error** and **clarification** use their own paired ink and tinted surface. The label explains the state in either appearance.

## Typography

DM Sans is served locally with system fallbacks. Use the 32px workbench title, 28px stage heading, 22px panel heading, 16px reading size and 14px field label. Compact navigation and secondary labels use the smaller end of the same scale. Body copy can wrap at 68ch. Use tabular numerals in the comparison table where prices need to align.

## Layout

The desktop frame is capped at 100rem. The rail is 14.5rem and contracts to 11.75rem at 64rem. The stage bar uses four equal columns above 47rem and two columns at or below 47rem. At that narrower width, the rail becomes horizontal navigation and recent comparisons give way to the full directory action.

Intake pairs a form with the saved quote queue. Review puts editable facts and original evidence in adjacent columns above 54rem. At 54rem and below, review uses a labeled Facts and Evidence switch with the selected view identified. The narrowest fields and example stack at 28rem. Captions and source text can wrap. A comparison's scroll region belongs to the results table itself.

## Elevation & Depth

Working surfaces use tonal contrast and thin dividers. The settings popover uses an offset, softly blurred shadow to indicate that it floats above the workspace. The example and recommendation use a selection tint at the same surface level.

## Shapes

Task surfaces use a 0.75rem radius. Standard fields and buttons use a 0.45rem radius. Outcome labels use a more compact 0.3rem radius and numbered stages use small circles. Focus rings are 2px with an offset. The control hierarchy should stay readable without relying on corner shape.

## Components

### Buttons

Indigo marks the main action of the active task. Secondary controls use the working surface and a divider border. Default controls are at least 2.75rem tall. The persistent account strip uses compact controls on narrow screens. Reduced-motion preference removes decorative button transitions while retaining visible state changes.

### Fields and example

Visible labels remain alongside their controls. The example has its own heading and explicit insertion action. It starts outside the textarea and replacement is deliberate. Validation appears near the affected field and the field shows an invalid border.

### Navigation

The rail opens the comparison directory or starts a purchase. Four numbered stage buttons hold the sequence with an explicitly current step. Disabled steps remain identifiable. Progress by revealing the next task while keeping entered work and selected evidence in context.

### Review and report

A quote picker anchors the facts/evidence pair. Present provenance near each reviewed value, with source text in its own reading surface. Lead the decision with the preliminary recommendation and use labeled outcome pills in the comparison. Keep rates, generated questions and the report close to the result. Operational diagnostics and advanced settings use secondary disclosure.

## Do's and Don'ts

- Do put the current task, its next action and useful recovery in the first reading path.
- Do keep original source material and the owner's reviewed values close enough to compare.
- Do name business states in words and pair semantic color with text.
- Do let long titles, translated labels and meaningful units wrap.
- Do not build one continuous page of unrelated forms.
- Do not use raw identifiers, internal states or schema keys as primary labels.
- Do not present clarification or incomplete review as a failed requirement.
- Do not place account controls, diagnostics or technical export options alongside the main purchase action.
