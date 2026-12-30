// /forget: an owner deletes the export history that letterboxd_history.py keeps for them.
// The Worker has no database binding, so library-history.yml does the delete.
import { DEFAULT_REF, DEFAULT_REPO, assertRef, dispatchUrl, githubHeaders } from "../../vm/dispatch.js";
import { isOwner } from "../../vm/letterboxd_owners.mjs";

export const HISTORY_WORKFLOW = "library-history.yml";

export const historyText = {
  confirm:
    "This deletes every saved export and comparison of your library. Charts and your Letterboxd account " +
    "are not affected. It cannot be undone.\n\nSend /forget yes to delete.",
  starting: "Deleting your saved library history. A confirmation follows in about a minute.",
  failed: (status) => `Could not start: GitHub replied ${status}. Nothing was deleted. Try again later.`,
};

/** False means "not handled": everyone else gets what any unknown command gets. */
export async function handleForgetCommand(env, message, { send, fetch: fetchImpl = fetch }) {
  const chat = message.chat;
  // In a private chat the chat id equals the sender id. Checking both keeps groups out.
  const mine = chat.type === "private" && message.from && message.from.id === chat.id;
  if (!mine || !isOwner(chat.id, env.LETTERBOXD_OWNER_IDS)) return false;

  if (!/^\/\S+\s+yes\s*$/i.test(message.text)) {
    await send(env, chat.id, historyText.confirm);
    return true;
  }
  let status = "error";
  try {
    const res = await fetchImpl(dispatchUrl(env.GH_REPO || DEFAULT_REPO, HISTORY_WORKFLOW), {
      method: "POST",
      headers: githubHeaders(env.GHLEBXD_DISPATCH_TOKEN),
      body: JSON.stringify({
        ref: assertRef(env.LETTERBOXD_REF || DEFAULT_REF),
        inputs: { action: "forget", chat_id: String(chat.id) },
      }),
    });
    status = res.status;
  } catch (err) {
    console.error("library history dispatch failed", err && err.message);
  }
  const started = status === 204 || status === 200;
  await send(env, chat.id, started ? historyText.starting : historyText.failed(status));
  return true;
}
