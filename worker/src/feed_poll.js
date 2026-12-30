// The Cron Trigger in wrangler.toml: starts letterboxd-feed.yml, which reads the owners' RSS
// feeds. One run covers every owner. It finds them in its own secret, because workflow
// inputs are public. A run that did not start is not repeated: the next one is 6 hours away.
import { startWorkflow } from "../../vm/dispatch.js";
import { ownerIds } from "../../vm/letterboxd_owners.mjs";

export const FEED_WORKFLOW = "letterboxd-feed.yml";

export async function startFeedPoll(env, { fetch: fetchImpl = fetch } = {}) {
  if (!ownerIds(env.LETTERBOXD_OWNER_IDS).length) return;
  const { started, status } = await startWorkflow(env, FEED_WORKFLOW, {}, fetchImpl);
  if (!started) console.error("feed check did not start", status);
}
