import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  inject,
  OnInit,
  signal
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { EMPTY, of, Subject, switchMap, timer } from 'rxjs';
import { catchError, distinctUntilChanged, map } from 'rxjs/operators';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { UserSummaryDto } from '../../core/api/models/user.model';
import { UserService } from '../../core/api/services/user.service';
import { AvatarComponent } from '../../shared/ui/avatar/avatar.component';
import { FollowButtonComponent } from '../../shared/ui/follow-button/follow-button.component';
import { RouterLink } from '@angular/router';
import { SessionStore } from '../../core/state/session.store';

/**
 * People search. Mirrors the backend `users/search/{term}` contract: a debounced query
 * (300 ms) that, once at least two characters are typed, returns matching user summaries.
 * Surfaces loading, empty-result and error states. Single-gateway-relative — backend
 * agnostic like the rest of the app.
 */
@Component({
  selector: 'tb-search',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, AvatarComponent, FollowButtonComponent, RouterLink],
  host: { class: 'block' },
  template: `
    <header class="page-heading">
      <h1>Search</h1>
    </header>

    <section class="surface" aria-label="People search">
      <div class="border-b border-border p-4 sm:p-5">
        <label for="people-search" class="mb-1.5 block text-sm font-bold">Search people</label>
        <div class="relative">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
               class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted-foreground" aria-hidden="true">
            <path d="M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM21 21l-4.3-4.3" stroke-linecap="round" />
          </svg>
          <input
            id="people-search"
            [(ngModel)]="term"
            (ngModelChange)="onTerm($event)"
            type="search"
            autocomplete="off"
            placeholder="Enter a username"
            class="field pl-10"
          />
        </div>
      </div>

      @if (loading()) {
        <div class="px-4 py-8 text-center" role="status" aria-label="Searching people" data-testid="search-loading">
          <span class="inline-block h-5 w-5 animate-spin rounded-full border-2 border-muted-foreground border-r-transparent"></span>
        </div>
      } @else if (error()) {
        <div class="empty-state" role="alert" data-testid="search-error">
          <p class="text-muted-foreground">Could not run that search. Please try again.</p>
        </div>
      } @else if (searched() && results().length === 0) {
        <div class="empty-state" data-testid="search-empty">
          <h2 class="section-heading break-all">No results for "{{ lastTerm() }}"</h2>
          <p class="text-muted-foreground">Check the spelling or try a shorter username.</p>
        </div>
      } @else if (results().length > 0) {
        <ul data-testid="search-results">
          @for (u of results(); track u.id) {
            <li class="flex items-center gap-3 border-b border-border px-4 py-3 last:border-b-0 sm:px-5">
              <a [routerLink]="['/profile', u.id]" class="flex min-w-0 flex-1 items-center gap-3 rounded-lg">
                <tb-avatar [name]="u.user_name" size="md" aria-hidden="true" />
                <span class="min-w-0">
                  <span class="block truncate font-bold">{{ u.user_name }}</span>
                  <span class="block truncate text-sm text-muted-foreground">&#64;{{ u.user_name }}</span>
                </span>
              </a>
              <tb-follow-button [meId]="meId()" [targetId]="u.id ?? ''" size="sm" />
            </li>
          }
        </ul>
      } @else {
        <p class="px-4 py-12 text-center text-sm text-muted-foreground" data-testid="search-idle">
          Enter at least two characters to find people by username.
        </p>
      }
    </section>
  `
})
export class SearchPage implements OnInit {
  private readonly users = inject(UserService);
  private readonly session = inject(SessionStore);
  private readonly destroyRef = inject(DestroyRef);

  private readonly query$ = new Subject<string>();

  term = '';
  readonly results = signal<UserSummaryDto[]>([]);
  readonly loading = signal(false);
  readonly error = signal(false);
  readonly searched = signal(false);
  readonly lastTerm = signal('');

  readonly meId = this.session.userId;

  ngOnInit(): void {
    this.query$
      .pipe(
        map((t) => t.trim()),
        distinctUntilChanged(),
        switchMap((term) => {
          this.error.set(false);
          if (term.length < 2) {
            this.results.set([]);
            this.searched.set(false);
            this.loading.set(false);
            return EMPTY;
          }
          this.loading.set(true);
          this.lastTerm.set(term);
          return timer(300).pipe(
            switchMap(() => this.users.search(term)),
            catchError(() => of(null))
          );
        }),
        takeUntilDestroyed(this.destroyRef)
      )
      .subscribe((rows) => {
        this.loading.set(false);
        this.searched.set(true);
        if (rows === null) {
          this.results.set([]);
          this.error.set(true);
        } else {
          this.results.set(rows);
          this.error.set(false);
        }
      });
  }

  onTerm(value: string): void {
    this.query$.next(value);
  }
}
