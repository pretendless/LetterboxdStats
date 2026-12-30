// Wrangler entry: the routes in index.js plus the schedule.
import { startFeedPoll } from "./feed_poll.js";
import { handle } from "./index.js";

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
