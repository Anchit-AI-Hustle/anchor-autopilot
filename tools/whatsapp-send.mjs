#!/usr/bin/env node
// 100% free WhatsApp video sender to your own WhatsApp ("Message Yourself") using open-source Baileys.
// One-time setup on your Mac (zero paid tools, zero Meta Business account):
//   mkdir -p ~/anchor-gpu/whatsapp-bridge && cd ~/anchor-gpu/whatsapp-bridge
//   npm init -y && npm install @whiskeysockets/baileys qrcode-terminal
//   node /Users/anchittandon/anchor-gpu/repo-fixes/tools/whatsapp-send.mjs --login
// Then scan the QR code in WhatsApp -> Settings -> Linked Devices.
//
// Send a video preview:
//   node /Users/anchittandon/anchor-gpu/repo-fixes/tools/whatsapp-send.mjs \
//     --to 9198XXXXXXXX --video build/2026-12-02/track-short.mp4 --caption "Test preview"

import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const args = process.argv.slice(2);
const flag = (name, fallback = "") => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 && i + 1 < args.length ? args[i + 1] : fallback;
};
const loginOnly = args.includes("--login");
const authDir = flag("auth", path.join(os.homedir(), "anchor-gpu", "whatsapp-auth"));
const to = flag("to").replace(/\D/g, "");
const videoPath = flag("video");
const audioPath = flag("audio");
const docPath = flag("doc");
const caption = flag("caption", "ANCHOR full song");

if (!loginOnly && !videoPath && !audioPath && !docPath) {
  console.error("Usage: node tools/whatsapp-send.mjs --login | [--video <short.mp4>] [--audio <full.mp3>] [--doc <full.mp4>] [--to <E164_digits>] [--caption <text>] [--auth <dir>]");
  process.exit(2);
}

// Node ESM ignores NODE_PATH, so load directly from ~/anchor-gpu/whatsapp-bridge/node_modules
const bridgeModules = process.env.WHATSAPP_BRIDGE_MODULES || path.join(os.homedir(), "anchor-gpu", "whatsapp-bridge", "node_modules");
const baileysEntry = path.join(bridgeModules, "@whiskeysockets", "baileys", "lib", "index.js");
if (!fs.existsSync(baileysEntry)) {
  console.error(`Baileys not found at ${baileysEntry}. Run: cd ~/anchor-gpu/whatsapp-bridge && npm install @whiskeysockets/baileys qrcode-terminal`);
  process.exit(1);
}

const baileys = await import(pathToFileURL(baileysEntry).href);
const makeWASocket = baileys.default || baileys.makeWASocket;
const { useMultiFileAuthState, DisconnectReason, fetchLatestBaileysVersion } = baileys;

let qrcode = null;
try {
  const req = createRequire(import.meta.url);
  qrcode = req(path.join(bridgeModules, "qrcode-terminal"));
} catch {}

fs.mkdirSync(authDir, { recursive: true });
const { state, saveCreds } = await useMultiFileAuthState(authDir);
let version;
try { ({ version } = await fetchLatestBaileysVersion()); } catch {}

const sock = makeWASocket({ auth: state, ...(version ? { version } : {}) });
sock.ev.on("creds.update", saveCreds);

async function onConnectionUpdate({ connection, lastDisconnect, qr }) {
  if (qr) {
    console.log("Scan this QR code in WhatsApp -> Linked Devices:");
    if (qrcode) qrcode.generate(qr, { small: true });
    else console.log(qr);
  }
  if (connection === "open") {
    if (loginOnly) {
      console.log("Linked! Auth saved to", authDir);
      process.exit(0);
    }
    const selfDigits = (state.creds?.me?.id || "").split(":")[0].split("@")[0].replace(/\D/g, "");
    const target = to || selfDigits;
    if (!target) { console.error("No --to number and no linked me.id in creds.json"); process.exit(2); }
    const jid = `${target}@s.whatsapp.net`;
    if (videoPath && fs.existsSync(videoPath)) {
      const stat = fs.statSync(videoPath);
      const buf = fs.readFileSync(videoPath);
      if (stat.size <= 60 * 1024 * 1024) {
        await sock.sendMessage(jid, { video: buf, mimetype: "video/mp4", caption: `Short (9:16)\n${caption}` });
      } else {
        await sock.sendMessage(jid, { document: buf, mimetype: "video/mp4", fileName: path.basename(videoPath), caption: `Short (9:16)\n${caption}` });
      }
      console.log("Sent video to", jid);
    }
    if (audioPath && fs.existsSync(audioPath)) {
      await sock.sendMessage(jid, { audio: fs.readFileSync(audioPath), mimetype: "audio/mpeg", ptt: false, fileName: path.basename(audioPath) });
      console.log("Sent full MP3 audio to", jid);
    }
    if (docPath && fs.existsSync(docPath)) {
      await sock.sendMessage(jid, { document: fs.readFileSync(docPath), mimetype: "video/mp4", fileName: path.basename(docPath), caption: `Full 16:9 video: ${path.basename(docPath)}` });
      console.log("Sent full 16:9 video doc to", jid);
    }
    setTimeout(() => process.exit(0), 2500);
  }
  if (connection === "close") {
    const code = lastDisconnect?.error?.output?.statusCode;
    if (code === DisconnectReason.loggedOut) {
      console.error("WhatsApp session logged out; re-run with --login");
      process.exit(1);
    }
    // Baileys often asks for a restart right after scanning the QR code (code 515)
    if (code === DisconnectReason.restartRequired) {
      console.log("Linked! Restarting once to finish handshake...");
      process.exit(loginOnly ? 0 : 1);
    }
    process.exit(1);
  }
}

sock.ev.on("connection.update", (update) => {
  onConnectionUpdate(update).catch((error) => {
    console.error("WhatsApp send failed:", error.message);
    process.exit(1);
  });
});
