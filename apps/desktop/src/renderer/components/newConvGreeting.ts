import type { MsgKey } from '../i18n';

const EARLY_KEYS: readonly MsgKey[] = ['newConv.greetEarly1', 'newConv.greetEarly2'];
const MORNING_KEYS: readonly MsgKey[] = [
  'newConv.greetMorning1',
  'newConv.greetMorning2',
  'newConv.greetMorning3',
];
const NOON_KEYS: readonly MsgKey[] = ['newConv.greetNoon1', 'newConv.greetNoon2'];
const AFTERNOON_KEYS: readonly MsgKey[] = [
  'newConv.greetAfternoon1',
  'newConv.greetAfternoon2',
  'newConv.greetAfternoon3',
];
const EVENING_KEYS: readonly MsgKey[] = [
  'newConv.greetEvening1',
  'newConv.greetEvening2',
  'newConv.greetEvening3',
];
const NIGHT_KEYS: readonly MsgKey[] = [
  'newConv.greetNight1',
  'newConv.greetNight2',
  'newConv.greetNight3',
];

/** Pick a time-of-day dynamic greeting key for the empty conversation landing screen. */
export function pickNewConvGreetingKey(
  date: Date = new Date(),
  randomValue: number = Math.random(),
): MsgKey {
  const hour = date.getHours();
  let pool: readonly MsgKey[];
  if (hour >= 5 && hour < 9) {
    pool = EARLY_KEYS;
  } else if (hour >= 9 && hour < 12) {
    pool = MORNING_KEYS;
  } else if (hour >= 12 && hour < 14) {
    pool = NOON_KEYS;
  } else if (hour >= 14 && hour < 18) {
    pool = AFTERNOON_KEYS;
  } else if (hour >= 18 && hour < 23) {
    pool = EVENING_KEYS;
  } else {
    pool = NIGHT_KEYS;
  }
  const idx = Math.min(pool.length - 1, Math.max(0, Math.floor(randomValue * pool.length)));
  return pool[idx];
}
