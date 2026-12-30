// /logout, and one answer for /login and /export, which are gone. Owners only.
import { ownerOfMessage } from "../../vm/letterboxd_owners.mjs";

export const ACCOUNT_COMMANDS = new Set(["/login", "/export", "/logout"]);

/** An encrypted sign-in from the removed /login. Nothing reads it, and KV drops it 90 days after its save. */
export const accountSessionKey = (chatId) => `lebxd:account:session:${chatId}`;

export const accountText = {
  removed:
    "/login and /export were removed. Send /charts for charts from your saved library, " +
    "or /start and then your Letterboxd export ZIP.",
  loggedOut:
    "The saved Letterboxd sign-in was deleted here. The bot does not sign out on Letterboxd itself, " +
    "so that session may stay active there until it expires or you end it.",
  nothingSaved: "No saved Letterboxd sign-in to delete.",
};

/** Everyone else gets what any unknown command gets: no reply. */
export async function handleAccountCommand(env, message, cmd, { send, deleteMessage }) {
  const owner = ownerOfMessage(message, env.LETTERBOXD_OWNER_IDS);
  if (!owner) return;
  // Text after the command may be a password. Drop it unread and unlogged.
  if (/\s\S/.test(message.text)) {
    try {
      await deleteMessage(env, owner, message.message_id);
    } catch {
      console.error("letterboxd account: could not delete a command with arguments");
    }
  }
  if (cmd !== "/logout") {
    await send(env, owner, accountText.removed);
    return;
  }
  const key = accountSessionKey(owner);
  const had = Boolean(await env.BOT_KV.get(key));
  // KV reads can be stale, so delete even when nothing was found.
  await env.BOT_KV.delete(key);
  await send(env, owner, had ? accountText.loggedOut : accountText.nothingSaved);
}
