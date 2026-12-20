import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/angular';
import { provideRouter } from '@angular/router';
import { M0PlaceholderPage } from './m0-placeholder.page';

describe('M0PlaceholderPage', () => {
  it('renders the placeholder heading (used by not-yet-built routes)', async () => {
    await render(M0PlaceholderPage, { providers: [provideRouter([])] });
    expect(screen.getByRole('heading', { name: 'Explore' })).toBeTruthy();
  });
});
