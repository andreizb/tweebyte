import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  effect,
  ElementRef,
  inject,
  OnInit,
  viewChild
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { TweetDto } from '../../core/api/models/tweet.model';
import { UserSummaryDto } from '../../core/api/models/user.model';
import { InteractionService } from '../../core/api/services/interaction.service';
import { UserService } from '../../core/api/services/user.service';
import { InteractionStore } from '../../core/state/interaction.store';
import { SessionStore } from '../../core/state/session.store';
import { ViewerStateService } from '../../core/state/viewer-state.service';
import { ComposeBoxComponent } from '../../shared/ui/compose-box/compose-box.component';
import { TweetCardComponent } from '../../shared/ui/tweet-card/tweet-card.component';
import { FeedStore } from './feed.store';

/**
 * M3 home timeline. Loads a paged feed via the FeedStore, hydrates per-tweet interaction
 * counts and backfills the missing tweet authors (each in ONE batched call), supports
 * optimistic compose-insert, and pages in more on scroll via an IntersectionObserver
 * sentinel. Skeleton, empty and error states included.
 *
 * Backend-agnostic: it only talks to the typed API services, which are gateway-relative.
 */
@Component({
  selector: 'tb-feed',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ComposeBoxComponent, TweetCardComponent, RouterLink],
  providers: [FeedStore],
  host: { class: 'block' },
  template: `
    <header class="page-heading">
      <h1>Home</h1>
    </header>

    <tb-compose-box (posted)="onPosted($event)" />

    <section class="surface mt-5" aria-labelledby="timeline-heading">
      <h2 id="timeline-heading" class="section-heading border-b border-border px-4 py-3.5 sm:px-5">Your timeline</h2>

      @if (store.loading()) {
        <div class="divide-y divide-border" role="status" aria-label="Loading timeline" data-testid="feed-skeletons">
          @for (s of skeletonRows; track s) {
            <div class="flex gap-3 px-4 py-5 sm:px-5" aria-hidden="true">
              <div class="skeleton h-11 w-11 rounded-full"></div>
              <div class="flex-1 space-y-2 py-1">
                <div class="skeleton h-3 w-1/3"></div>
                <div class="skeleton h-3 w-5/6"></div>
                <div class="skeleton h-3 w-2/3"></div>
              </div>
            </div>
          }
        </div>
      } @else if (store.error()) {
        <div class="empty-state" role="alert">
          <p class="text-muted-foreground">{{ store.error() }}</p>
          <button
            type="button"
            class="mt-1 min-h-11 rounded-lg bg-brand px-4 text-sm font-semibold text-brand-foreground"
            (click)="loadTimeline()"
          >
            Try again
          </button>
        </div>
      } @else if (store.isEmpty()) {
        <div class="empty-state" data-testid="feed-empty">
          <h2 class="section-heading">Welcome to Tweebyte</h2>
          <p class="max-w-sm text-muted-foreground">
            Find people to follow, or write your first post.
          </p>
          <a routerLink="/search" class="mt-1 inline-flex min-h-11 items-center rounded-lg px-3 text-sm font-semibold text-brand hover:bg-accent">Find people</a>
        </div>
      } @else {
        <ul data-testid="feed-list">
          @for (tweet of store.tweets(); track tweet.id) {
            <li>
              <tb-tweet-card [tweet]="tweet" />
            </li>
          }
        </ul>

        @if (store.loadingMore()) {
          <div class="flex justify-center py-6" role="status" aria-label="Loading more posts" data-testid="feed-loading-more">
            <span class="h-6 w-6 animate-spin rounded-full border-2 border-muted-foreground border-r-transparent"></span>
          </div>
        } @else if (store.exhausted()) {
          <p class="py-8 text-center text-sm text-muted-foreground">You're all caught up.</p>
        } @else {
          <div class="grid justify-items-center gap-2 px-4 py-4">
            @if (store.paginationError()) {
              <p class="text-sm text-muted-foreground" aria-live="polite">Couldn’t load more posts.</p>
            }
            <button type="button" class="min-h-11 rounded-lg px-4 text-sm font-semibold text-brand hover:bg-accent"
                    (click)="loadMorePosts()">
              {{ store.paginationError() ? 'Retry loading posts' : 'Load more posts' }}
            </button>
          </div>
        }

        <!-- Infinite-scroll sentinel -->
        <div #sentinel class="h-px w-full" aria-hidden="true"></div>
      }
    </section>
  `
})
export class FeedPage implements OnInit {
  readonly store = inject(FeedStore);
  private readonly interactions = inject(InteractionService);
  private readonly users = inject(UserService);
  private readonly interactionStore = inject(InteractionStore);
  private readonly session = inject(SessionStore);
  private readonly viewerState = inject(ViewerStateService);
  private readonly destroyRef = inject(DestroyRef);

