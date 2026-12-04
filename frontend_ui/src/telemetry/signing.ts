/**
 * HMAC-SHA256 signing for device-side session termination.
 *
 * Must stay byte-for-byte compatible with `_end_request_is_authentic` in app.py, which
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

// Sign a session-end message and return its lowercase hex digest.
export function signOwnerPayload(key: Uint8Array, payload: string): string {
  return bytesToHex(hmac(sha256, key, encoder.encode(`owner:${payload}`)));
}
