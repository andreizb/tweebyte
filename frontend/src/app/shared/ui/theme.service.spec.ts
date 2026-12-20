import { TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ThemeService } from './theme.service';

afterEach(() => {
  TestBed.resetTestingModule();
  vi.unstubAllGlobals();
  localStorage.removeItem('tb.appearance');
  delete document.documentElement.dataset['theme'];
});

describe('ThemeService', () => {
  it('follows changes to the system appearance until a manual theme is selected', () => {
    const changes = new EventTarget();
    let matches = true;
    vi.stubGlobal('matchMedia', () => ({
      get matches() {
        return matches;
      },
      addEventListener: changes.addEventListener.bind(changes),
      removeEventListener: changes.removeEventListener.bind(changes)
    }));

    const theme = TestBed.inject(ThemeService);
    expect(theme.preference()).toBe('system');
    expect(document.documentElement.dataset['theme']).toBe('dark');

    matches = false;
    changes.dispatchEvent(new Event('change'));
    expect(document.documentElement.dataset['theme']).toBe('light');

    theme.setPreference('dark');
    changes.dispatchEvent(new Event('change'));
    expect(document.documentElement.dataset['theme']).toBe('dark');
    expect(localStorage.getItem('tb.appearance')).toBe('dark');
  });

  it('restores a saved theme and can return to the system preference', () => {
    localStorage.setItem('tb.appearance', 'light');
    const theme = TestBed.inject(ThemeService);
    expect(theme.preference()).toBe('light');
    expect(document.documentElement.dataset['theme']).toBe('light');

    theme.setPreference('system');
    expect(theme.preference()).toBe('system');
    expect(localStorage.getItem('tb.appearance')).toBe('system');
  });
});
