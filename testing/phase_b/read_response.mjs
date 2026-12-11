// Shared by the k6 request handler and the single-request gateway acceptance check.
export function matchesRead(workload, body, reference, page) {
  const profile = workload === 'authenticated-profile-read';
  if (profile && (!body || body.id !== reference.owner || body.user_name !== reference.handle ||
      body.followers !== reference.followers || body.following !== reference.following)) return false;
  const posts = profile ? body.tweets : body;
  const wanted = reference.pages[page];
  return Array.isArray(posts) && posts.length === wanted.length && posts.every((row, i) =>
    row && (profile && row.user_id === undefined || row.user_id === reference.author) && row.id === wanted[i].id &&
    row.likes_count === wanted[i].likes_count && row.replies_count === wanted[i].replies_count &&
    row.retweets_count === wanted[i].retweets_count);
}
