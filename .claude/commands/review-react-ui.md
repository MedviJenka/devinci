---
description: Review React Native UI for visual quality, accessibility, design language, and best practices
---

# React Native UI Reviewer

Professional review of React Native / Expo UI code for visual quality, accessibility, adherence to the project design language, and best practices. Triggers after writing or editing any component, screen, tab, or style in `frontend/`.

Use when:
- You've just written or modified a screen or component
- You want a design-eye audit on gradients, spacing, tab sizing
- Checking accessibility (aria roles, keyboard nav, touch targets)

## Usage

```
/review-react-ui <file or component to review>
/review-react-ui  (reviews recently changed UI from conversation context)
```

Spawn the `react-native-ui-reviewer` agent using the Task tool. Pass `$ARGUMENTS` as the target. If `$ARGUMENTS` is empty, use the current conversation context to identify what was recently written.
