import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { toSignal } from '@angular/core/rxjs-interop';
import { catchError, of } from 'rxjs';
import { TweetService } from '../core/api/services/tweet.service';
import { RecommendationService } from '../core/api/services/recommendation.service';
import { SessionStore } from '../core/state/session.store';
import { ViewerStateService } from '../core/state/viewer-state.service';
import { GatewaySelectorComponent } from './gateway-selector.component';
import { AvatarComponent } from '../shared/ui/avatar/avatar.component';
import { FollowButtonComponent } from '../shared/ui/follow-button/follow-button.component';

/**
 * Right rail: the connection panel (neutral gateway selector), trends, and who-to-follow.
 * Data is best-effort; failures collapse to empty cards rather than erroring the shell.
 */
@Component({
  selector: 'tb-right-rail',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, GatewaySelectorComponent, FollowButtonComponent, AvatarComponent],
  template: `
    <div class="grid gap-4 min-[1152px]:pt-8">
      <a routerLink="/search" class="rail-discovery surface flex min-h-12 items-center gap-2.5 px-4 text-sm font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
          <path d="M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM21 21l-4.3-4.3" />
        </svg>
        Search people
      </a>

      <section class="rail-discovery surface" aria-labelledby="trends-heading">
        <h2 id="trends-heading" class="section-heading px-4 pb-2 pt-4">Trends</h2>
        <ul class="px-2 pb-2">
          @for (t of trends(); track t.text) {
            <li>
              <a
                [routerLink]="['/explore']"
                [queryParams]="{ tag: t.text }"
                class="flex min-h-11 items-center gap-3 rounded-lg px-2 py-2 transition-colors hover:bg-accent"
              >
                <span class="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-accent text-sm font-bold text-accent-foreground" aria-hidden="true">#</span>
                <span class="min-w-0 flex-1 truncate text-sm font-semibold">#{{ t.text }}</span>
                @if (t.count) {
                  <span class="shrink-0 text-xs tabular-nums text-muted-foreground">{{ formatCount(t.count) }} posts</span>
                }
              </a>
            </li>
          } @empty {
            <li class="px-2 pb-2 pt-1 text-sm text-muted-foreground">No trends to show right now.</li>
          }
        </ul>
      </section>

      <section class="rail-discovery surface" aria-labelledby="suggestions-heading">
        <h2 id="suggestions-heading" class="section-heading px-4 pb-2 pt-4">Who to follow</h2>
        <ul class="px-2 pb-2">
          @for (u of suggestions(); track u.id) {
            <li class="flex items-center gap-2 rounded-lg px-2 py-2">
              <a [routerLink]="['/profile', u.id]" class="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg">
                <tb-avatar [name]="u.user_name" size="sm" aria-hidden="true" />
                <span class="min-w-0">
                  <span class="block truncate text-sm font-semibold">{{ u.user_name }}</span>
                  <span class="block truncate text-xs text-muted-foreground">&#64;{{ u.user_name }}</span>
                </span>
              </a>
              <tb-follow-button
                [meId]="meId()"
                [targetId]="u.id ?? ''"
                [initial]="followedIds().has(u.id ?? '') ? 'following' : 'idle'"
                size="sm"
              />
            </li>
          } @empty {
            <li class="px-2 pb-2 pt-1 text-sm text-muted-foreground">No suggestions right now.</li>
          }
        </ul>
      </section>

      <tb-gateway-selector />
    </div>
  `
})
export class RightRailComponent {
  private readonly tweets = inject(TweetService);
  private readonly recs = inject(RecommendationService);
  private readonly session = inject(SessionStore);
  private readonly viewerState = inject(ViewerStateService);

  readonly meId = this.session.userId;

  readonly trends = toSignal(
    this.tweets.popularHashtags().pipe(catchError(() => of([]))),
    { initialValue: [] }
  );

  readonly suggestions = toSignal(
    (this.session.userId()
      ? this.recs.whoToFollow(this.session.userId()!)
      : of([])
    ).pipe(catchError(() => of([]))),
    { initialValue: [] }
  );

  /**
   * Ids the viewer already follows, so a suggested account that is already followed renders
   * `Following` rather than `Follow`. Read once via the shared viewer-state cache; empty
   * until it resolves and on any failure (best-effort).
   */
  readonly followedIds = toSignal(this.viewerState.followedIds(this.session.userId()), {
    initialValue: new Set<string>() as ReadonlySet<string>
  });

  formatCount(n: number): string {
    if (n >= 1_000_000) {
      return `${(n / 1_000_000).toFixed(1)}M`;
    }
    if (n >= 1_000) {
      return `${(n / 1_000).toFixed(1)}K`;
    }
    return String(n);
  }
}
