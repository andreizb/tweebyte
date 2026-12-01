import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';

const PAGES = {
  explore: { title: 'Explore', message: 'Topic browsing is not available yet. You can still search for people.' },
  ai: { title: 'AI', message: 'There are no AI tools available in this view yet.' }
} as const;

@Component({
  selector: 'tb-m0-placeholder',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  host: { class: 'block' },
  template: `
    <header class="page-heading">
      <h1>{{ content.title }}</h1>
    </header>

    <section class="surface empty-state">
      <p>{{ content.message }}</p>
      <a [routerLink]="page === 'explore' ? '/search' : '/home'" class="mt-1 inline-flex min-h-11 items-center rounded-lg px-3 text-sm font-semibold text-brand hover:bg-accent">
        {{ page === 'explore' ? 'Find people' : 'Back to timeline' }}
      </a>
    </section>
  `
})
export class M0PlaceholderPage {
  readonly page = (inject(ActivatedRoute).snapshot.data['page'] ?? 'explore') as keyof typeof PAGES;
  readonly content = PAGES[this.page];
}
