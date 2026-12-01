import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { ThemePreference, ThemeService } from '../../shared/ui/theme.service';

@Component({
  selector: 'tb-settings',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header class="page-heading connection-page">
      <h1>Settings</h1>
    </header>

    <section class="surface p-5 sm:p-6" aria-labelledby="appearance-heading">
      <fieldset aria-describedby="appearance-hint">
        <legend id="appearance-heading" class="section-heading">Appearance</legend>
        <p id="appearance-hint" class="mb-4 mt-2 text-sm text-muted-foreground">
          System follows the light or dark appearance on this device.
        </p>

        <div class="grid grid-cols-3 gap-1 rounded-lg bg-secondary p-1">
          @for (option of options; track option.value) {
            <label class="theme-option">
              <input
                type="radio"
                name="appearance"
                class="sr-only"
                [checked]="theme.preference() === option.value"
                (change)="theme.setPreference(option.value)"
              />
              {{ option.label }}
            </label>
          }
        </div>
      </fieldset>
    </section>
  `,
  styles: `
    .theme-option {
      display: grid;
      min-height: 2.75rem;
      place-items: center;
      border: 1px solid transparent;
      border-radius: 0.625rem;
      padding-inline: 0.25rem;
      color: hsl(var(--muted-foreground));
      cursor: pointer;
      font-size: 0.875rem;
      font-weight: 580;
      transition: background-color var(--motion-quick), color var(--motion-quick);
    }

    .theme-option:hover {
      background: hsl(var(--accent));
    }

    .theme-option:has(:checked) {
      border-color: hsl(var(--brand));
      background: hsl(var(--card));
      color: hsl(var(--foreground));
      font-weight: 750;
    }

    .theme-option:has(:focus-visible) {
      outline: 2px solid hsl(var(--ring));
      outline-offset: -2px;
    }
  `
})
export class SettingsPage {
  readonly theme = inject(ThemeService);
  readonly options: readonly { value: ThemePreference; label: string }[] = [
    { value: 'system', label: 'System' },
    { value: 'light', label: 'Light' },
    { value: 'dark', label: 'Dark' }
  ];
}
