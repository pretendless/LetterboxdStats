// Wrangler entry. Node tests import index.js directly and must not load the
// Durable Object runtime.
import { startFeedPoll } from "./feed_poll.js";
import { handle } from "./index.js";
export { SignInWindow } from "./sign_in_window.js";

export default {
  fetch(request, env, ctx) {
    const waitUntil = ctx && typeof ctx.waitUntil === "function" ? (promise) => ctx.waitUntil(promise) : null;
    return handle(request, env, waitUntil ? { waitUntil } : {});
  },
  // The only schedule, and only for Letterboxd: nothing of /tg2tm runs here.
  scheduled(_controller, env) {
    return startFeedPoll(env);
  },
};
