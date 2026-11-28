'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const MAGIC = Buffer.from('WARDSEAL2', 'ascii');
const FORMAT_VERSION = 2;
const SEAL_NUMERAL = '͵ΑΤΠΓ';
const PUBLIC_KEY_SPKI_HEX = '302a300506032b657003210032709c9505ea5cab046d48508a83a730c4af64267f3990cd728c66aef6077ea4';
const EXPECTED_SEAL_SHA256 = '6e586b85d3f5789d6d0a567a0c7ba457e08cb5f7c593b58b89b4a776d84f6219';
const EXPECTED_PLATE_SHA256 = '4f499d4cd17a7899bea307af9704e73a9a831a011d9cb33583342a7a12275446';

function fail() {
  const err = new Error('Application integrity check failed');
  err.code = 'INTEGRITY_FAILED';
  throw err;
}

function sha256Hex(buf) {
  return crypto.createHash('sha256').update(buf).digest('hex');
}

function verifyWardIntegrity({ electronDir, appDir } = {}) {
  try {
    if (typeof electronDir !== 'string' || !electronDir || typeof appDir !== 'string' || !appDir) {
      fail();
    }

    const sealPath = path.join(electronDir, 'ward.seal');
    const blob = fs.readFileSync(sealPath);
    if (blob.length <= MAGIC.length + 4 + 28 || !blob.subarray(0, MAGIC.length).equals(MAGIC)) {
      fail();
    }
    if (sha256Hex(blob) !== EXPECTED_SEAL_SHA256) {
      fail();
    }

    const headerLen = blob.readUInt32BE(MAGIC.length);
    const hStart = MAGIC.length + 4;
    const hEnd = hStart + headerLen;
    if (headerLen === 0 || headerLen >= 65536 || hEnd + 28 >= blob.length) {
      fail();
    }

    const header = JSON.parse(blob.subarray(hStart, hEnd).toString('utf8'));
    if (
      !header
      || typeof header !== 'object'
      || header.format_version !== FORMAT_VERSION
      || header.cipher !== 'aes-256-gcm'
      || header.seal !== SEAL_NUMERAL
      || header.plate_sha256 !== EXPECTED_PLATE_SHA256
      || typeof header.payload_hmac !== 'string'
      || !/^[0-9a-f]{64}$/.test(header.payload_hmac)
      || typeof header.sig_hex !== 'string'
      || !/^[0-9a-f]{128}$/.test(header.sig_hex)
      || 'payload_sha256' in header
    ) {
      fail();
    }

    const publicPlate = path.join(appDir, 'public', 'ward-plate.svg');
    const distIndex = path.join(appDir, 'dist', 'index.html');
    const distPlate = path.join(appDir, 'dist', 'ward-plate.svg');
    let verifiedCount = 0;

    if (fs.existsSync(publicPlate)) {
      if (sha256Hex(fs.readFileSync(publicPlate)) !== EXPECTED_PLATE_SHA256) {
        fail();
      }
      verifiedCount += 1;
    }

    if (fs.existsSync(distIndex) || fs.existsSync(distPlate)) {
      if (sha256Hex(fs.readFileSync(distPlate)) !== EXPECTED_PLATE_SHA256) {
        fail();
      }
      verifiedCount += 1;
    }

    if (verifiedCount < 1) {
      fail();
    }

    const iv = blob.subarray(hEnd, hEnd + 12);
    const tag = blob.subarray(hEnd + 12, hEnd + 28);
    const ciphertext = blob.subarray(hEnd + 28);
    const attestPrefix = Buffer.from(`WARDSEAL2-ATTEST\n${SEAL_NUMERAL}\n${header.plate_sha256}\n`, 'utf8');
    const attestMsg = Buffer.concat([attestPrefix, iv, tag, ciphertext]);
    const publicKey = crypto.createPublicKey({
      key: Buffer.from(PUBLIC_KEY_SPKI_HEX, 'hex'),
      format: 'der',
      type: 'spki',
    });
    if (!crypto.verify(null, attestMsg, publicKey, Buffer.from(header.sig_hex, 'hex'))) {
      fail();
    }

    return {
      ok: true,
      seal_sha256: EXPECTED_SEAL_SHA256,
      plate_sha256: EXPECTED_PLATE_SHA256,
    };
  } catch (err) {
    if (err && err.code === 'INTEGRITY_FAILED') {
      throw err;
    }
    fail();
  }
}

module.exports = {
  verifyWardIntegrity,
  PUBLIC_KEY_SPKI_HEX,
  EXPECTED_SEAL_SHA256,
  EXPECTED_PLATE_SHA256,
};
