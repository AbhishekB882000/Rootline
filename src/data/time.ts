/**
 * Fixture dates are relative to the moment the app loads, so sample data never goes stale.
 * `at(-2, 14, 30)` = two days ago at 14:30 local time.
 */
export function at(dayOffset: number, hour = 10, minute = 0): string {
  const d = new Date()
  d.setDate(d.getDate() + dayOffset)
  d.setHours(hour, minute, 0, 0)
  return d.toISOString()
}

/** Start of the current week (Monday) as a day offset from today, e.g. -1 on a Tuesday. */
export const MONDAY_OFFSET = -((new Date().getDay() + 6) % 7)
