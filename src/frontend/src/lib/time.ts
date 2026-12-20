/** Whether the ISO 8601 `time` is at or before `now` (epoch ms). */
export const hasPassed = (time: string, now: number) => Date.parse(time) <= now
