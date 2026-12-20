import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { NavRailComponent } from './nav-rail.component';
import { RightRailComponent } from './right-rail.component';
import { SessionStore } from '../core/state/session.store';

@Component({
  selector: 'tb-app-shell',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterOutlet, NavRailComponent, RightRailComponent],
  host: { class: 'block min-h-screen bg-background text-foreground' },
  template: `
    <a href="#main-content" class="sr-only z-50 rounded-lg bg-card p-3 focus:not-sr-only focus:fixed focus:left-4 focus:top-4">
      Skip to content
    </a>
    <tb-nav-rail class="block min-[800px]:hidden" [userId]="userId()" [mobileBar]="true" />

    <div class="app-layout">
      <header class="side-rail hidden min-[800px]:block">
        <tb-nav-rail [userId]="userId()" />
      </header>

      <main id="main-content" class="app-main" tabindex="-1">
        <router-outlet />
      </main>

      <aside class="app-aside hidden min-[1152px]:block">
        <tb-right-rail />
      </aside>
    </div>
  `
})
export class AppShellComponent {
  private readonly session = inject(SessionStore);
  readonly userId = this.session.userId;
}
