# React Native UI Expert — Project Memory

## Project: Windman Aviation App (ReactNativeCourse)

### Confirmed color system
- Background: `#090B14` (very dark navy — used in both flight_plan.tsx and WizardLayout)
- Primary accent: `#5E5CE6` (indigo/purple)
- Secondary accent: `#8C52FF` (purple)
- Weather: `#00BFFF` (cyan) — maps to `COLORS.weather`
- NOTAM: `#ff0080` — `COLORS.notam` (hot pink, distinct from severity colors)
- Severity critical: `#FF4B4B` (red)
- Severity warning: `#F59E0B` (amber)
- Route accent: `#38BDF8` (sky blue)
- POH/aircraft accent: `#F59E0B` (amber)
- Text primary: `#F8FAFC` = `COLORS.text`
- Text secondary: `#CBD5E1` = `COLORS.textSecondary`
- Text tertiary: `#8892C2` / `#6E77A6`

### COLORS/TYPOGRAPHY/SPACING source
`@/components/logbook/constants` — always import from here. Key COLORS: primary=#3B82F6, secondary=#8B5CF6, background=#0F172A, surface=#1E293B, border=rgba(255,255,255,0.1).

### Design patterns confirmed
- **Left-border accent cards**: `flexDirection: 'row'` + 4px colored `View` + content `View flex:1`. Always use `overflow: 'hidden'` on the outer card. Used consistently across ForecastStep, NotamStep, RagStep, SetupStep.
- **Pill-shaped tags**: `borderRadius: 100` + remove icon inside a small circular `View`. Tag bg uses color with 0.15 opacity.
- **Severity badge chips**: `borderRadius: 100`, bg = `severityColor + '22'`, border = `severityColor + '55'`, text = `severityColor`.
- **Wizard pill progress bar**: 3 `View` pills in a row, filled/unfilled via `backgroundColor`.
- **WizardLayout icon**: Circular `LinearGradient` container, 80×80px, `borderRadius: 40`.

### Component locations
- `frontend/components/flight-plan/` — SetupStep, ForecastStep, NotamStep, RagStep, WizardLayout, types.ts
- `frontend/app/(tabs)/flight_plan.tsx` — main screen (1460+ lines, all state/logic lives here)
- `frontend/components/logbook/constants.ts` — COLORS, SPACING, TYPOGRAPHY
- `frontend/components/ui/ThinkingAnimation` — loading animation component
- `frontend/components/ui/RainbowBorder` — decorative gradient border wrapper (used sparingly)

### types.ts exports
`WizardStep`, `BriefingMode` (added), `SetupStepProps`. All Animated types from RN.

### Architecture rules
- All business logic stays in `flight_plan.tsx`. Step components are pure UI with callback props.
- `SetupStepProps` interface is large (~30 props) — all passed directly from parent, no context.
- `BriefingMode` was a missing export that caused a TS error — added as `'weather' | 'notam' | 'rag' | 'full'`.

### AsyncStorage persistence pattern
- Hook: `frontend/hooks/usePersistedState.ts` — generic drop-in for useState. Loads on mount, persists on every set. Silent errors.
- Key scheme: `windman:<screen>:last_result` — e.g. `windman:forecast:last_result`, `windman:notam:last_result`, `windman:chat:last_messages`.
- Do NOT persist state that drives auto-fetch side effects (e.g. icaoTags in forecast) — only persist the AI result itself to avoid unnecessary API calls on restore.
- When a setter is called with functional updaters (`prev => ...`), rewrite to build the new array explicitly using the current state value captured in the closure, then pass it directly to the persisting setter.
