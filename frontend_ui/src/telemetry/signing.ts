/**
 * HMAC-SHA256 signing for owner-profile actions.
 *
 * Must stay byte-for-byte compatible with `submit_owner_action` in app.py, which
 * verifies `hmac.new(hmac_secret.encode('utf-8'), f"owner:{payload}", sha256)`.
 */

import { hmac } from '@noble/hashes/hmac.js';
import { sha256 } from '@noble/hashes/sha2.js';
import { bytesToHex } from '@noble/hashes/utils.js';

// Pure-JS HMAC rather than Web Crypto. crypto.subtle only exists on secure
// origins (HTTPS or localhost), so it's undefined when the app is opened at
// http://<LAN-IP>; e.g. from a phone during development.

const encoder = new TextEncoder();

// Import the session's hmac_secret. Key is the secret's UTF-8 bytes, not hex-decoded
export function importHmacKey(secret: string): Uint8Array {
  return encoder.encode(secret);
}

// Sign an owner-profile action (a JSON string); return a 64-character lowercase hex.
export function signOwnerPayload(key: Uint8Array, payload: string): string {
  return bytesToHex(hmac(sha256, key, encoder.encode(`owner:${payload}`)));
}
