import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/**
 * Tweebyte wordmark + glyph. Single source of truth for branding — when a final logo
 * lands in design-references/, swap the SVG here and nowhere else.
 *
 * The glyph is a triple-chevron (»») evoking a fast byte/token stream, in the brand color.
 */
@Component({
  selector: 'tb-logo',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="inline-flex items-center gap-2.5 text-xl" [class.text-2xl]="size() === 'lg'">
      <svg
        [attr.width]="glyphPx()"
        [attr.height]="glyphPx()"
        viewBox="0 0 32 32"
        fill="none"
        aria-hidden="true"
        class="shrink-0 rounded-[0.55rem] bg-brand text-brand-foreground"
      >
        <path
          d="M7 9 L12 16 L7 23 M13 9 L18 16 L13 23 M19 9 L24 16 L19 23"
          stroke="currentColor"
          stroke-width="2.4"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
      @if (showWordmark()) {
        <span class="font-extrabold tracking-[-0.045em]">
          <span class="text-foreground">Twee</span><span class="text-foreground">byte</span>
        </span>
      }
    </span>
  `
})
export class LogoComponent {
  readonly size = input<'sm' | 'md' | 'lg'>('md');
  readonly showWordmark = input(true);

  glyphPx(): number {
    return this.size() === 'lg' ? 42 : this.size() === 'sm' ? 26 : 34;
  }
}
