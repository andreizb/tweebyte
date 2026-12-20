import { ChangeDetectionStrategy, Component, inject, OnInit, signal } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { SessionStore } from '../../core/state/session.store';
import { TweetApiService } from '../../core/api/services/tweet.service';
import { TweetDto } from '../../core/api/models/tweet.model';

interface Shelf { id: string; ownerId: string; parentId?: string; title: string; revision: number; }
interface ShelfDetail { shelf: Shelf; cards: { id: string; content: string }[]; }

@Component({
  standalone: true,
  imports: [FormsModule, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header class="page-heading"><h1>Collections</h1></header>
    <p role="status" aria-live="polite" class="px-4 py-2">{{ message() }}</p>
    <fieldset class="space-y-5 px-4 pb-8" [disabled]="busy()">
      <legend class="sr-only">Manage collections</legend>
      <form class="surface grid gap-2 p-4" (ngSubmit)="create(false)">
        <label for="new-shelf" class="font-bold">New collection</label>
        <input id="new-shelf" name="shelfTitle" maxlength="120" required [(ngModel)]="title" class="rounded border p-2" />
        <div class="flex flex-wrap gap-3">
          <button type="submit" [disabled]="!title.trim()">Create collection</button>
          @if (selected()) {
            <button type="button" (click)="create(true)" [disabled]="!title.trim()">Create inside {{ selected()?.title }}</button>
          }
        </div>
      </form>
      <section class="surface space-y-3 p-4" aria-label="Your collections">
        <button type="button" [attr.aria-pressed]="previews()" (click)="togglePreviews()">Post previews</button>
        @for (item of shelves(); track item.shelf.id) {
          <div class="border-t py-2">
            <div class="flex items-center justify-between gap-3">
              <button type="button" class="text-left" (click)="open(item.shelf.id)">
                <strong>{{ item.shelf.title }}</strong>@if (previews()) { · {{ item.cards.length }} saved }
              </button>
              <button type="button" (click)="editTitle(item.shelf.id)" [attr.aria-label]="'Rename ' + item.shelf.title">Rename</button>
            </div>
            @if (previews()) {
              @for (card of item.cards.slice(0, 3); track card.id) {
                <a class="block py-1 underline" [routerLink]="['/tweet', card.id]">{{ card.content }}</a>
              }
            }
          </div>
        } @empty { <p>No collections on this page.</p> }
        <div class="flex gap-4">
          <button type="button" [disabled]="offset() === 0" (click)="turn(-1)">Previous</button>
          <button type="button" [disabled]="shelves().length < pageSize" (click)="turn(1)">Next</button>
        </div>
      </section>
      @if (selected(); as shelf) {
        <section class="surface space-y-3 p-4">
          <h2 class="font-bold">{{ shelf.title }}</h2>
          <form (ngSubmit)="rename()" class="flex flex-wrap gap-2">
            <label for="rename-shelf">Collection name</label>
            <input id="rename-shelf" name="newTitle" [(ngModel)]="newTitle" maxlength="120" required class="rounded border px-2" />
            <button type="submit" [disabled]="!newTitle.trim()">Rename</button>
          </form>
          @for (detail of tree(); track detail.shelf.id) {
            <article class="border-t py-2">
              @if (detail.shelf.id !== shelf.id) {
                <button type="button" (click)="open(detail.shelf.id)" class="font-bold">{{ detail.shelf.title }}</button>
              }
              @for (card of detail.cards; track card.id) {
                <a class="block py-1 underline" [routerLink]="['/tweet', card.id]">{{ card.content }}</a>
              }
            </article>
          }
          @if (incoming || recent().length) {
            <h3 class="font-bold">Save posts to this collection</h3>
            @if (incoming) {
              <label class="block"><input type="checkbox" [checked]="chosen().includes(incoming)" (change)="toggle(incoming)" /> Selected post</label>
            }
            @for (post of recent(); track post.id) {
              @if (post.id !== incoming) {
                <label class="block"><input type="checkbox" [checked]="chosen().includes(post.id)" (change)="toggle(post.id)" /> {{ post.content }}</label>
              }
            }
            <button type="button" [disabled]="!chosen().length" (click)="save()">Save selected posts</button>
          }
        </section>
      }
    </fieldset>
  `
})
export class ShelvesPage implements OnInit {
  private readonly http = inject(HttpClient);
  private readonly session = inject(SessionStore);
  private readonly tweets = inject(TweetApiService);
  private readonly base = '/tweet-service/collections';
  readonly incoming = inject(ActivatedRoute).snapshot.queryParamMap.get('save');
  readonly pageSize = 12;
  readonly offset = signal(0);
  readonly previews = signal(true);
  readonly shelves = signal<ShelfDetail[]>([]);
  readonly tree = signal<ShelfDetail[]>([]);
  readonly selected = signal<Shelf | null>(null);
  readonly recent = signal<(TweetDto & { id: string })[]>([]);
  readonly chosen = signal<string[]>(this.incoming ? [this.incoming] : []);
  readonly message = signal('');
  readonly busy = signal(false);
  title = '';
  newTitle = '';

  ngOnInit(): void {
    void this.run(async () => {
      await this.list();
      const owner = this.session.userId();
      if (owner) {
        const rows = await firstValueFrom(this.tweets.byUser(owner, 0, 12, false));
        this.recent.set(rows.filter((row): row is TweetDto & { id: string } => typeof row.id === 'string'));
      }
    });
  }

  private get ownerPath(): string { return this.base + '/owners/' + this.session.userId(); }

  private async run(action: () => Promise<void>): Promise<void> {
    if (this.busy() || !this.session.userId()) return;
    this.busy.set(true);
    this.message.set('');
    try {
      await action();
    } catch (e: unknown) {
      if (e instanceof HttpErrorResponse && e.status === 409) {
        const id = this.selected()?.id;
        if (id) {
          try { await this.inspect(id); } catch { this.selected.set(null); this.tree.set([]); }
        }
        this.message.set('The collection has changed or already contains this post. Review it and try again.');
      } else {
        this.message.set('Could not load or save the collection. Try again.');
      }
    } finally { this.busy.set(false); }
  }

  private async list(previews = this.previews(), offset = this.offset()): Promise<void> {
    const params = { offset, limit: this.pageSize };
    const rows = previews
      ? await firstValueFrom(this.http.get<ShelfDetail[]>(this.ownerPath + '/catalog', { params }))
      : (await firstValueFrom(this.http.get<Shelf[]>(this.ownerPath + '/shelves', { params })))
        .map(shelf => ({ shelf, cards: [] }));
    this.shelves.set(rows);
    this.previews.set(previews);
    this.offset.set(offset);
  }

  togglePreviews(): void { void this.run(() => this.list(!this.previews())); }

  editTitle(id: string): void {
    void this.run(async () => {
      const latest = await firstValueFrom(this.http.get<Shelf>(this.base + '/shelves/' + id));
      this.selected.set(latest);
      this.newTitle = latest.title;
      this.tree.set([]);
    });
  }

  private async inspect(id: string): Promise<void> {
    const rows = await firstValueFrom(this.http.get<ShelfDetail[]>(this.base + '/shelves/' + id + '/tree'));
    this.tree.set(rows);
    this.selected.set(rows[0].shelf);
    this.newTitle = rows[0].shelf.title;
  }

  open(id: string): void { void this.run(() => this.inspect(id)); }

  turn(step: number): void {
    void this.run(() => this.list(this.previews(), Math.max(0, this.offset() + step * this.pageSize)));
  }

  create(nested: boolean): void {
    void this.run(async () => {
      const body = { title: this.title, parentId: nested ? this.selected()?.id : null };
      const row = await firstValueFrom(this.http.post<Shelf>(this.ownerPath + '/shelves', body));
      this.title = '';
      await this.list();
      await this.inspect(row.id);
    });
  }

  rename(): void {
    const shelf = this.selected();
    if (shelf) void this.run(async () => {
      await firstValueFrom(this.http.put<Shelf>(this.ownerPath + '/shelves/' + shelf.id,
        { title: this.newTitle, revision: shelf.revision }));
      await this.list();
      await this.inspect(shelf.id);
    });
  }

  toggle(id: string): void {
    this.chosen.update(ids => ids.includes(id) ? ids.filter(value => value !== id) : [...ids, id]);
  }

  save(): void {
    const shelf = this.selected();
    if (shelf) void this.run(async () => {
      await firstValueFrom(this.http.post<Shelf>(this.ownerPath + '/shelves/' + shelf.id + '/cards', { tweetIds: this.chosen() }));
      this.chosen.set([]);
      await this.list();
      await this.inspect(shelf.id);
      this.message.set('Posts saved.');
    });
  }
}
