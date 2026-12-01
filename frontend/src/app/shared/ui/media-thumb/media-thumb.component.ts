import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  input,
  signal
} from '@angular/core';
import { MediaService } from '../../../core/api/services/media.service';

/**
 * Bearer-aware media tile for tweet attachments. Same blob strategy as Avatar
 * (GET /media/{id} needs the Authorization header). Reserves space while loading and shows a fallback for unreadable media.
 */
@Component({
  selector: 'tb-media-thumb',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (unavailable()) {
      <div class="grid aspect-video place-items-center bg-secondary px-2 text-center text-xs text-muted-foreground">
        Attachment unavailable
      </div>
    } @else if (url()) {
      <img
        [src]="url()!"
        alt="Attached media"
        class="aspect-video w-full bg-secondary object-cover"
        loading="lazy"
        (error)="unavailable.set(true)"
      />
    } @else {
      <div class="skeleton aspect-video w-full" aria-hidden="true"></div>
    }
  `
})
export class MediaThumbComponent {
  readonly mediaId = input.required<string>();

  private readonly media = inject(MediaService);
  readonly url = signal<string | null>(null);
  readonly unavailable = signal(false);

  constructor() {
    effect((onCleanup) => {
      const id = this.mediaId();
      this.url.set(null);
      this.unavailable.set(false);
      if (!id) {
        return;
      }

      const subscription = this.media.acquire(id).subscribe({
        next: (url) => this.url.set(url),
        error: () => this.unavailable.set(true)
      });
      onCleanup(() => {
        subscription.unsubscribe();
        this.media.release(id);
      });
    });
  }
}
