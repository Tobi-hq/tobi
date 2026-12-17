import { describe, expect, it } from 'vitest';
import { pickNewConvGreetingKey } from '../src/renderer/components/newConvGreeting';

function dateAt(hour: number, minute = 0): Date {
  return new Date(2026, 11, 17, hour, minute, 0);
}

describe('pickNewConvGreetingKey', () => {
  it('selects matching time-of-day bucket keys across all 6 periods', () => {
    expect(pickNewConvGreetingKey(dateAt(6, 0), 0)).toBe('newConv.greetEarly1');
    expect(pickNewConvGreetingKey(dateAt(10, 0), 0)).toBe('newConv.greetMorning1');
    expect(pickNewConvGreetingKey(dateAt(12, 30), 0)).toBe('newConv.greetNoon1');
    expect(pickNewConvGreetingKey(dateAt(15, 0), 0)).toBe('newConv.greetAfternoon1');
    expect(pickNewConvGreetingKey(dateAt(21, 0), 0)).toBe('newConv.greetEvening1');
    expect(pickNewConvGreetingKey(dateAt(2, 0), 0)).toBe('newConv.greetNight1');
  });

  it('clamps random values safely at bucket boundaries', () => {
    expect(pickNewConvGreetingKey(dateAt(6, 0), 0.9999)).toBe('newConv.greetEarly2');
    expect(pickNewConvGreetingKey(dateAt(10, 0), 0.9999)).toBe('newConv.greetMorning3');
    expect(pickNewConvGreetingKey(dateAt(23, 30), -0.5)).toBe('newConv.greetNight1');
    expect(pickNewConvGreetingKey(dateAt(23, 30), 1.5)).toBe('newConv.greetNight3');
  });
});
