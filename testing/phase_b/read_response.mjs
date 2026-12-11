// Shared by the k6 request handler and the single-request gateway acceptance check.
function matchesMembers(received, wanted, mention) {
  const rows = received === undefined ? [] : received;
  if (!Array.isArray(rows) || !Array.isArray(wanted) || rows.length !== wanted.length) return false;
  const remaining = new Map(wanted.map(item => [item.id, item]));
  for (const item of rows) {
    const ref = item && remaining.get(item.id);
    if (!ref || item.text !== ref.text || (mention && item.user_id !== ref.user_id)) return false;
    remaining.delete(item.id);
  }
  return remaining.size === 0;
}

export function matchesRead(workload, body, reference, page) {
  const profile = workload === 'authenticated-profile-read';
  if (profile && (!body || body.id !== reference.owner || body.user_name !== reference.handle ||
      body.followers !== reference.followers || body.following !== reference.following)) return false;
  const posts = profile ? body.tweets : body;
  const wanted = reference.pages[page];
  return Array.isArray(posts) && posts.length === wanted.length && posts.every((row, i) =>
    row && (profile && row.user_id === undefined || row.user_id === reference.author) && row.id === wanted[i].id &&
    row.likes_count === wanted[i].likes_count && row.replies_count === wanted[i].replies_count &&
    row.retweets_count === wanted[i].retweets_count &&
    (profile || (matchesMembers(row.hashtags, wanted[i].hashtags, false) && matchesMembers(row.mentions, wanted[i].mentions, true))));
}
