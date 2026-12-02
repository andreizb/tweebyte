import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { RouterLink, RouterLinkActive } from '@angular/router';
import { LogoComponent } from '../shared/ui/logo/logo.component';
import { ButtonComponent } from '../shared/ui/button/button.component';
import { SessionStore } from '../core/state/session.store';

interface NavItem {
  label: string;
  path: string;
  icon: string; // SVG path data (24x24, stroke)
}

const NAV: NavItem[] = [
  { label: 'Home', path: '/home', icon: 'M3 11.5 12 4l9 7.5M5 10v10h5v-6h4v6h5V10' },
  { label: 'Explore', path: '/explore', icon: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM15.5 8.5l-2 5-5 2 2-5 5-2Z' },
  { label: 'Search', path: '/search', icon: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM21 21l-4.3-4.3' },
  { label: 'Collections', path: '/shelves', icon: 'M5 3h14v18l-7-4-7 4z' },
  { label: 'AI', path: '/ai', icon: 'M12 3v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2.1 2.1m8.6 8.6 2.1 2.1m0-12.8-2.1 2.1M7.7 16.3 5.6 18.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z' },
  { label: 'Settings', path: '/settings', icon: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM19.4 13a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-2.7 1.1V21a2 2 0 1 1-4 0v-.1A1.6 1.6 0 0 0 7 19.4a1.6 1.6 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0-1.1-2.7H1a2 2 0 1 1 0-4h.1A1.6 1.6 0 0 0 2.6 7a1.6 1.6 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H7a1.6 1.6 0 0 0 1-1.5V1a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 2.7 1.1 1.6 1.6 0 0 0 .3-1.8l.1-.1' }
];

/**
 * Desktop sidebar and compact navigation (`mobileBar`).
 * Profile path is user-specific; the compose CTA routes to /compose.
 */
@Component({
  selector: 'tb-nav-rail',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, RouterLinkActive, LogoComponent, ButtonComponent, NgTemplateOutlet],
  template: `
    @if (!mobileBar()) {
      <nav class="desktop-nav" aria-label="Primary">
        <a routerLink="/home" class="brand-home" aria-label="Tweebyte home"><tb-logo /></a>

        <div class="grid gap-1">
          @for (item of nav; track item.path) {
            <a [routerLink]="item.path" routerLinkActive="current" ariaCurrentWhenActive="page" class="nav-link">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path [attr.d]="item.icon" />
              </svg>
              {{ item.label }}
            </a>
          }
          <a [routerLink]="profilePath()" routerLinkActive="current" ariaCurrentWhenActive="page" class="nav-link">
            <ng-container [ngTemplateOutlet]="profileIcon" />
            Profile
          </a>
        </div>

        <a tbButton variant="brand" size="lg" routerLink="/compose" class="mt-4 justify-start">
          <ng-container [ngTemplateOutlet]="composeIcon" />
          Post
        </a>

        <div class="mt-auto flex items-center gap-2 border-t border-border pt-3">
          <a [routerLink]="profilePath()" class="account-link" [attr.aria-label]="'Profile for ' + (username() ?? 'you')">
            <span class="account-avatar" aria-hidden="true">{{ initial() }}</span>
            <span class="truncate text-sm font-bold">{{ username() ?? 'You' }}</span>
          </a>
          <button type="button" class="icon-control" (click)="logout()" aria-label="Log out" title="Log out">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M10 17l5-5-5-5m5 5H3m9-8h7a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-7" />
            </svg>
          </button>
        </div>
      </nav>
    } @else {
      <header class="mobile-masthead">
        <a routerLink="/home" class="brand-home" aria-label="Tweebyte home"><tb-logo /></a>
        <details #more class="relative" tabindex="-1" (keydown.escape)="more.open = false; moreTrigger.focus()">
          <summary #moreTrigger class="icon-control more-trigger" aria-label="More options">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <circle cx="5" cy="12" r="1.7" /><circle cx="12" cy="12" r="1.7" /><circle cx="19" cy="12" r="1.7" />
            </svg>
          </summary>
          <div class="more-menu surface">
            <a routerLink="/shelves" routerLinkActive="current" ariaCurrentWhenActive="page" class="nav-link" (click)="more.open = false">Collections</a>
            <a routerLink="/ai" routerLinkActive="current" ariaCurrentWhenActive="page" class="nav-link" (click)="more.open = false">AI</a>
            <a routerLink="/settings" routerLinkActive="current" ariaCurrentWhenActive="page" class="nav-link" (click)="more.open = false">Settings</a>
            <button type="button" class="nav-link w-full" (click)="logout()">Log out</button>
          </div>
        </details>
      </header>

      <nav class="mobile-nav" aria-label="Primary">
        @for (item of mobileNav; track item.path) {
          <a [routerLink]="item.path" routerLinkActive="current" ariaCurrentWhenActive="page" class="tab-link">
            <span class="tab-icon">
              <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path [attr.d]="item.icon" />
              </svg>
            </span>
            <span>{{ item.label }}</span>
          </a>
        }
        <a routerLink="/compose" routerLinkActive="current" ariaCurrentWhenActive="page" class="tab-link">
          <span class="tab-compose"><ng-container [ngTemplateOutlet]="composeIcon" /></span>
          <span>Post</span>
        </a>
        <a [routerLink]="profilePath()" routerLinkActive="current" ariaCurrentWhenActive="page" class="tab-link">
          <span class="tab-icon"><ng-container [ngTemplateOutlet]="profileIcon" /></span>
          <span>Profile</span>
        </a>
      </nav>
    }

    <ng-template #composeIcon>
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M12 5v14M5 12h14" />
      </svg>
    </ng-template>
    <ng-template #profileIcon>
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM5 21a7 7 0 0 1 14 0" />
      </svg>
    </ng-template>
  `,
  styles: `
    .desktop-nav {
      display: flex;
      min-height: calc(100dvh - 4rem);
      flex-direction: column;
      padding-inline: 3px;
    }

    .brand-home {
      display: inline-flex;
      align-items: center;
      align-self: flex-start;
      min-height: 48px;
      border-radius: 0.75rem;
    }

    .desktop-nav .brand-home {
      margin: 0 0 2rem 0.5rem;
    }

    .nav-link {
      display: flex;
      min-height: 2.875rem;
      align-items: center;
      gap: 0.75rem;
      border-radius: 0.75rem;
      padding-inline: 0.875rem;
      font-size: 0.9375rem;
      font-weight: 580;
      color: hsl(var(--muted-foreground));
      transition: background-color var(--motion-quick), color var(--motion-quick);
    }

    .nav-link svg {
      flex-shrink: 0;
    }

    .nav-link:hover, .nav-link.current {
      color: hsl(var(--accent-foreground));
      background: hsl(var(--accent));
    }

    .nav-link.current {
      font-weight: 720;
    }

    .desktop-nav > a[tbButton] {
      margin-block-end: 1.75rem;
    }

    .account-link {
      display: flex;
      min-width: 0;
      flex: 1;
      align-items: center;
      gap: 0.625rem;
      padding: 0.25rem;
      border-radius: 0.75rem;
    }

    .account-link:hover {
      background: hsl(var(--accent));
    }

    .account-avatar {
      display: grid;
      width: 2.25rem;
      height: 2.25rem;
      flex-shrink: 0;
      place-items: center;
      border-radius: 50%;
      background: hsl(var(--accent));
      color: hsl(var(--accent-foreground));
      font-weight: 750;
    }

    .mobile-masthead {
      display: flex;
      width: min(100% - 2rem, 40rem);
      align-items: center;
      justify-content: space-between;
      margin-inline: auto;
      padding-block-start: max(0.5rem, env(safe-area-inset-top, 0px));
    }

    .more-trigger {
      cursor: pointer;
      list-style: none;
    }

    .more-trigger::-webkit-details-marker {
      display: none;
    }

    .more-menu {
      position: absolute;
      inset: calc(100% + 0.25rem) 0 auto auto;
      z-index: 20;
      min-width: 10rem;
      padding: 0.375rem;
      box-shadow: 0 8px 24px hsl(var(--foreground) / 0.12);
    }

    .mobile-nav {
      position: fixed;
      inset: auto 0 0;
      z-index: 30;
      display: grid;
      grid-template-columns: repeat(5, minmax(0, 1fr));
      justify-items: stretch;
      gap: 0.125rem;
      min-height: var(--mobile-nav-height);
      padding: 0.375rem max(0.35rem, env(safe-area-inset-right, 0px)) calc(0.375rem + env(safe-area-inset-bottom, 0px)) max(0.35rem, env(safe-area-inset-left, 0px));
      border-top: 1px solid hsl(var(--border));
      background: hsl(var(--card));
    }

    .tab-link {
      display: flex;
      min-width: 0;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 0.1rem;
      border-radius: 0.5rem;
      color: hsl(var(--muted-foreground));
      font-size: 0.6875rem;
      font-weight: 600;
    }

    .tab-link.current {
      color: hsl(var(--accent-foreground));
      font-weight: 750;
    }

    .tab-icon, .tab-compose {
      display: grid;
      width: min(3rem, 100%);
      height: 1.875rem;
      place-items: center;
      border-radius: 0.625rem;
    }

    .current .tab-icon {
      background: hsl(var(--accent));
    }

    .tab-compose {
      background: hsl(var(--brand));
      color: hsl(var(--brand-foreground));
    }
  `
})
export class NavRailComponent {
  readonly userId = input<string | null>(null);
  readonly mobileBar = input(false);

  private readonly session = inject(SessionStore);
  readonly username = this.session.username;

  readonly nav = NAV;
  readonly mobileNav = NAV.slice(0, 3);

  profilePath(): string[] {
    const id = this.userId();
    return id ? ['/profile', id] : ['/home'];
  }

  initial(): string {
    return (this.username() ?? 'Y').charAt(0).toUpperCase();
  }

  logout(): void {
    this.session.clear();
    location.assign('/login');
  }
}
