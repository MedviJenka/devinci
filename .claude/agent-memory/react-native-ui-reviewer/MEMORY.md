# Windman UI Reviewer — Agent Memory

## Design System
- Color tokens are in `frontend/components/logbook/constants.ts` (COLORS, SPACING, TYPOGRAPHY)
- Screen bg: `#090B14` (flight_plan) / `#071325` (CLAUDE.md spec) — inconsistency exists
- Design doc tokens: surface low `#101c2e`, elevated `#1f2a3d`, primary `#8fd6ff`
- App primary gradient: `['#5E5CE6', '#8C52FF']` — used on generate button, icon containers
- Accent colors: weather=`#00BFFF`, NOTAM=`#ff0080`, error=`#FF4B4B`, warning=`#F59E0B`
- Every screen must wrap with `SafeAreaLayoutWrapper` (not RN's `SafeAreaView`)

## Key Patterns Confirmed
- `authFetch` from `core/services/auth.ts` for all API calls
- `Services.FORECAST`, `Services.NOTAM` etc. from `core/services/settings.ts`
- `usePersistedState` hook exists but flight_plan.tsx manually uses AsyncStorage instead
- `Animated` from RN used for fade/spring — project hasn't migrated to reanimated v3 yet

## Flight Plan Screen Architecture
- `app/(tabs)/flight_plan.tsx` is the orchestrator (~946 lines after trimming)
- Wizard steps: setup → loading → forecast → notam → summary
- `WizardLayout.tsx` is a standalone chrome wrapper used by ForecastStep and NotamStep only
- SetupStep, ForecastStep, NotamStep are in `components/flight-plan/`
- Summary view (tabbed weather + NOTAM) is rendered inline inside flight_plan.tsx — NOT extracted

## Recurring Issues Found (flight plan review)
- `WizardLayout` uses RN's `SafeAreaView` directly instead of `SafeAreaLayoutWrapper` — breaks on Android
- `KeyboardAvoidingView` uses `undefined` on Android instead of `'height'` — standard pattern violated
- ICAO tag input logic duplicated verbatim between route section and NOTAM section in SetupStep
- `parseAirportsList` is called inline on every render without memoisation (creates new array on each render)
- `runWeather` and `runNotam` both call `parseAirportsList(airportsList)` — redundant double call
- Summary tab renderer uses an IIFE (`(() => { ... })()`) inside JSX — confusing pattern
- `ResultTabKey` type is defined inline inside the component function (line 177) — should be at module scope
- `getFlightPlanPayload` helper (lines 72-82) and `FlightPlanPayload` interface are defined but never used in the final render
- `WizardLayout` is not used by flight_plan.tsx at all (only by sub-steps) — prop set (stepTitle, stepSubtitle, stepDescription, iconName) is verbose for every call site
- `bottomContainer` in ForecastStep/NotamStep uses hardcoded `paddingBottom: 34` — not safe-area aware
- Tab filter pills use `paddingVertical: 7` — below 44pt touch target minimum
- `any` types scattered: `ForecastStepProps.data` uses typed interface but `RawWeather.metar/taf` are `any`; `iconName: any` in WizardLayout
- `Feather name="cloud-off"` — Feather icon set does not have `cloud-off`; will silently render blank

## Component Extraction Opportunities
- NOTAM inline renderer in flight_plan.tsx (lines 713-781) duplicates NotamStep's NotamCard — should reuse
- Forecast inline renderer in flight_plan.tsx (lines 783-837) duplicates ForecastStep card pattern
- Summary tab bar could be a standalone `<ResultTabBar>` component
- `SectionHeader` component (lines 103-150) is good — already extracted
