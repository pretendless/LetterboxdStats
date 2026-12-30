// /forget: an owner deletes the export history and RSS entries that the jobs keep for them.
// The Worker has no database binding, so library-history.yml does the delete.
import { startWorkflow } from "../../vm/dispatch.js";
import { isOwner } from "../../vm/letterboxd_owners.mjs";

export const HISTORY_WORKFLOW = "library-history.yml";

export const historyText = {
  confirm:
    "This deletes your saved library: every export, every comparison and every entry added from your RSS feed. " +
    "RSS checks and /charts stop until you send a new export ZIP. Charts already sent and your Letterboxd account " +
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
  const inputs = { action: "forget", chat_id: String(chat.id) };
  const { started, status } = await startWorkflow(env, HISTORY_WORKFLOW, inputs, fetchImpl);
  await send(env, chat.id, started ? historyText.starting : historyText.failed(status));
  return true;
}