  private readonly sentinel = viewChild<ElementRef<HTMLElement>>('sentinel');
  private observer?: IntersectionObserver;

  readonly skeletonRows = Array.from({ length: 6 }, (_, i) => i);

  ngOnInit(): void {
    this.loadTimeline();
  }

  loadTimeline(): void {
    void this.store.load().then(() => this.hydrate(this.store.tweets()));
  }

  loadMorePosts(): void {
    void this.store.loadMore().then(() => this.hydrate(this.store.tweets()));
  }

  constructor() {
    this.observer = new IntersectionObserver(
      (entries) => {
        if (!this.store.paginationError() && entries.some((entry) => entry.isIntersecting)) {
          this.loadMorePosts();
        }
      },
      { rootMargin: '600px 0px' }
    );
    // The #sentinel lives in the populated @else branch, so it is undefined during the initial
    // loading state — wiring the observer once in ngAfterViewInit attached nothing and broke
    // infinite scroll (loadMore never fired). Observe it REACTIVELY as the viewChild resolves.
    effect(() => {
      const target = this.sentinel()?.nativeElement;
      if (target) {
        this.observer?.observe(target);
      }
    });
    this.destroyRef.onDestroy(() => this.observer?.disconnect());
  }

  onPosted(tweet: TweetDto): void {
    this.store.prepend(tweet);
    // The compose card already carries its author (optimistic), so only counts need hydrating.
    this.hydrateCounts([tweet]);
  }

  /**
   * Hydrate interaction counts, the viewer's liked/retweeted state, and backfill the
   * missing tweet authors for the given tweets.
   */
  private hydrate(tweets: TweetDto[]): void {
    this.hydrateCounts(tweets);
    this.hydrateViewerState(tweets);
    this.hydrateAuthors(tweets);
  }

  /**
   * Light up the like/retweet buttons the viewer already acted on. The feed read carries
   * no viewer-state, so the viewer's own like/retweet sets are pulled once and intersected
   * with the visible ids. Best-effort: a failure leaves the buttons on their default.
   */
  private hydrateViewerState(tweets: TweetDto[]): void {
    const ids = tweets.map((t) => t.id).filter((id): id is string => !!id);
    this.viewerState.hydrateInteractions(this.session.userId(), ids);
  }

  /**
   * GET /tweets/{uid}/feed omits the embedded `user`, so cards would render "Unknown".
   * Collect the distinct author ids that lack a summary, batch-read them in ONE request,
   * and merge each summary back onto its tweets via the store.
   */
  private hydrateAuthors(tweets: TweetDto[]): void {
    const ids = [
      ...new Set(
        tweets
          .filter((t) => !t.user && t.user_id)
          .map((t) => t.user_id as string)
      )
    ];
    if (ids.length === 0) {
      return;
    }
    this.users.summaries(ids).subscribe({
      next: (summaries) => {
        const byUserId = new Map<string, UserSummaryDto>();
        for (const summary of summaries) {
          if (summary.id) {
            byUserId.set(summary.id, summary);
          }
        }
        this.store.mergeAuthors(byUserId);
      },
      error: () => {
        /* cards fall back to their @unknown placeholder; author backfill is best-effort */
      }
    });
  }

  /** One batched call hydrates counts + top reply for the given tweets. */
  private hydrateCounts(tweets: TweetDto[]): void {
    const ids = tweets.map((t) => t.id).filter((id): id is string => !!id);
    if (ids.length === 0) {
      return;
    }
    this.interactions
      .enrich(ids)
      .subscribe({
        next: (rows) => {
          for (const row of rows) {
            this.interactionStore.hydrate(row.tweet_id, {
              likes: row.likes,
              retweets: row.retweets,
              replies: row.replies
            });
          }
        },
        error: () => {
          /* counts already seeded from each card's own DTO; batch is best-effort */
        }
      });
  }
}
