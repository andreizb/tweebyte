import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { provideRouter } from '@angular/router';
import { fireEvent, render, screen, waitFor } from '@testing-library/angular';
import { of, throwError } from 'rxjs';
import { SessionStore } from '../../core/state/session.store';
import { TweetApiService } from '../../core/api/services/tweet.service';
import { ShelvesPage } from './shelves.page';

const root = { id: 'r', ownerId: 'u', title: 'Reading', revision: 0 };
const child = { id: 'c', ownerId: 'u', parentId: 'r', title: 'Later', revision: 0 };
const row = { shelf: root, cards: [{ id: 'p', content: 'Example post' }] };
async function setup(owner: string | null = 'u') {
  const http = {
    get: vi.fn((url: string) => {
      if (url.endsWith('/owners/u/shelves')) return of([root]);
      if (url.endsWith('/shelves/r')) return of({ ...root, revision: 5 });
      if (url.endsWith('/c/tree')) return of([{ shelf: child, cards: [] }]);
      return of([row]);
    }),
    post: vi.fn(() => of(child)),
    put: vi.fn(() => of(root))
  };
  const tweets = { byUser: vi.fn(() => of([{ id: 'p', content: 'Recent post' }, {}])) };
  const { fixture } = await render(ShelvesPage, { providers: [
    provideRouter([]), { provide: HttpClient, useValue: http }, { provide: TweetApiService, useValue: tweets },
    { provide: SessionStore, useValue: { userId: () => owner } }
  ] });
  const page = fixture.componentInstance;
  await waitFor(() => expect(page.busy()).toBe(false));
  return { page, http, tweets };
}

describe('reading shelves', () => {
  it('loads the catalogue, opens a shelf and filters posts without identities', async () => {
    const { page, tweets } = await setup();
    expect(screen.getByRole('heading', { name: 'Collections' })).toBeTruthy();
    expect(tweets.byUser).toHaveBeenCalledWith('u', 0, 12, false);
    expect(page.recent()).toHaveLength(1);
    page.open('r');
    await waitFor(() => expect(page.selected()?.title).toBe('Reading'));
    page.toggle('p');
    page.toggle('p');
    expect(page.chosen()).toEqual([]);
    page.turn(1);
    await waitFor(() => expect(page.busy()).toBe(false));
    expect(page.offset()).toBe(12);
    page.turn(-1);
    await waitFor(() => expect(page.offset()).toBe(0));
  });

  it('switches between header and preview pages and reads the latest revision before a quick rename', async () => {
    const { page, http } = await setup();
    expect(screen.getByRole('link', { name: 'Example post' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Post previews' }));
    await waitFor(() => expect(page.previews()).toBe(false));
    expect(http.get).toHaveBeenCalledWith('/tweet-service/collections/owners/u/shelves', { params: { offset: 0, limit: 12 } });
    expect(screen.queryByRole('link', { name: 'Example post' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Rename Reading' }));
    await waitFor(() => expect(page.selected()?.revision).toBe(5));
    expect(http.get).toHaveBeenCalledWith('/tweet-service/collections/shelves/r');
    page.newTitle = 'Revised';
    page.rename();
    await waitFor(() => expect(http.put).toHaveBeenCalledWith('/tweet-service/collections/owners/u/shelves/r',
      { title: 'Revised', revision: 5 }));
  });

  it('submits a root and nested shelf, ordered bookmarks and an expected revision', async () => {
    const { page, http } = await setup();
    const idle = async () => waitFor(() => expect(page.busy()).toBe(false));
    page.title = 'Later';
    page.create(false);
    await idle();
    expect(http.post).toHaveBeenCalledWith('/tweet-service/collections/owners/u/shelves', { title: 'Later', parentId: null });
    page.open('r');
    await idle();
    page.title = 'Nested';
    page.create(true);
    await idle();
    expect(http.post).toHaveBeenCalledWith('/tweet-service/collections/owners/u/shelves', { title: 'Nested', parentId: 'r' });
    page.toggle('p2');
    page.toggle('p');
    page.save();
    await idle();
    expect(http.post).toHaveBeenCalledWith('/tweet-service/collections/owners/u/shelves/c/cards', { tweetIds: ['p2','p'] });
    expect(page.chosen()).toEqual([]);
    page.newTitle = 'Reviewed';
    page.rename();
    await idle();
    expect(http.put).toHaveBeenCalledWith('/tweet-service/collections/owners/u/shelves/c', { title: 'Reviewed', revision: 0 });
  });

  it('reloads after a concurrent edit and displays server errors', async () => {
    const { page, http } = await setup();
    page.open('r');
    await waitFor(() => expect(page.selected()?.id).toBe('r'));
    http.put.mockReturnValueOnce(throwError(() => new HttpErrorResponse({status:409})));
    page.rename();
    await waitFor(() => expect(page.message()).toContain('collection has changed'));
    http.get.mockReturnValueOnce(throwError(() => new HttpErrorResponse({status:503})));
    page.open('r');
    await waitFor(() => expect(page.message()).toContain('Try again'));
  });

  it('skips requests without an owner or selected shelf', async () => {
    const { page, http } = await setup(null);
    page.rename();
    page.save();
    page.open('r');
    expect(http.get).not.toHaveBeenCalled();
    expect(http.put).not.toHaveBeenCalled();
    expect(http.post).not.toHaveBeenCalled();
  });
});
