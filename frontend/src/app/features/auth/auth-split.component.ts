import { ChangeDetectionStrategy, Component } from '@angular/core';

@Component({
  selector: 'tb-auth-split',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <div class="auth-layout">
      <section class="auth-photo hidden lg:flex" aria-labelledby="auth-intro">
        <img src="assets/conversation.webp" width="960" height="1280" alt="" fetchpriority="high" />
        <div class="auth-intro">
          <h2 id="auth-intro">A place for good conversation.</h2>
          <p>Follow people you’re curious about. Share what’s on your mind.</p>
        </div>
      </section>

      <main class="auth-main">
        <ng-content />
      </main>
    </div>
  `,
  styles: `
    .auth-layout {
      display: grid;
      min-height: 100dvh;
      max-width: 100rem;
      margin-inline: auto;
    }

    .auth-main {
      display: grid;
      min-width: 0;
      align-items: center;
      justify-items: center;
      padding: clamp(1.25rem, 5vw, 4rem);
      padding-block-start: max(1.5rem, env(safe-area-inset-top, 0px));
      padding-block-end: max(1.5rem, env(safe-area-inset-bottom, 0px));
    }

    @media (min-width: 64rem) {
      .auth-layout {
        grid-template-columns: minmax(0, 1fr) minmax(0, 0.9fr);
        padding: 1.25rem;
      }
    }

    .auth-photo {
      position: relative;
      isolation: isolate;
      min-height: 38rem;
      align-items: flex-end;
      overflow: hidden;
      border-radius: 1.5rem;
      background: #193329;
      color: #fff;
    }

    .auth-photo img {
      position: absolute;
      inset: 0;
      z-index: -2;
      width: 100%;
      height: 100%;
      object-fit: cover;
      object-position: center 47%;
    }

    .auth-photo::after {
      position: absolute;
      inset: 0;
      z-index: -1;
      background: linear-gradient(180deg, transparent 35%, rgb(10 25 17 / 0.94) 100%);
      content: '';
    }

    .auth-intro {
      max-width: 37rem;
      padding: clamp(2rem, 5vw, 4.5rem);
    }

    .auth-intro h2 {
      font-size: clamp(2.5rem, 4.8vw, 4.75rem);
      font-weight: 750;
      letter-spacing: -0.04em;
      line-height: 1.03;
      text-wrap: balance;
    }

    .auth-intro p {
      max-width: 30ch;
      margin-block-start: 1rem;
      color: #eff5ed;
      line-height: 1.6;
    }
  `
})
export class AuthSplitComponent {}
