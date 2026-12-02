import { Pipe, PipeTransform } from '@angular/core';

/** "3 minutes ago" / "in 2 hours" from a backend naive-UTC ISO string. */
@Pipe({ name: 'ago' })
export class AgoPipe implements PipeTransform {
  transform(value: string | null | undefined): string {
    if (!value) return '—';
    const then = Date.parse(value.endsWith('Z') ? value : value + 'Z');
    if (Number.isNaN(then)) return '—';
    const secs = Math.round((then - Date.now()) / 1000);
    const future = secs > 0;
    let s = Math.abs(secs);
    const units: [number, string][] = [
      [60, 'second'], [60, 'minute'], [24, 'hour'], [7, 'day'], [4.35, 'week'],
      [12, 'month'], [Number.POSITIVE_INFINITY, 'year'],
    ];
    let unit = 'second';
    for (const [size, name] of units) {
      if (s < size) { unit = name; break; }
      s = Math.floor(s / size);
      unit = name;
    }
    if (s <= 0) return 'just now';
    const plural = s === 1 ? '' : 's';
    return future ? `in ${s} ${unit}${plural}` : `${s} ${unit}${plural} ago`;
  }
}

/** Seconds → "2h 14m" style compact duration. */
@Pipe({ name: 'duration' })
export class DurationPipe implements PipeTransform {
  transform(seconds: number | null | undefined): string {
    if (!seconds || seconds <= 0) return '—';
    const d = Math.floor(seconds / 86400);
    const h = Math.floor((seconds % 86400) / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    if (d) return `${d}d ${h}h`;
    if (h) return `${h}h ${m}m`;
    if (m) return `${m}m`;
    return `${Math.round(seconds)}s`;
  }
}
