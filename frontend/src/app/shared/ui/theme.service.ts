import { DOCUMENT, DestroyRef, Injectable, inject, signal } from '@angular/core';

export type ThemePreference = 'system' | 'light' | 'dark';

const STORAGE_KEY = 'tb.appearance';

@Injectable({ providedIn: 'root' })
export class ThemeService {
  private readonly document = inject(DOCUMENT);
  private readonly themeColor = this.document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  private readonly window = this.document.defaultView;
  private readonly systemTheme = this.window?.matchMedia?.('(prefers-color-scheme: dark)');
  private readonly selected = signal<ThemePreference>(this.readPreference());
  readonly preference = this.selected.asReadonly();

  constructor() {
    this.apply();
    const update = () => this.apply();
    this.systemTheme?.addEventListener('change', update);
    inject(DestroyRef).onDestroy(() => this.systemTheme?.removeEventListener('change', update));
  }

  setPreference(preference: ThemePreference): void {
    this.selected.set(preference);
    this.apply();

    try {
      this.window?.localStorage.setItem(STORAGE_KEY, preference);
    } catch {
      // The selected appearance still applies for this session.
    }
  }

  private apply(): void {
    const preference = this.selected();
    const dark = preference === 'dark' || (preference === 'system' && this.systemTheme?.matches);
    this.document.documentElement.dataset['theme'] = dark ? 'dark' : 'light';
    this.themeColor?.setAttribute('content', dark ? '#151e1a' : '#eff0ec');
  }

  private readPreference(): ThemePreference {
    try {
      const value = this.window?.localStorage.getItem(STORAGE_KEY);
      return value === 'light' || value === 'dark' ? value : 'system';
    } catch {
      return 'system';
    }
  }
}
