// Owner-only Letterboxd sign-in and export: names, limits and chat copy shared by
// the Worker and the GitHub Actions job. No Node builtins: the Worker imports this file.
import { isOwner, isOwnerId } from "./letterboxd_owners.mjs";

export const ACCOUNT_WORKFLOW = "letterboxd-account.yml";
export const ACCOUNT_API_PREFIX = "/lebxd/account/";

const KEY = "lebxd:account:";
const JOB_ID_RE = /^la-[a-f0-9]{32}$/;

export const JOB_TTL_S = 2 * 60 * 60;
// Longer than the workflow timeout, so a lost run cannot block an owner for good.
export const ACTIVE_TTL_S = 55 * 60;
export const SESSION_TTL_S = 90 * 24 * 60 * 60;
// Outlives every job that could still try to save a session after /logout.
export const LOGOUT_TTL_S = 24 * 60 * 60;

// How long a sign-in waits for its address to work before it gives up.
export const REACH_MINUTES = 20;
export const LINK_OPEN_MINUTES = 5;
export const WINDOW_MINUTES = 15;
// Bot API getFile refuses larger files, so the chart job could not read them.
export const MAX_ZIP_BYTES = 20 * 1024 * 1024;

export const isJobId = (value) => JOB_ID_RE.test(String(value || ""));

export const accountJobKey = (jobId) => `${KEY}job:${jobId}`;
export const accountActiveKey = (chatId) => `${KEY}active:${chatId}`;
export const accountSessionKey = (chatId) => `${KEY}session:${chatId}`;
export const accountLogoutKey = (chatId) => `${KEY}logout:${chatId}`;

/**
 * The owner id for a command, or "" when it must be refused. In a private chat the
 * chat id equals the sender id. Checking both keeps groups and channels out.
 */
export function ownerOfMessage(message, raw) {
  const chat = message && message.chat;
  const from = message && message.from;
  if (!chat || !from || chat.type !== "private" || from.is_bot) return "";
  const id = String(from.id ?? "");
  if (!isOwnerId(id) || String(chat.id) !== id) return "";
  return isOwner(id, raw) ? id : "";
}

export const accountText = {
  noArguments:
    "Send the command on its own. Never send your Letterboxd password in this chat. " +
    "If you just did, delete that message and change the password.",
  notConfigured: (name) => `Not configured: missing secret ${name}.`,
  busy: "A sign-in or export is already running. /stop cancels it.",
  loginStarting:
    "Starting a sign-in window. A one-time link arrives here once the window can be reached, " +
    `in a minute or two, or up to ${REACH_MINUTES} when Cloudflare is slow. ` +
    "After you sign in, your export is downloaded and the chart questions open. " +
    "Never send your Letterboxd password in this chat.",
  linkSlow:
    "The sign-in window is running, but its internet address does not work yet. " +
    `This can take up to ${REACH_MINUTES} minutes. ` +
    "The link arrives here as soon as it works. /stop cancels it.",
  exportStarting: "Downloading your Letterboxd export. This takes a minute or two. /stop cancels it.",
  notSignedIn: "No saved Letterboxd sign-in. Send /login first. /start still accepts a ZIP you export yourself.",
  dispatchFailed: (status) => `Could not start: GitHub replied ${status}. Try again later.`,
  stopped: "Letterboxd sign-in or export stopped.",
  loggedOut:
    "The saved Letterboxd sign-in was deleted here. The bot does not sign out on Letterboxd itself, " +
    "so that session may stay active there until it expires or you end it.",
  nothingSaved: "No saved Letterboxd sign-in to delete.",
  link: (url) =>
    "Your one-time Letterboxd sign-in window is ready.\n\n" +
    "1. Open the link in the browser you want to use and press the button.\n" +
    "2. Sign in to Letterboxd in that window. If a check appears, complete it yourself.\n\n" +
    `${url}\n\n` +
    `The link works once. Open it within ${LINK_OPEN_MINUTES} minutes; the window closes after ${WINDOW_MINUTES}. ` +
    "Do not forward it, and do not send your password in this chat.",
  zipCaption: "Your Letterboxd export. Only this chat receives it.",
};

const RETRY_UPLOAD = "You can also export the ZIP yourself and send it after /start.";

const signedInText = (name) =>
  `Signed in to Letterboxd${name ? ` as ${name}` : ""}. The session is saved encrypted for this chat only.`;

const RESULT_TEXT = {
  signed_in: (name) => `${signedInText(name)}\n\n/export downloads a fresh export later. /logout deletes the session.`,
  signed_in_no_zip: (name) =>
    `${signedInText(name)}\n\nThe export did not download this time. Try /export. ${RETRY_UPLOAD}`,
  link_unused: () => "The sign-in link was not opened in time and no longer works. Send /login for a new one.",
  login_timeout: () => "The sign-in window closed before a sign-in finished. Nothing was saved. Send /login to try again.",
  tunnel_failed: () =>
    "The sign-in window could not be opened or reached from the internet, so no link was sent. Nothing was saved. Try /login again later.",
  expired: () => `Your Letterboxd sign-in has expired. Send /login to sign in again. ${RETRY_UPLOAD}`,
  unreadable: () => `The saved sign-in can no longer be read, so it was deleted. Send /login to sign in again. ${RETRY_UPLOAD}`,
  blocked: () =>
    "Letterboxd asked for a human check, so the automatic export stopped. The bot does not bypass such checks. " +
    `/login opens a window where you can complete the check yourself and get the export. ${RETRY_UPLOAD}`,
  download_failed: () => `The export did not download from Letterboxd. Try /export again later. ${RETRY_UPLOAD}`,
  no_diary: () => `Letterboxd returned a file without a usable diary.csv, so no charts were started. ${RETRY_UPLOAD}`,
  too_large: () => "The export is over 20 MB, which is more than a bot can read back from Telegram. No charts were started.",
  failed: () => `Something went wrong and the job stopped. Try again later. ${RETRY_UPLOAD}`,
};

export const isResult = (value) => Object.hasOwn(RESULT_TEXT, String(value));

/** The stored session is useless after these, so the Worker deletes it. */
export const endsSession = (result) => result === "expired" || result === "unreadable";

export function resultText(result, name = "") {
  const safeName = /^[A-Za-z0-9_]{1,40}$/.test(String(name || "")) ? String(name) : "";
  return RESULT_TEXT[isResult(result) ? result : "failed"](safeName);
}
