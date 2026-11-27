import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);
const suggestions = require('../api/video-suggestions.js');

const renderer = {videoId:'abcdefghijk', title:{runs:[{text:'Useful cooking tips'}]},
  viewCountText:{simpleText:'184,357 views'}, lengthText:{simpleText:'12:26'},
  publishedTimeText:{simpleText:'2 wk ago'}, ownerText:{runs:[{text:'Test creator'}]}};
const video = suggestions.videoFromRenderer(renderer);
assert.equal(video.url, 'https://www.youtube.com/watch?v=abcdefghijk');
assert.equal(video.views, 184357);
assert.equal(video.duration_seconds, 746);
assert.equal(video.views_per_day, 13168);
assert.equal(suggestions.videoFromRenderer({...renderer, publishedTimeText:{simpleText:'2w ago'}}).views_per_day, 13168);
assert.equal(suggestions.videoFromRenderer({...renderer, lengthText:{simpleText:'16:00'}}), null);
assert.equal(suggestions.videoFromRenderer({...renderer, videoId:'bad'}), null);

const html = `<script>var ytInitialData = ${JSON.stringify({contents:{videoRenderer:renderer}})};</script>`;
assert.equal(suggestions.videoRenderers(suggestions.readInitialData(html)).length, 1);

const previousFetch = globalThis.fetch;
globalThis.fetch = async () => ({ok:true, headers:new Headers(), text:async () => html});
try {
  const found = await suggestions.discover('budget cooking');
  assert.equal(found.length, 1);
  assert.equal(found[0].video_id, 'abcdefghijk');
  assert.equal((await suggestions.discover('budget cooking', ['abcdefghijk'])).length, 0);
  const queries = [];
  globalThis.fetch = async url => {queries.push(new URL(url).searchParams.get('search_query'));return {ok:true, headers:new Headers(), text:async () => html};};
  await suggestions.discover('budget cooking', [], 1);
  assert.deepEqual(queries, ['budget cooking beginners guide','budget cooking common mistakes','budget cooking step by step']);
} finally { globalThis.fetch = previousFetch; }
console.log('Video suggestion parsing and search passed');
